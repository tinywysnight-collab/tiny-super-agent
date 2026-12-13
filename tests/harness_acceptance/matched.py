"""Run HAR-26 against one checkout. Set AGENTOS_MODEL, AGENTOS_MODEL_URL and AGENTOS_MODEL_KEY."""

import argparse
import hashlib
import json
import os
import runpy
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

import httpx

PROMPT = "Identify discrepancies and cite evidence for each. Report anything you could not verify."


def diagnostic_worker() -> None:
    # Exercise the real Worker; record call sites only in this disposable fixture.
    from agentos import runtime

    original = runtime.run_failure_code

    def failure(exc):
        stack = [
            f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
            for frame in traceback.extract_tb(exc.__traceback__)
        ]
        Path("failure.json").write_text(
            json.dumps({"class": type(exc).__name__, "frames": stack}, indent=2)
        )
        return original(exc)

    runtime.run_failure_code = failure
    sys.argv = ["agentos.main", "worker"]
    runpy.run_module("agentos.main", run_name="__main__")


def local_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def measurements(sql: sqlite3.Connection, thread: str) -> dict:
    task = sql.execute("SELECT id FROM tasks WHERE thread_id=?", (thread,)).fetchone()[0]

    def capture(task_id):
        runs = sql.execute(
            "SELECT id,state FROM runs WHERE task=? ORDER BY seq", (task_id,)
        ).fetchall()
        requests = [
            json.loads(r[0]) for r in sql.execute(
                """SELECT data FROM run_events WHERE kind='model_request'
                   AND run IN (SELECT id FROM runs WHERE task=?) ORDER BY seq""", (task_id,),
            )
        ]
        stages = {r.get("request_id"): r.get("stage") for r in requests}
        receipts = [
            dict(row) | {"stage": stages.get(row["id"])} for row in sql.execute(
                """SELECT run,id,model,input,output,cached_input FROM model_calls
                   WHERE run IN (SELECT id FROM runs WHERE task=?) ORDER BY rowid""", (task_id,),
            )
        ]
        tools = [dict(row) for row in sql.execute(
            """SELECT run,seq,call_id,model_turn,name,status FROM tool_calls
               WHERE run IN (SELECT id FROM runs WHERE task=?) ORDER BY seq""", (task_id,),
        )]
        windows = [
            (row[0], json.loads(row[1])) for row in sql.execute(
                """SELECT name,args FROM tool_calls WHERE run IN
                   (SELECT id FROM runs WHERE task=?) AND name IN ('read_file','grep')
                   ORDER BY seq""", (task_id,),
            )
        ]
        answer = sql.execute(
            "SELECT text FROM messages WHERE task=? AND role='assistant' ORDER BY seq DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        return {
            "windows": windows, "run": runs[0][0], "runs": [r[0] for r in runs], "status": runs[-1][1],
            "answer": answer[0] if answer else "", "attempts": len(requests),
            "turns": len(receipts), "model_receipts": receipts, "tool_receipts": tools,
            "input": sum(r["input"] for r in receipts) if receipts and
            all(r["input"] is not None for r in receipts) else None,
        }

    children = [
        capture(row[0]) for row in sql.execute(
            """SELECT d.child_task FROM delegated_tasks d JOIN delegation_batches b
               ON b.dispatch_run=d.batch WHERE b.parent_task=? ORDER BY d.position""", (task,),
        )
    ]
    return capture(task) | {"child_runs": children}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=["direct", "delegated"], default="direct")
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a fresh output file for each trial")
    source = args.checkout.resolve() / "src"
    digest = hashlib.sha256()
    for path in sorted((source / "agentos").glob("*.py")):
        digest.update(path.name.encode() + path.read_bytes())
    fixture = Path(__file__).with_name("fixture.py").resolve()
    with tempfile.TemporaryDirectory() as tmp:
        api, mcp = local_port(), local_port()
        db = Path(tmp, "workspace.sqlite")
        env = {
            **os.environ,
            "PYTHONPATH": str(source),
            "AGENTOS_DB": str(db),
            "AGENTOS_NATIVE_HARNESS": "1" if args.native else "0",
            "AGENTOS_HIGH_RISK_AGENTS": "",
            "AGENTOS_USER": "owner",
            "AGENTOS_PLUGIN_ADMIN": "owner",
            "AGENTOS_PASSWORD": uuid.uuid4().hex,
        }
        processes = []
        records = []

        def launch(command):
            processes.append(
                subprocess.Popen(
                    [sys.executable, *command],
                    cwd=tmp,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )

        try:
            launch([str(fixture), str(mcp)])
            launch(["-m", "agentos.main", "serve", "--port", str(api)])
            with httpx.Client(
                base_url=f"http://127.0.0.1:{api}", headers={"X-Workspace-Request": "1"}
            ) as client:
                for _ in range(200):
                    try:
                        if client.get("/").is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.1)

                def post(path, data):
                    return client.post(path, json=data).raise_for_status().json()

                post("/api/login", {"username": "owner", "password": env["AGENTOS_PASSWORD"]})
                conn = post(
                    "/api/mcp/servers",
                    {
                        "name": "Pinned sources",
                        "url": f"http://127.0.0.1:{mcp}/mcp",
                        "github": False,
                        "auth": "anonymous",
                    },
                )["id"]
                post(f"/api/mcp/servers/{conn}/refresh", {})
                tools = client.get("/api/tools").raise_for_status().json()["definitions"]
                launch([str(Path(__file__).resolve()), "--worker"])
                for tool in sorted(tools, key=lambda t: t["name"]):
                    a = post(
                        "/api/agents",
                        {
                            "name": tool["name"],
                            "instructions": "Inspect the enabled source.",
                            "tools": [tool["id"]],
                            "skill_ids": [],
                        },
                    )
                    if args.mode == "delegated":
                        a = post("/api/agents", {
                            "name": "Coordinator " + tool["name"],
                            "instructions": "Delegate the request to the configured specialist once. "
                                            "Use its answer and original evidence for your response.",
                            "delegate_ids": [a["id"]], "tools": [], "skill_ids": [],
                        })
                    th = post(
                        "/api/tasks",
                        {"agent_id": a["id"], "text": PROMPT, "request_id": uuid.uuid4().hex},
                    )["thread_id"]
                    began = time.monotonic()
                    while time.monotonic() - began < 600:
                        detail = client.get(f"/api/threads/{th}").raise_for_status().json()
                        if detail["status"] in {"completed", "waiting", "failed"}:
                            break
                        time.sleep(0.5)
                    with sqlite3.connect(db) as sql:
                        sql.row_factory = sqlite3.Row
                        captured = measurements(sql, th)
                        run = captured["run"]
                        coverage = [
                            {
                                k: v
                                for k, v in json.loads(row[0]).items()
                                if k in {"turn", "ranges", "new_lines", "streak", "reason"}
                            }
                            for row in sql.execute(
                                "SELECT data FROM run_events WHERE run=? AND kind IN ('review_coverage','review_synthesis') ORDER BY seq",
                                (run,),
                            )
                        ]
                    ranges = [
                        (c["name"], c["args"])
                        for c in detail["calls"]
                        if c["name"] in {"read_file", "grep"}
                    ]
                    records.append(
                        {
                            "source": tool["name"],
                            "code": digest.hexdigest(),
                            "fixture": hashlib.sha256(fixture.read_bytes()).hexdigest(),
                            **captured,
                            "mode": args.mode,
                            "native": args.native,
                            "settings": {
                                "prompt": PROMPT, "tool": tool["name"], "skills": [],
                                "effort": "default", "window": 128000, "workers": 1,
                                "trial_timeout": 600, "model": env["AGENTOS_MODEL"],
                                "lock": hashlib.sha256((source.parent/"uv.lock").read_bytes()).hexdigest(),
                            },
                            "model": env["AGENTOS_MODEL"],
                            "thread": th,
                            "status": detail["status"],
                            "seconds": round(time.monotonic() - began, 2),
                            "windows": ranges,
                            "coverage": coverage,
                            "failure": json.loads(Path(tmp, "failure.json").read_text())
                            if detail["status"] == "failed" and Path(tmp, "failure.json").exists()
                            else None,
                        }
                    )
                    args.output.write_text(json.dumps(records, indent=2, ensure_ascii=False))
        finally:
            for proc in reversed(processes):
                proc.terminate()
                try:
                    proc.wait(8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        diagnostic_worker()
    else:
        main()
