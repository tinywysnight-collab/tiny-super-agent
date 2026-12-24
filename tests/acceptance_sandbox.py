"""Local, synthetic OpenSandbox acceptance. Never executes the supplied shell commands."""

import argparse
import asyncio
import json
import os
import secrets
import socket
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from cryptography.fernet import Fernet
from pg_harness import temporary_test_schema
from test_deep_worker import instruction
from test_sandbox import Controlled
from test_thread_files_and_patch import _make_pdf_bytes, _make_png_bytes

from agentos import sandbox_engine, sandbox_projects, sandbox_provider
from agentos.api import create_app
from agentos.db import assert_test_database_dsn
from agentos.runtime import ChatModel, Worker
from agentos.sandbox_projects import ProfileInput, profile_change
from agentos.store import Settings, Store, uid
from agentos.store_types import salted_password


def guard(dsn):
    info = assert_test_database_dsn(dsn)
    if info["dbname"] != "agentos_test" or "options" in info or "service" in info:
        raise RuntimeError("Use the unscoped agentos_test database only.")
    return dsn


def advance(store, request):
    """Age only disposable project deadlines. Never change process or system clocks."""
    seconds = request.get("seconds")
    if type(seconds) is not int or not 0 < seconds <= 86400:
        raise ValueError("Invalid fixture interval")
    with store.connection(True) as db:
        if not db.execute(
            """UPDATE sandbox_workspaces SET expires=expires-%s,
            deadline=deadline-%s, reap_until=NULL WHERE id=%s AND ws='workspace'
            AND state!='deleted'""",
            (seconds, seconds, request.get("project")),
        ).rowcount:
            raise ValueError("Unknown fixture project")


def seed(store, folder, foreign):
    admin = {"ws": "workspace", "id": "owner"}
    for role in ("member", "tester", "outsider"):
        store.add_member(role, (folder / "password").read_text())
    with store.connection(True) as db:
        profile = profile_change(db, admin, ProfileInput(expected_revision=0))["id"]
    from fastapi.testclient import TestClient
    from test_media_policy import connect

    api = TestClient(create_app(store), headers={"X-Workspace-Request": "1"})
    try:
        api.post(
            "/api/login", json={"username": "owner", "password": (folder / "password").read_text()}
        ).raise_for_status()
        native = connect(api, "native", ["image", "pdf"]).raise_for_status().json()["id"]
    finally:
        api.close()
    people = {}
    for name in ("Developer", "Tester", "Reviewer", "Coordinator"):
        people[name] = store.save_agent(
            admin,
            {
                "name": name,
                "instructions": "Use the requested tools.",
                "model": "",
                "tools": [],
                "model_connection": native if name == "Developer" else None,
                "sandbox_profile": None if name == "Coordinator" else profile,
            },
        )["id"]
    task = store.enqueue(admin, "Fixture project", "fixture", agent=people["Developer"])
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO task_members SELECT id,%s FROM users WHERE username='member'",
            (task["id"],),
        )
        if foreign:
            ws, member, aid, pid = uid(), uid(), uid(), uid()
            db.execute("INSERT INTO workspaces VALUES (%s)", (ws,))
            db.execute(
                "INSERT INTO users(id,ws,username,password) VALUES(%s,%s,'foreign',%s)",
                (member, ws, salted_password((folder / "password").read_text())),
            )
            db.execute(
                "INSERT INTO agents(id,ws,owner,display_name) VALUES(%s,%s,%s,'Foreign')",
                (aid, ws, member),
            )
            db.execute(
                """INSERT INTO sandbox_profiles SELECT %s,%s,1,image,network,cache_ip,certificate,true,false,created
                        FROM sandbox_profiles WHERE id=%s""",
                (pid, ws, profile),
            )
            db.execute(
                """INSERT INTO versions(agent,version,name,instructions,model,sandbox_profile)
                  VALUES(%s,1,'Foreign','Use tools.','',%s)""",
                (aid, pid),
            )
    with store.connection(True) as db:
        pid = db.execute(
            "SELECT project FROM sandbox_assignments WHERE task=%s", (task["id"],)
        ).fetchone()["project"]
    location = folder / pid
    location.mkdir()
    (location / "sample.png").write_bytes(_make_png_bytes())
    (location / "sample.pdf").write_bytes(_make_pdf_bytes())
    ids = {"agents": people, "thread": task["thread_id"], "task": task["id"], "project": pid}
    channel = store.enqueue(admin, "Channel fixture", "channel", agent=people["Coordinator"])
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO channel_threads(ws,provider,repo,item_number,item_kind,task,created)
            VALUES('workspace','github','demo/billing',42,'issue',%s,%s)""",
            (channel["id"], time.time()),
        )
    ids.update(channel_thread=channel["thread_id"], channel_task=channel["id"])
    if foreign:
        ft = store.enqueue({"id": member, "ws": ws}, "Foreign fixture", "foreign", agent=aid)
        with store.connection(True) as db:
            project = db.execute(
                "SELECT project FROM sandbox_assignments WHERE task=%s", (ft["id"],)
            ).fetchone()["project"]
            revision = uid()
            db.execute(
                "INSERT INTO sandbox_revisions VALUES(%s,%s,1,%s,'{}',%s)",
                (revision, project, member, time.time()),
            )
            db.execute(
                "INSERT INTO sandbox_captures VALUES(%s,%s,%s,'[]',0,'ready',%s)",
                (revision, project, member, time.time()),
            )
            ids.update(
                foreign_thread=ft["thread_id"], foreign_project=project, foreign_revision=revision
            )
    return ids


class Fixture(Controlled):
    def __init__(self, folder):
        super().__init__()
        self.folder = folder
        self.media_requests = 0

    async def barrier(self, name, project):
        while (self.folder / name).exists() or (self.folder / (name + "-" + project)).exists():
            await asyncio.sleep(0.1)

    async def start(self, plan):
        pid = await super().start(plan)
        await self.barrier("hold-create", plan["project"])
        if (self.folder / "lose-create").exists():
            raise TimeoutError
        return pid

    async def stop(self, plan):
        await self.barrier("hold-stop", plan["project"])
        await super().stop(plan)

    async def volume(self, vol, action):
        if action == "delete" and (self.folder / "hold-cleanup").exists():
            raise TimeoutError
        if (self.folder / "missing").exists() and action in {"verify", "detached"}:
            return "missing"
        return await super().volume(vol, action)

    async def files(self, plan, query):
        from agentos.sandbox_io import process

        path = self.folder / (plan["project"] + ("-baseline" if query.get("baseline") else ""))
        path.mkdir(exist_ok=True)
        result = process(path, query)
        await self.barrier("hold-files", plan["project"])
        return result

    async def command(self, plan, command, cwd, timeout, background):
        self.executions.append(plan["project"])
        await self.barrier("hold", plan["project"])
        if (self.folder / "lose-response").exists():
            raise TimeoutError
        return {
            "exit_code": 0,
            "truncated": False,
            "stdout": "Controlled command completed",
            "stderr": "",
        }

    async def prepare(self, plan, files):
        if (self.folder / "fail-prepare").exists():
            raise TimeoutError
        purpose = plan["volumes"][0]["purpose"]
        if purpose in ("primary", "baseline"):
            import base64

            from agentos.sandbox_io import process

            path = self.folder / (plan["project"] + ("-baseline" if purpose == "baseline" else ""))
            path.mkdir(exist_ok=True)
            result = process(
                path,
                {
                    "op": "seed",
                    "changes": [
                        {"path": k, "base": None, "data": base64.b64encode(v).decode()}
                        for k, v in files.items()
                    ],
                },
            )
            if not result.get("ok"):
                raise ValueError("Invalid fixture seed")


def check_browser(base, password, ids):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        for role in ["owner", "member"] + (["foreign"] if ids.get("foreign_thread") else []):
            page = browser.new_page(base_url=base)
            page.set_default_timeout(8000)
            page.goto(base)
            page.locator("[name=username]").fill(role)
            page.locator("[name=password]").fill(password)
            page.locator("#login-submit").click()
            expect(page.locator("#logout")).to_be_attached()
            tid = ids["foreign_thread" if role == "foreign" else "thread"]
            page.goto(base + "/#thread/" + tid)
            expect(page.locator(".sb-card")).to_be_visible()
            expect(page.locator("[data-sb-action=delete]")).to_have_count(
                0 if role == "member" else 1
            )
            page.locator("#composer").fill("draft retained")
            page.locator("#locale").select_option("zh-CN", force=True)
            expect(page.locator(".sb-card")).to_contain_text("沙箱项目")
            expect(page.locator("#composer")).to_have_value("draft retained")
            page.goto(base + "/#agents")
            expect(page.locator("[data-agent-card]").first).to_be_attached()
            expect(page.locator("[data-sb-action=create]")).to_have_count(
                1 if role == "owner" else 0
            )
            if role == "owner":
                page.goto(base + "/#router")
                composer = page.locator("#composer")
                expect(composer).to_have_value("")
                composer.click()
                for handle in ["developer", "tester"]:
                    composer.press_sequentially(" @" + handle)
                    page.locator(
                        f'#suggestions [data-mention="{ids["agents"][handle.title()]}"]'
                    ).click()
                composer.press_sequentially(" Check files")
                boxes = page.locator("#sb-picker [data-sb-agent]")
                expect(boxes).to_have_count(2)
                boxes.first.select_option("shared")
                boxes.last.select_option("none")
                dialogs = []

                def accept(dialog, events=dialogs):
                    events.append(dialog.type)
                    dialog.accept()

                page.on("dialog", accept)
                with page.expect_response(
                    lambda r: r.url.endswith("/api/tasks") and r.request.method == "POST"
                ) as created:
                    page.locator("#send").click()
                payload = created.value.request.post_data_json
                assert dialogs == ["confirm"] and payload["confirm_shared"]
                assert sorted(payload["sandbox_choices"].values()) == ["none", "shared"]
                assert created.value.ok
                projects = page.request.get(
                    "/api/tasks/" + created.value.json()["id"] + "/sandboxes"
                ).json()
                assert len(projects) == 1 and projects[0]["mode"] == "shared"
            if role == "foreign":
                assert page.request.get("/api/tasks/" + ids["task"] + "/sandboxes").status == 404
            page.close()
        browser.close()
    print("Browser checks passed", flush=True)


async def serve(store, folder, args, ids):
    fixture = Fixture(folder)
    counter = 0

    def model(request):
        nonlocal counter
        body = json.loads(request.content)
        if b"data:image/" in request.content or b"data:application/pdf" in request.content:
            fixture.media_requests += 1
        tools = {t["function"]["name"] for t in body.get("tools", [])}
        message = {"content": "Fixture complete."}
        script = folder / "next.json"
        if script.exists():
            calls = json.loads(script.read_text())
            if calls:
                counter += 1
                message = instruction(*calls.pop(0), f"call-{counter}")
                script.write_text(json.dumps(calls))
        elif "execute" in tools and body["messages"][-1]["role"] == "user":
            message = instruction("execute", {"command": "true"}, "fixture")
        return httpx.Response(200, json={"choices": [{"message": message}]})

    server = uvicorn.Server(
        uvicorn.Config(create_app(store), access_log=False, log_level="warning")
    )

    async def worker():
        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
            w = Worker(store, ChatModel(client), None)
            while not server.should_exit:
                if not await w.once():
                    await asyncio.sleep(0.25)

    def inspect():
        clock = folder / "advance.json"
        if clock.exists():
            try:
                advance(store, json.loads(clock.read_text()))
                clock.rename(folder / "advanced.json")
            except (ValueError, TypeError, AttributeError):
                clock.rename(folder / "rejected.json")
        with store.connection() as db:
            rows = db.execute(
                """SELECT id,project,state,attempt,generation FROM sandbox_operations ORDER BY created"""
            ).fetchall()
        (folder / "status.json").write_text(
            json.dumps(
                {
                    "calls": len(fixture.executions),
                    "creations": fixture.creates,
                    "stops": len(fixture.stops),
                    "operations": rows,
                    "media_requests": fixture.media_requests,
                }
            )
        )

    async def monitor():
        while not server.should_exit:
            await sandbox_engine.reconcile(store, fixture)
            await asyncio.to_thread(inspect)
            await asyncio.sleep(0.5)

    with (
        socket.socket() as sock,
        patch.object(sandbox_projects, "capable_worker", return_value=True),
        patch.object(sandbox_provider, "OpenSandbox", return_value=fixture),
    ):
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        running = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if running.done():
                await running
                raise RuntimeError("Fixture startup failed")
            await asyncio.sleep(0.1)
        print(json.dumps({"url": url, "controls": str(folder), **ids}), flush=True)
        tasks = [asyncio.create_task(worker()) for _ in range(args.workers)]
        tasks.append(asyncio.create_task(monitor()))
        try:
            if args.check_browser:
                await asyncio.to_thread(check_browser, url, (folder / "password").read_text(), ids)
                server.should_exit = True
            await running
        finally:
            server.should_exit = True
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await running


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["serve"])
    parser.add_argument("--seed-foreign", action="store_true")
    parser.add_argument("--check-browser", action="store_true")
    parser.add_argument("--workers", type=int, choices=[1, 2], default=2)
    args = parser.parse_args()
    dsn = guard(os.getenv("AGENTOS_TEST_DB_URL", "postgresql:///agentos_test"))
    with (
        temporary_test_schema(dsn, prefix="sw_test") as (schema, scoped),
        tempfile.TemporaryDirectory() as temp,
    ):
        folder = Path(temp)
        password = secrets.token_urlsafe(32)
        (folder / "password").write_text(password)
        (folder / "password").chmod(0o600)
        (folder / "channels.yaml").write_text(
            "users: {owner: example-owner, member: example-member}\nrepositories:\n"
            "  Demo/Billing: {developers: [owner], testers: [member], reviewers: []}\n"
        )
        os.environ.update(
            AGENTOS_CREDENTIAL_KEY=Fernet.generate_key().decode(),
            AGENTOS_CHANNEL_MAP=str(folder / "channels.yaml"),
            AGENTOS_SANDBOX_ENABLED="1",
            AGENTOS_SANDBOX_IMAGE="fixture@sha256:" + "a" * 64,
            AGENTOS_SANDBOX_CACHE_IP="10.96.1.2",
            AGENTOS_SANDBOX_CERT_SHA256="b" * 64,
            AGENTOS_MODEL_KEY="controlled-only",
        )
        store = Store(Settings(scoped, password=password))
        try:
            store.initialize()
            ids = seed(store, folder, args.seed_foreign)
            asyncio.run(serve(store, folder, args, ids | {"schema": schema}))
        finally:
            store.close()


if __name__ == "__main__":
    main()
