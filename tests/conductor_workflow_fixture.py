"""Loopback-only workflow acceptance lab. All data lives in a disposable directory."""

import argparse
import asyncio
import html
import json
import os
import re
import secrets
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.testclient import TestClient
from test_deep_worker import instruction
from test_harness_review_followups import tools_for

from agentos.api import create_app, prepare_review, review_configuration
from agentos.runtime import ChatModel, Worker
from agentos.store import Problem, Settings, Store, uid
from agentos.workflow_routing import Assignment, Handler

HEADER = {"X-Workspace-Request": "1"}
OWNER = {"id": "owner", "ws": "workspace"}
CATALOG = "/api/workflows/definitions"
INVENTORY = {
    "name": "Inventory Total",
    "type": "count",
    "configuration": {"counter": "general"},
    "description": "Sum comma-separated labels and counts, e.g. red 3, blue 4.",
}
COMMAND = "/workflow Inventory Total red 3, blue 4"
CONTROLS = (
    "Reset",
    "Restart API",
    "Replace Worker",
    "Restrict Inventory Total",
    "Add overlapping name",
    "Seed tracked source",
    "Emit external message",
    "Emit tool result",
    "Withdraw required grant",
    "Make referenced Agent unavailable",
    "Unregister handler",
    "Restore availability",
    "Controlled reports",
    "Fail second assignment",
    "Empty second report",
    "Drop next response after commit",
    "Replay twice concurrently",
    "Revoke thread access",
    "Fail before commit",
    "Ask once in second assignment",
    "Agent name collision",
    "Ambiguous mention",
    "Ask on next ordinary turn",
    "Fail next Agent selection",
)


def total(text):
    items = re.sub(r"^total\s+", "", text.strip(), flags=re.IGNORECASE).split(",")
    counts = [re.fullmatch(r"\s*[\w-]+\s+([0-9]{1,12})\s*", x) for x in items]
    if all(counts):
        return str(sum(int(x[1]) for x in counts))


def inventory(config, text):
    if total(text) is None:
        raise Problem(422, "Supply counts such as red 3, blue 4")
    return Assignment(config["counter"])


def validate_counter(config):
    if config != INVENTORY["configuration"]:
        raise Problem(422, "invalid_workflow_configuration")
    return config, {"general"}


class Lab:
    def __init__(self, directory, profile):
        self.directory, self.profile = directory, profile
        self.password = secrets.token_urlsafe(12)
        self.store = Store(Settings(directory / (uid() + ".db"), password=self.password))
        self.store.initialize()
        for name in ("member", "guest", "outsider"):
            self.store.add_member(name, self.password)
        with self.store.connection(True) as db:
            db.execute("INSERT INTO workspaces VALUES ('other')")
            db.execute("UPDATE users SET ws='other' WHERE username='outsider'")
            self.member = dict(
                db.execute("SELECT id,ws FROM users WHERE username='member'").fetchone()
            )
        self.flags = set()
        self.generation = 1
        self.assignments = []
        self.replays = []
        self.capture = None
        self.fault = "Controlled reports"
        self.restart = None
        self.handlers = {
            "count": Handler(
                validate_counter,
                inventory,
                lambda db, user, config: (
                    user["username"] != "guest" or "Restrict Inventory Total" not in self.flags
                ),
            )
        }
        self.reader = "general"
        if profile != "inventory-only":
            self.handlers["review"] = Handler(
                review_configuration,
                self.prepare,
                lambda db, user, config: "Withdraw required grant" not in self.flags,
            )
            tools = tools_for(self.store, False, ("lookup", True), ("publish", False))
            self.lookup = tools["lookup"]["id"]
            self.tools = [t["id"] for t in tools.values()]
            self.reader = self.agent("Reader")
            self.plan = {
                "join": "all",
                "parallel": [
                    {"agent_id": self.reader, "instructions": "Check arithmetic"},
                    {"agent_id": self.reader, "instructions": "Check edge cases"},
                ],
                "verify": {
                    "agent_id": self.agent("Checker"),
                    "instructions": "Consolidate supported findings",
                },
            }
        self.registered = self.handlers.copy()
        if profile == "upgrade":
            self.store.enqueue(OWNER, "Existing thread", uid(), agent="general")
            with self.store.connection(True) as db:
                db.executescript("""DROP VIEW workflow_launch_history;
                    DROP TABLE workflow_launches; DROP TABLE workflow_definition_revisions;
                    DROP TABLE workflow_definitions;""")
            self.store.initialize()
        self.mount()
        if profile != "upgrade":
            with TestClient(self.app, headers=HEADER) as api:
                api.post("/api/login", json=self.login("owner")).raise_for_status()
                api.post(CATALOG, json=INVENTORY).raise_for_status()
                if profile == "standard":
                    api.post(
                        CATALOG,
                        json={
                            "name": "Release Check",
                            "type": "review",
                            "description": "Check a supplied change. Supply text or a link and scope.",
                            "configuration": self.plan,
                        },
                    ).raise_for_status()

    def agent(self, name):
        return self.store.save_agent(
            OWNER,
            {"name": name, "instructions": "Check the request", "tools": self.tools, "model": ""},
        )["id"]

    def login(self, name):
        return {"username": name, "password": self.password}

    @asynccontextmanager
    async def client(self, name):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://fixture", headers=HEADER
        ) as api:
            (await api.post("/api/login", json=self.login(name))).raise_for_status()
            yield api

    def consume(self, flag):
        if flag in self.flags:
            self.flags.remove(flag)
            return True
        return False

    def prepare(self, config, text):
        assignment = prepare_review(config, text)

        def start(*args):
            assignment.start(*args)
            if self.consume("Fail before commit"):
                raise Problem(409, "workflow_unavailable")

        return Assignment(assignment.agent_id, start)

    def mount(self):
        self.app = create_app(self.store, workflow_handlers=self.handlers)

        @self.app.middleware("http")
        async def drop(request, call_next):
            path = request.url.path
            if (
                request.method == "POST"
                and (path == "/api/tasks" or path.endswith("/messages"))
                and self.consume("Drop next response after commit")
            ):
                data = await request.json()
                response = await call_next(request)
                if response.status_code == 200:
                    self.capture = path, data, request.cookies["agentos_session"]
                    return JSONResponse({"detail": "Response interrupted"}, status_code=503)
                return response
            return await call_next(request)

    async def control(self, action):
        if action in ("Reset", "Restart API"):
            self.restart = action
        elif action == "Replace Worker":
            self.generation += 1
        elif action == "Add overlapping name":
            async with self.client("owner") as api:
                (await api.post(CATALOG, json=INVENTORY | {"name": "Inventory"})).raise_for_status()
        elif action == "Restore availability":
            self.handlers.update(self.registered)
            self.flags.difference_update({"Withdraw required grant", "Restrict Inventory Total"})
            with self.store.connection(True) as db:
                db.execute("UPDATE agents SET ws='workspace' WHERE id=?", (self.reader,))
        elif action == "Unregister handler":
            self.handlers.pop("review", None)
        elif action == "Make referenced Agent unavailable":
            with self.store.connection(True) as db:
                db.execute("UPDATE agents SET ws='other' WHERE id=?", (self.reader,))
        elif action in ("Controlled reports", "Fail second assignment", "Empty second report"):
            self.fault = action
        elif action == "Replay twice concurrently" and self.capture:
            path, body, token = self.capture
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://fixture",
                headers=HEADER,
                cookies={"agentos_session": token},
            ) as api:
                self.replays = [
                    r.status_code
                    for r in await asyncio.gather(
                        api.post(path, json=body), api.post(path, json=body)
                    )
                ]
        elif action == "Revoke thread access" and self.capture:
            _, body, token = self.capture
            actor = self.store.identity(token)["id"]
            with self.store.connection(True) as db:
                db.execute(
                    """DELETE FROM task_members WHERE member=? AND task=(
                    SELECT task FROM runs WHERE author=? AND request_id=?)""",
                    (actor, actor, body["request_id"]),
                )
        elif action in ("Agent name collision", "Ambiguous mention"):
            self.agent(self.reader if action == "Agent name collision" else "Reader")
        elif action == "Seed tracked source":
            source = self.store.enqueue(
                self.member, "https://github.com/example/demo/pull/2", uid(), agent=self.reader
            )
            with self.store.connection(True) as db:
                db.execute(
                    """INSERT INTO pr_tracks
                    (ws,router,task,source_run,publisher,sync_owner,repo,number,interval_minutes,next_due)
                    SELECT ws,'main',task,id,author,author,'example/demo',2,1,1 FROM runs
                    WHERE task=?""",
                    (source["id"],),
                )
        elif action in ("Emit external message", "Emit tool result"):
            with self.store.connection(True) as db:
                if action == "Emit external message":
                    db.execute(
                        """INSERT INTO messages(task,run,role,text,created)
                        SELECT task,source_run,'external',?,? FROM pr_tracks LIMIT 1""",
                        (COMMAND, time.time()),
                    )
                else:
                    db.execute(
                        """INSERT INTO tool_calls(run,name,args,result,status)
                        SELECT source_run,'lookup','{}',?,'completed' FROM pr_tracks LIMIT 1""",
                        (json.dumps(COMMAND),),
                    )
        elif action in CONTROLS:
            self.flags.add(action)

    def ledger(self):
        with self.store.connection() as db:
            return {
                "worker": self.generation,
                "assignments": self.assignments,
                "replays": self.replays,
                "launches": [
                    dict(x)
                    for x in db.execute("SELECT task,run,revision,method FROM workflow_launches")
                ],
                "receipts": [dict(x) for x in db.execute("SELECT * FROM model_calls")],
                "routing": db.execute("""SELECT count(*) FROM run_events WHERE kind='model_request'
                    AND json_extract(data,'$.stage')='router'""").fetchone()[0],
                "external": db.execute(
                    "SELECT count(*) FROM tool_calls WHERE NOT framework"
                ).fetchone()[0],
            }

    def provider(self, request):
        claim = self.assignments[-1]
        second = claim["slot"] == 1
        if claim["routing"]:
            if self.consume("Fail next Agent selection"):
                return httpx.Response(400)
            text = self.reader
        elif second and self.fault == "Fail second assignment":
            return httpx.Response(400)
        elif second:
            text = "" if self.fault == "Empty second report" else "0 and 1 yield -1"
        elif claim["slot"] == 0:
            text = "2 and 3 yield -1"
        elif claim["final"]:
            text = "Addition uses subtraction. Check 2 and 3, and 0 and 1."
        else:
            text = total(self.payload) or "Ordinary answer"
        message = {"content": text}
        if (second and self.consume("Ask once in second assignment")) or (
            not claim["routing"]
            and not claim["final"]
            and claim["slot"] is None
            and self.consume("Ask on next ordinary turn")
        ):
            message = instruction("ask_user", {"text": "Expected result for 2 and 3?"}, "ask")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": message}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 4},
            },
        )

    @asynccontextmanager
    async def worker(self):
        async def unexpected(*args):
            raise AssertionError("No external tool expected")

        async with httpx.AsyncClient(transport=httpx.MockTransport(self.provider)) as http:
            worker = ObservedWorker(Store(self.store.cfg), ChatModel(http), unexpected)
            worker.lab = self
            yield worker

    async def drain(self):
        async with self.worker() as worker:
            while await worker.once():
                if self.restart:
                    break


class ObservedWorker(Worker):
    async def execute(self, run):
        with self.store.connection() as db:
            slot, final, version, payload = db.execute(
                """SELECT d.position,b.synthesis_run,t.version,r.input
                FROM tasks t JOIN runs r ON r.task=t.id LEFT JOIN delegated_tasks d ON d.child_task=t.id
                LEFT JOIN delegation_batches b ON b.synthesis_run=r.id WHERE r.id=?""",
                (run["id"],),
            ).fetchone()
        self.lab.payload = payload
        self.lab.assignments.append(
            {
                "worker": self.lab.generation,
                "run": run["id"],
                "slot": slot,
                "agent": run["agent_id"],
                "version": version,
                "model": run["model"],
                "tools": run["tools"],
                "routing": bool(run["candidates"]),
                "final": bool(final),
                "skipped": bool(run.get("incomplete_reviews")),
            }
        )
        await super().execute(run)


def controls(lab, path):
    @lab.app.get(path)
    async def panel():
        buttons = " ".join(
            f'<button name="action" value="{label}">{label}</button>' for label in CONTROLS
        )
        ledger = html.escape(json.dumps(lab.ledger(), indent=2))
        return HTMLResponse(
            f"""<!doctype html><title>Workflow fixture</title>
            <h1>Workflow fixture · {lab.profile}</h1>
            <form method="post">{buttons}</form>
            <p>Mode: {lab.fault}. Active: {html.escape(", ".join(sorted(lab.flags)))}</p>
            <a href="{path}">Refresh ledger</a><pre>{ledger}</pre>""",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    @lab.app.post(path)
    async def operate(request: Request):
        from urllib.parse import parse_qs

        if request.headers.get("origin") != str(request.base_url).rstrip("/"):
            raise Problem(403, "access_denied")
        action = parse_qs((await request.body()).decode()).get("action", [""])[0]
        if action not in CONTROLS:
            raise Problem(422, "invalid_action")
        await lab.control(action)
        if lab.restart:
            return HTMLResponse(
                '<meta http-equiv="refresh" content="2">Restarting. Sign in again after reset.'
            )
        return await panel()


async def serve(lab, port):
    server = uvicorn.Server(
        uvicorn.Config(lab.app, host="127.0.0.1", port=port, access_log=False, log_level="warning")
    )
    async with asyncio.TaskGroup() as tasks:
        running = tasks.create_task(server.serve())
        while not running.done():
            generation = lab.generation
            async with lab.worker() as worker:
                while not running.done() and generation == lab.generation:
                    if lab.restart:
                        server.should_exit = True
                        return
                    if not server.started or not await worker.once():
                        await asyncio.sleep(0.25)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Standard includes Release Check and Inventory Total. Inventory-only registers only "
            "the counter. Upgrade reopens a pre-catalog thread. Reset creates a fresh database "
            "and logins. Restart API preserves data. Select a fault before submission. The redacted "
            "ledger records runs, assignments, selected tools, model receipts and replay statuses "
            "without message bodies or session tokens. Controls: " + ", ".join(CONTROLS)
        ),
    )
    parser.add_argument(
        "--profile", choices=["standard", "inventory-only", "upgrade"], default="standard"
    )
    parser.add_argument("--port", type=int, default=5194)
    args = parser.parse_args()
    os.environ.update(
        AGENTOS_PLUGIN_ADMIN="owner",
        AGENTOS_MODEL_KEY="fixture",
        AGENTOS_MODEL_URL="http://fixture.invalid",
    )
    path = "/_fixture/" + secrets.token_urlsafe(24)
    url = f"http://127.0.0.1:{args.port}"
    with tempfile.TemporaryDirectory() as directory:
        lab = Lab(Path(directory), args.profile)
        while True:
            controls(lab, path)
            print(
                f"Workspace {url}\nControls {url}{path}\nTemporary accounts owner (Admin), "
                f"member, guest and outsider. Temporary password {lab.password}",
                flush=True,
            )
            asyncio.run(serve(lab, args.port))
            if lab.restart == "Reset":
                lab = Lab(Path(directory), args.profile)
            elif lab.restart == "Restart API":
                lab.store.initialize()
                lab.mount()
                lab.restart = None
                lab.generation += 1
            else:
                return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
