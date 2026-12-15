"""Exercise a local MCP OAuth handoff and selected skill through real API and Worker processes."""

import os
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from cryptography.fernet import Fernet
from fastapi import Request
from mcp_fixture import app, ledger
from pg_harness import temporary_test_schema
from playwright.sync_api import expect, sync_playwright
from test_deep_worker import instruction
from test_skills import package


def main():
    with ExitStack() as stack:
        stack.enter_context(TemporaryDirectory())
        _schema, pg_dsn = stack.enter_context(temporary_test_schema(prefix="acc_mcp"))
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        provider = "http://127.0.0.1:" + str(listener.getsockname()[1])
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        base = "http://127.0.0.1:" + str(port)
        body = iter(())
        model_calls = []

        @app.post("/v1/chat/completions")
        async def chat(request: Request):
            model_calls.append((await request.json())["messages"])
            return {"choices": [{"message": next(body)}]}

        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        service = pool.submit(server.run, sockets=[listener])
        stack.callback(setattr, server, "should_exit", True)
        env = os.environ | {
            "AGENTOS_DB": pg_dsn,
            "AGENTOS_PASSWORD": "acceptance-only",
            "AGENTOS_PLUGIN_ADMIN": "owner",
            "AGENTOS_USER": "owner",
            "AGENTOS_HTTPS": "0",
            "AGENTOS_HOST": "127.0.0.1",
            "AGENTOS_MODEL": "local-test",
            "AGENTOS_MODEL_URL": provider + "/v1",
            "AGENTOS_MODEL_KEY": "fixture-only",
            "AGENTOS_CREDENTIAL_KEY": Fernet.generate_key().decode(),
            "AGENTOS_GITHUB_TEST_API": provider,
            "AGENTOS_WORKER_ID": "",
            "AGENTOS_WORKER_TOKEN": "",
        }

        def stop(process):
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

        def launch(*args):
            process = subprocess.Popen(
                [sys.executable, "-m", "agentos.main", *args], env=env, stdout=subprocess.DEVNULL
            )
            stack.callback(stop, process)
            return process

        api = launch("serve", "--port", str(port))
        worker_a = launch("worker")
        client = stack.enter_context(
            httpx.Client(base_url=base, headers={"X-Workspace-Request": "1"})
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if api.poll() is not None or service.done():
                raise RuntimeError("Local service stopped")
            try:
                if server.started and client.get("/").is_success:
                    break
            except httpx.ConnectError:
                pass
            time.sleep(0.1)
        client.post(
            "/api/login", json={"username": "owner", "password": "acceptance-only"}
        ).raise_for_status()
        reg = (
            client.post(
                "/api/mcp/servers",
                json={
                    "name": "Fixture GitHub",
                    "url": provider + "/oauth",
                    "github": True,
                    "auth": "oauth",
                    "client_id": "workspace-test",
                    "callback": base + "/api/mcp/callback",
                },
            )
            .raise_for_status()
            .json()
        )
        prefix = "/api/mcp/servers/" + reg["id"]
        browser = stack.enter_context(sync_playwright()).chromium.launch(
            channel=os.getenv("AGENTOS_BROWSER", "chrome")
        )
        stack.callback(browser.close)
        page = browser.new_page(base_url=base)
        page.goto(base)
        page.locator("[name=username]").fill("owner")
        page.locator("[name=password]").fill("acceptance-only")
        page.locator("#login-submit").click()
        page.goto(base + "/#settings")
        page.get_by_role("button", name="Connect GitHub").click()
        # Simulate a canceled OAuth callback first -> returns cleanly to #settings
        page.goto(base + "/api/mcp/callback?error=access_denied")
        page.wait_for_url(base + "/#settings")
        # Retry from Personal Settings -> authorizes and returns to #settings
        page.get_by_role("button", name="Connect GitHub").click()
        page.get_by_text("Authorize alice").click()
        page.wait_for_url(base + "/#settings")
        client.post(prefix + "/refresh").raise_for_status()
        assert worker_a.poll() is None
        tool = next(
            t for t in client.get("/api/tools").json()["definitions"] if t["name"] == "read_pr"
        )
        archive = package()
        preview = client.post("/api/skills/preview", content=archive).raise_for_status().json()
        release = (
            client.post(
                "/api/skills/publish", params={"digest": preview["digest"]}, content=archive
            )
            .raise_for_status()
            .json()
        )
        agent = (
            client.post(
                "/api/agents",
                json={
                    "name": "Brief writer",
                    "instructions": "Use the demo skill to read the PR.",
                    "tools": [tool["id"]],
                    "skill_ids": [release["id"]],
                },
            )
            .raise_for_status()
            .json()
        )
        client.delete(prefix + "/credential").raise_for_status()
        body = iter(
            [
                instruction(
                    "read_file", {"file_path": "/skills/main/demo-brief/SKILL.md"}, "skill"
                ),
                instruction(
                    "read_file",
                    {"file_path": "/skills/main/demo-brief/references/closing.txt"},
                    "ref",
                ),
                instruction(tool["id"], {"repo": "demo/billing", "number": 17}, "pr"),
                {"content": "Fix checkout totals. First edition closing."},
            ]
        )
        thread = (
            client.post(
                "/api/tasks",
                json={
                    "agent_id": agent["id"],
                    "request_id": "test",
                    "text": "Read PR 17 and use our demo closing.",
                },
            )
            .raise_for_status()
            .json()["thread_id"]
        )
        url = base + "/#thread/" + thread
        page.goto(url)
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "waiting", timeout=30000
        )
        stop(worker_a)
        page.get_by_role("button", name="Reconnect GitHub").click()
        page.get_by_text("Authorize alice").click()
        page.wait_for_url(url)
        worker_b = launch("worker")
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "completed", timeout=30000
        )
        detail = client.get("/api/threads/" + thread).raise_for_status().json()
        assert worker_a.pid != worker_b.pid and worker_b.poll() is None
        completed = [c for c in detail["calls"] if c["status"] == "completed"]
        assert [c["name"] for c in completed] == ["read_file", "read_file", tool["id"]]
        assert (
            completed[-1]["remote_name"] == "read_pr"
            and completed[-1]["server_name"] == "Fixture GitHub"
        )
        assert detail["mcp_servers"][0]["account"] == "alice"
        assert "First edition closing." in str(model_calls[-1]) and "Fix checkout totals" in str(
            model_calls[-1]
        )
        assert [item["tool"] for item in ledger if "tool" in item] == ["read_pr"]
        print(
            "PASS: original thread, two skill reads, one MCP call as alice, fresh Worker process."
        )


if __name__ == "__main__":
    main()
