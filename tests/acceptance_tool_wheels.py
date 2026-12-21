"""Live VM rollout acceptance on one host, with fresh databases and Python environments."""

import argparse
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from pg_harness import temporary_test_schema
from playwright.sync_api import expect, sync_playwright

from agentos.store import Settings, Store

ROOT = Path(__file__).resolve().parents[1]
TOOL = "input[name=tools][value=convert_timezone]"
CONVERT = (
    "Use the installed convert_timezone tool once to convert 2026-01-12 09:00 "
    "from Asia/Shanghai to America/New_York. Report the resulting date and time. "
    "If the tool is unavailable, report that and finish without substituting another tool."
)


def wait(check, timeout=90):
    end = time.monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        if time.monotonic() >= end:
            raise AssertionError(f"Timed out waiting for {check.__name__}")
        time.sleep(0.2)


def retire(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGCONT)
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def run(tmp, stack, builtins_only, workspace_delegation=False):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    password = secrets.token_urlsafe()
    tokens = {name: secrets.token_urlsafe() for name in ("vm-a", "vm-b", "vm-c")}
    _schema, pg_dsn = stack.enter_context(temporary_test_schema(prefix="acc_wheels"))
    store = Store(Settings(pg_dsn, password=password))
    stack.callback(store.close)
    store.initialize()
    store.add_member("author", password)
    common = os.environ | {
        "AGENTOS_DB": pg_dsn,
        "AGENTOS_API_URL": base,
        "AGENTOS_USER": "owner",
        "AGENTOS_PLUGIN_ADMIN": "owner",
        "AGENTOS_WORKER_TOKENS": json.dumps(tokens),
        "AGENTOS_HOST": "127.0.0.1",
        "AGENTOS_HTTPS": "0",
    }

    def process(label, args, env):
        stream = stack.enter_context((tmp / (label + ".log")).open("w"))
        proc = subprocess.Popen(
            [sys.executable, "-m", "agentos.main", *args],
            cwd=ROOT,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
        stack.callback(retire, proc)
        return proc

    def start_worker(name):
        env = common.copy()
        env.pop("AGENTOS_WORKER_TOKENS")
        return process(
            name,
            ["worker"],
            env
            | {
                "AGENTOS_WORKER_ID": name,
                "AGENTOS_WORKER_TOKEN": tokens[name],
                "AGENTOS_PLUGIN_DIR": str(tmp / name),
            },
        )

    process("api", ["serve", "--port", str(port)], common)

    def online():
        try:
            return httpx.get(base, trust_env=False).is_success
        except httpx.ConnectError:
            return False

    wait(online)
    def launch_first():
        nonlocal first
        first = start_worker("vm-a")

    first = None
    if not workspace_delegation:
        launch_first()
    if builtins_only or workspace_delegation:
        def restart_worker(task_id: str) -> None:
            with store.connection() as conn:
                pointer = conn.execute(
                    "SELECT checkpoint_ref,interrupt_id FROM thread_checkpoints WHERE task=%s",
                    (task_id,),
                ).fetchone()
                assert pointer and pointer["interrupt_id"] and pointer["checkpoint_ref"]
            retire(first)
            replacement = start_worker("vm-b")

            def serving():
                with store.connection() as conn:
                    return conn.execute(
                        "SELECT 1 FROM plugin_workers WHERE worker_id='vm-b' AND phase='active'"
                    ).fetchone()

            wait(serving)
            print(f"PASS interrupted task {task_id}, Worker {first.pid} → {replacement.pid}.", flush=True)

        if workspace_delegation:
            from acceptance_delegation import verify

            verify(base, password, restart_worker, store, launch_first)
        else:
            from acceptance import run as builtin_acceptance

            builtin_acceptance(base, "owner", password, restart_worker)
        return
    second = start_worker("vm-b")

    def both_registered():
        with store.connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM plugin_workers").fetchone()
            return bool(row and row["cnt"] == 2)

    wait(both_registered)
    second.send_signal(signal.SIGSTOP)
    subprocess.run(
        [
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(tmp / "dist"),
            str(ROOT / "examples/timezone_tool"),
        ],
        check=True,
    )
    (wheel,) = (tmp / "dist").glob("*.whl")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        admin, author = browser.new_page(), browser.new_page()

        def login(page, name):
            page.goto(base)
            page.locator("[name=username]").fill(name)
            page.locator("[name=password]").fill(password)
            page.locator("#login-submit").click()
            expect(page.locator("#logout")).to_be_attached()

        login(admin, "owner")
        login(author, "author")
        expect(author.locator("#plugins-link")).to_have_count(0)
        api = author.request
        headers = {"X-Workspace-Request": "1"}

        def post(path, data):
            res = api.post(base + path, headers=headers, data=data)
            assert res.ok, (res.status, res.text())
            return res.json()

        def task(text, request_id):
            return post("/api/tasks", {"text": text, "request_id": request_id, "agent_id": agent})

        def thread_result(task_data, state):
            def finished():
                detail = api.get(base + "/api/threads/" + task_data["thread_id"]).json()
                if detail["status"] == "failed":
                    raise AssertionError(detail["execution_log"][-1]["error"])
                return detail if detail["status"] == state else None

            return wait(finished, 240)

        old_definition = {
            "name": "Local time",
            "instructions": "Ask for the city for weather; use enabled tools for all conversions.",
            "tools": ["weather"],
        }
        agent = post("/api/agents", old_definition)["id"]
        old = thread_result(task("What is the weather?", "old"), "waiting")
        author.goto(base + "/#edit/" + agent)
        author.locator("[name=name]").fill("Time conversion")
        author.locator("[name=name]").focus()
        admin.locator("#plugins-link").click()
        admin.locator("#plugin-wheel").set_input_files(wheel)
        admin.locator("#upload-wheel button[type=submit]").click()
        progress = admin.locator("[data-plugin-progress]")
        expect(progress).to_contain_text("1/2", timeout=90000)
        expect(author.locator(TOOL)).to_have_count(0)
        rejected = api.put(
            base + "/api/agents/" + agent,
            headers=headers,
            data=old_definition | {"tools": ["convert_timezone"]},
        )
        assert rejected.status == 422
        print("PASS 1/2 ready, hidden in the author form, direct save rejected.", flush=True)

        second.send_signal(signal.SIGCONT)
        expect(progress).to_contain_text("2/2", timeout=90000)
        expect(author.locator(TOOL)).to_be_visible()
        expect(author.locator(TOOL)).not_to_be_checked()
        expect(author.locator("[name=name]")).to_have_value("Time conversion")
        expect(author.locator("[name=name]")).to_be_focused()
        expect(author.locator("[value=weather]")).to_be_checked()
        author.locator(TOOL).check()
        author.locator("#save-agent").click()
        expect(author.locator("#start-agent")).to_be_visible()

        def business_receipts(detail):
            assert detail["usage"]["tool_calls"] == len(detail["calls"])
            return [call for call in detail["calls"] if not call["framework"]]

        def conversion(request_id):
            detail = thread_result(task(CONVERT, request_id), "completed")
            (call,) = business_receipts(detail)
            assert call["name"] == "convert_timezone" and call["status"] == "completed"
            assert call["args"]["source_zone"] == "Asia/Shanghai"
            assert call["args"]["target_zone"] == "America/New_York"
            assert datetime.fromisoformat(call["args"]["time"]) == datetime(2026, 1, 12, 9)
            assert call["result"]["local_time"] == "2026-01-11 20:00"
            assert detail["version"] == 2
            assert detail["usage"]["model_calls"] >= 2
            author.goto(base + "/#thread/" + detail["thread_id"])
            expect(author.locator("#calls")).to_contain_text("2026-01-11 20:00")
            print(
                f"PASS {request_id}, {detail['model']}, {call['result']['local_time']}, "
                "one wheel receipt.",
                flush=True,
            )

        conversion("first-conversion")
        post(
            "/api/threads/" + old["thread_id"] + "/messages",
            {
                "text": CONVERT,
                "request_id": "old-resumed",
                "question_id": old["question_id"],
            },
        )
        resumed = thread_result(old, "completed")
        assert resumed["version"] == 1 and not business_receipts(resumed)
        requests = [
            e["data"]
            for e in resumed["execution_log"][-1]["events"]
            if e["kind"] == "model_request"
        ]
        assert any("weather" in r["tools"] for r in requests)
        assert all("convert_timezone" not in r["tools"] for r in requests)
        with store.connection() as conn:
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM tool_calls WHERE name='convert_timezone'"
            ).fetchone()
            assert cnt_row is not None and cnt_row["cnt"] == 1
        retire(first)
        retire(second)
        pending = task(CONVERT, "third-worker")
        start_worker("vm-c")
        detail = thread_result(pending, "completed")
        (receipt,) = business_receipts(detail)
        assert receipt["name"] == "convert_timezone" and receipt["status"] == "completed"
        assert receipt["result"]["local_time"] == "2026-01-11 20:00"
        (release,) = admin.request.get(base + "/api/plugins").json()["releases"]
        assert any(w["id"] == "vm-c" and w["state"] == "ready" for w in release["workers"])
        assert (tmp / "vm-c").is_dir()
        print(
            "PASS third Worker installed and executed the queued task; resumed old thread "
            "retained only weather.",
            flush=True,
        )
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    suite = parser.add_mutually_exclusive_group()
    suite.add_argument("--builtins-only", action="store_true")
    suite.add_argument("--workspace-delegation", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as directory, ExitStack() as cleanup:
        run(Path(directory), cleanup, args.builtins_only, args.workspace_delegation)
