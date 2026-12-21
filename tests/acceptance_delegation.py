"""Exercise in-process specialist SubAgent delegation, sibling tool completion, and Worker restart recovery."""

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
from legacy_delegation import historical_task
from mcp_fixture import app, ledger
from playwright.sync_api import expect, sync_playwright
from test_deep_worker import instruction

from agentos.store import Settings, Store


def verify(base: str, password: str, restart_worker, store, start_worker) -> None:
    """Compatibility entry point for live single-thread SubAgent delegation verification."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        page = browser.new_page()
        page.goto(base)
        page.locator("[name=username]").fill("owner")
        page.locator("[name=password]").fill(password)
        page.locator("#login-submit").click()
        expect(page.locator("#logout")).to_be_attached()
        api = page.request

        def create(name: str, instructions: str, tools=()) -> str:
            page.goto(base + "/#new")
            page.locator("[name=name]").fill(name)
            page.locator("[name=instructions]").fill(instructions)
            for item in tools:
                page.locator(f'input[name=tools][value="{item}"]').check()
            expect(page.locator("input[name=delegate_ids]")).to_have_count(0)
            page.locator("#save-agent").click()
            expect(page.locator("#start-agent")).to_be_visible()
            return page.url.split("#agent/")[1]

        venue = create(
            "Venue Assistant",
            "Ask the member for the venue city if missing, then confirm the venue plan.",
        )
        notes = create(
            "Notes Assistant",
            "Draft a concise two-bullet checklist for the event.",
        )
        leader = create(
            "Project Assistant",
            "Delegate venue confirmation and event checklist to your configured workspace specialists.",
        )
        definitions = api.get(base + "/api/agents").json()
        assert all("delegate_ids" not in a for a in definitions)
        by_id = {a["id"]: a for a in definitions}
        task = store.enqueue(
            {"ws": "workspace", "id": "owner"},
            "Prepare tomorrow's demo: confirm the venue city (ask me if missing) and draft the checklist.",
            "legacy-plan",
            agent=leader,
        )
        historical_task(store, task, by_id[leader], [by_id[venue], by_id[notes]])
        start_worker()
        page.goto(base + "/#thread/" + task["thread_id"])
        expect(page.locator("[data-thread-status]")).to_be_attached()
        thread_id = page.url.split("#thread/")[1]
        endpoint = base + "/api/threads/" + thread_id

        expires = time.monotonic() + 180
        pending = None
        while time.monotonic() < expires:
            root = api.get(endpoint).json()
            if root["status"] == "failed":
                raise AssertionError(root["execution_log"][-1])
            if root["status"] in {"waiting", "completed"}:
                pending = root
                break
            time.sleep(0.3)
        assert pending is not None
        if pending["status"] == "waiting":
            restart_worker(pending["id"])
            page.reload()
            page.locator("#composer").fill("Shanghai")
            page.locator("#send").click()
            while time.monotonic() < expires:
                root = api.get(endpoint).json()
                if root["status"] == "completed":
                    pending = root
                    break
                if root["status"] == "failed":
                    raise AssertionError(root["execution_log"][-1])
                time.sleep(0.3)
        assert pending["status"] == "completed"
        assert len(api.get(base + "/api/tasks").json()) == 1
        assert pending["usage"] == api.get(base + "/api/usage").json()
        browser.close()


def main() -> None:
    with ExitStack() as stack:
        stack.enter_context(TemporaryDirectory())
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        provider = "http://127.0.0.1:" + str(listener.getsockname()[1])
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        base = "http://127.0.0.1:" + str(port)

        read_tool_id = ""

        @app.post("/v1/chat/completions")
        async def chat(request: Request):
            payload = await request.json()
            messages = payload["messages"]
            sys_text = messages[0]["content"]
            last = messages[-1]
            if "Coordinate PR and release target." in sys_text:
                if last["role"] == "user":
                    return {
                        "choices": [
                            {
                                "message": {
                                    "tool_calls": [
                                        *instruction(
                                            "task",
                                            {
                                                "description": "Read PR 17 summary",
                                                "subagent_type": "pr-reader",
                                            },
                                            "sub-pr",
                                        )["tool_calls"],
                                        *instruction(
                                            "task",
                                            {
                                                "description": "Confirm target environment",
                                                "subagent_type": "release-planner",
                                            },
                                            "sub-rel",
                                        )["tool_calls"],
                                    ]
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 40, "completion_tokens": 12},
                    }
                return {
                    "choices": [
                        {
                            "message": {
                                "content": "PR 17 (Fix checkout totals) ready for staging."
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 60, "completion_tokens": 10},
                }
            if "Read PR 17 via MCP." in sys_text:
                if last["role"] == "user":
                    return {
                        "choices": [
                            {
                                "message": instruction(
                                    read_tool_id,
                                    {"repo": "demo/billing", "number": 17},
                                    "mcp-read-17",
                                )
                            }
                        ],
                        "usage": {"prompt_tokens": 30, "completion_tokens": 8},
                    }
                return {
                    "choices": [{"message": {"content": "PR 17: Fix checkout totals."}}],
                    "usage": {"prompt_tokens": 45, "completion_tokens": 6},
                }
            if last["role"] == "user":
                return {
                    "choices": [
                        {
                            "message": instruction(
                                "ask_user",
                                {"text": "Which target environment?"},
                                "ask-env",
                            )
                        }
                    ],
                    "usage": {"prompt_tokens": 25, "completion_tokens": 6},
                }
            return {
                "choices": [{"message": {"content": "Target environment: staging."}}],
                "usage": {"prompt_tokens": 35, "completion_tokens": 6},
            }

        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        service = pool.submit(server.run, sockets=[listener])
        stack.callback(setattr, server, "should_exit", True)
        from pg_harness import temporary_test_schema

        _schema, pg_dsn = stack.enter_context(temporary_test_schema(prefix="acc_del"))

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

        def stop(process: subprocess.Popen[bytes]) -> None:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

        def launch(*args: str) -> subprocess.Popen[bytes]:
            process = subprocess.Popen(
                [sys.executable, "-m", "agentos.main", *args],
                env=env,
                stdout=subprocess.DEVNULL,
            )
            stack.callback(stop, process)
            return process

        ledger.clear()
        api_proc = launch("serve", "--port", str(port))
        client = stack.enter_context(
            httpx.Client(base_url=base, headers={"X-Workspace-Request": "1"})
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if api_proc.poll() is not None or service.done():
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
                    "name": "Bearer GitHub",
                    "url": provider + "/bearer",
                    "github": True,
                    "auth": "bearer",
                },
            )
            .raise_for_status()
            .json()
        )
        client.put(
            f"/api/mcp/servers/{reg['id']}/credential",
            json={"token": "alice-read", "url": provider + "/bearer"},
        ).raise_for_status()
        client.post(f"/api/mcp/servers/{reg['id']}/refresh").raise_for_status()
        read_tool = next(
            t for t in client.get("/api/tools").json()["definitions"] if t["name"] == "read_pr"
        )
        read_tool_id = read_tool["id"]

        pr_sub = (
            client.post(
                "/api/agents",
                json={
                    "name": "PR Reader",
                    "instructions": "Read PR 17 via MCP.",
                    "tools": [read_tool_id],
                },
            )
            .raise_for_status()
            .json()
        )
        rel_sub = (
            client.post(
                "/api/agents",
                json={
                    "name": "Release Planner",
                    "instructions": "Ask for the target environment.",
                    "tools": [],
                },
            )
            .raise_for_status()
            .json()
        )
        leader = (
            client.post(
                "/api/agents",
                json={
                    "name": "Release Lead",
                    "instructions": "Coordinate PR and release target.",
                    "tools": [],
                },
            )
            .raise_for_status()
            .json()
        )

        browser = stack.enter_context(sync_playwright()).chromium.launch(
            channel=os.getenv("AGENTOS_BROWSER", "chrome")
        )
        stack.callback(browser.close)
        page = browser.new_page(base_url=base)
        page.goto(base)
        page.locator("[name=username]").fill("owner")
        page.locator("[name=password]").fill("acceptance-only")
        page.locator("#login-submit").click()

        task = (
            client.post(
                "/api/tasks",
                json={
                    "agent_id": leader["id"],
                    "request_id": "del-1",
                    "text": "Prepare release for PR 17.",
                },
            )
            .raise_for_status()
            .json()
        )
        thread = task["thread_id"]
        fixture = Store(Settings(pg_dsn, password="acceptance-only"))
        stack.callback(fixture.close)
        historical_task(fixture, task, leader, [pr_sub, rel_sub])
        fixture.initialize()
        worker_a = launch("worker")
        page.goto(base + "/#thread/" + thread)
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "waiting", timeout=30000
        )
        assert [item["tool"] for item in ledger if "tool" in item] == ["read_pr"]

        # Restart Worker while subagent B is paused; subagent A already finished read_pr!
        stop(worker_a)
        worker_b = launch("worker")
        page.locator("#composer").fill("staging")
        page.locator("#send").click()
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "completed", timeout=30000
        )

        detail = client.get("/api/threads/" + thread).raise_for_status().json()
        assert worker_a.pid != worker_b.pid and worker_b.poll() is None
        assert len(client.get("/api/tasks").raise_for_status().json()) == 1
        assert "Fix checkout totals" in detail["messages"][-1]["text"]
        # Completed sibling subagent's MCP tool was NOT re-executed after Worker restart!
        assert [item["tool"] for item in ledger if "tool" in item] == ["read_pr"]
        assert detail["usage"] == client.get("/api/usage").raise_for_status().json()
        print(
            "PASS: single thread in-process SubAgent delegation, sibling preserved across Worker restart, usage reconciled."
        )


if __name__ == "__main__":
    main()
