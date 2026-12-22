"""In-process built-in `general-purpose` subagent delegation, version pinning, and multi-interrupt recovery tests."""

import io
import json
from zipfile import ZipFile

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_workspace import login

from agentos import mcp_connections as mcp
from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def _skill_zip(name: str, description: str, body: str) -> bytes:
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr(
            f"{name}/SKILL.md",
            f"---\nname: {name}\ndescription: {description}\n---\n{body}",
        )
    return buf.getvalue()


async def test_concurrent_subagent_questions_resume_out_of_order_and_across_worker_restart(
    pg_dsn,
):
    settings = Settings(pg_dsn, password="test")
    store = Store(settings)
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    leader = store.save_agent(
        owner,
        {
            "name": "Coordinator",
            "instructions": "Coordinate venue and schedule helpers.",
            "model": "",
            "tools": ["weather"],
        },
    )
    task = store.enqueue(owner, "Plan our launch event", "plan-1", agent=leader["id"])
    thread = task["thread_id"]

    weather_executions = []

    async def tool_fn(name, args):
        weather_executions.append((name, args))
        return {"city": args["city"], "temp": 21}

    def route_model(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        msgs = payload["messages"]
        user_texts = [str(m.get("content") or "") for m in msgs if m.get("role") == "user"]
        prompt0 = user_texts[0] if user_texts else ""
        last = msgs[-1]
        if prompt0.startswith("Ask for city"):
            if last["role"] == "user":
                return reply(instruction("ask_user", {"text": "Which city?"}, "ask-city"))
            if last.get("tool_call_id") == "ask-city":
                city = last["content"].split("\n\n[Remaining budget:")[0]
                return reply(instruction("weather", {"city": city}, "wx-1"))
            return reply({"content": "Venue weather in Shanghai is 21C."})
        if prompt0.startswith("Ask for event date"):
            if last["role"] == "user":
                return reply(instruction("ask_user", {"text": "Which date?"}, "ask-date"))
            date = last["content"].split("\n\n[Remaining budget:")[0]
            return reply({"content": f"Schedule locked for {date}."})
        if last["role"] == "user":
            return reply(
                {
                    "tool_calls": [
                        *instruction(
                            "task",
                            {
                                "description": "Ask for city and fetch weather",
                                "subagent_type": "general-purpose",
                            },
                            "sub-venue",
                        )["tool_calls"],
                        *instruction(
                            "task",
                            {
                                "description": "Ask for event date",
                                "subagent_type": "general-purpose",
                            },
                            "sub-schedule",
                        )["tool_calls"],
                    ]
                }
            )
        return reply({"content": "Event planned: Shanghai (21C) on Friday."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(route_model)) as http:
        assert await Worker(store, ChatModel(http), tool_fn).once()
        d1 = store.thread(owner, thread)
        assert d1["status"] == "waiting"
        assert len(d1["pending_questions"]) == 2
        by_text = {q["text"]: q["question_id"] for q in d1["pending_questions"]}
        assert set(by_text) == {"Which city?", "Which date?"}

        # Answer the SECOND subagent question ("Which date?") first!
        store.enqueue(
            owner, "Friday", "ans-date", thread=thread, question=by_text["Which date?"]
        )
        assert await Worker(store, ChatModel(http), tool_fn).once()

        d2 = store.thread(owner, thread)
        assert d2["status"] == "waiting"
        assert len(d2["pending_questions"]) == 1
        assert d2["pending_questions"][0]["question_id"] == by_text["Which city?"]
        assert d2["pending_questions"][0]["text"] == "Which city?"

    restarted_store = Store(settings)
    restarted_store.initialize()
    restarted_store.enqueue(
        owner, "Shanghai", "ans-city", thread=thread, question=by_text["Which city?"]
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(route_model)) as http:
        assert await Worker(restarted_store, ChatModel(http), tool_fn).once()

    final = restarted_store.thread(owner, thread)
    assert final["status"] == "completed"
    assert final["messages"][-1]["text"] == "Event planned: Shanghai (21C) on Friday."
    assert weather_executions == [("weather", {"city": "Shanghai"})]


async def test_general_purpose_shares_pinned_parent_skills_readonly_and_rejects_named_specialist(
    pg_dsn, monkeypatch
):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        parent_zip = _skill_zip("parent-runbook", "Parent shared skill", "PINNED_V1_SKILL_MARKER")
        p_prev = api.post("/api/skills/preview", content=parent_zip).raise_for_status().json()
        p_rel = (
            api.post("/api/skills/publish", params={"digest": p_prev["digest"]}, content=parent_zip)
            .raise_for_status()
            .json()
        )

        # Workspace peer Agent exists, but `task` must NOT expose or execute it as a subagent!
        api.post(
            "/api/agents",
            json={
                "name": "Analyst",
                "instructions": "Workspace peer instructions.",
                "tools": ["github_readme"],
            },
        ).raise_for_status()
        parent = api.post(
            "/api/agents",
            json={
                "name": "Lead",
                "instructions": "Lead coordinator v1",
                "tools": ["weather"],
                "skill_ids": [p_rel["id"]],
            },
        ).raise_for_status().json()

        task = store.enqueue(owner, "Run helper check", "pin-1", agent=parent["id"])
        thread = task["thread_id"]

        seen_sub_tools: list[set[str]] = []
        sub_step = 0
        parent_step = 0

        def model_fn(req: httpx.Request) -> httpx.Response:
            nonlocal sub_step, parent_step
            payload = json.loads(req.content)
            msgs = payload["messages"]
            sys_text = msgs[0]["content"]
            user_texts = [str(m.get("content") or "") for m in msgs if m.get("role") == "user"]
            prompt0 = user_texts[0] if user_texts else ""
            tool_names = {t["function"]["name"] for t in payload.get("tools", [])}
            if "Lead coordinator" in sys_text and not prompt0.startswith("HELPER_SUBTASK"):
                parent_step += 1
                if parent_step == 1:
                    # First attempt calling retired workspace Agent name via `task` -> fails!
                    return reply(
                        instruction(
                            "task",
                            {"description": "Try retired specialist", "subagent_type": "analyst"},
                            "t-bad-spec",
                        )
                    )
                if parent_step == 2:
                    bad_out = str(msgs[-1]["content"])
                    assert "general-purpose" in bad_out or "analyst" in bad_out
                    return reply(
                        instruction(
                            "task",
                            {
                                "description": "HELPER_SUBTASK inspect skills and weather",
                                "subagent_type": "general-purpose",
                            },
                            "t-gp",
                        )
                    )
                return reply({"content": "Parent synthesized: " + msgs[-1]["content"]})
            seen_sub_tools.append(tool_names)
            sub_step += 1
            if sub_step == 1:
                return reply(instruction("ask_user", {"text": "Confirm target city?"}, "q-1"))
            if sub_step == 2:
                return reply(
                    {
                        "tool_calls": [
                            *instruction(
                                "read_file",
                                {"file_path": "/skills/main/parent-runbook/SKILL.md"},
                                "read-shared-skill",
                            )["tool_calls"],
                            *instruction(
                                "write_file",
                                {
                                    "file_path": "/skills/main/parent-runbook/SKILL.md",
                                    "content": "hacked",
                                },
                                "deny-write-skill",
                            )["tool_calls"],
                            *instruction("weather", {"city": "Singapore"}, "wx-sg")["tool_calls"],
                        ]
                    }
                )
            tool_outputs = {
                m["tool_call_id"]: m["content"]
                for m in msgs
                if m["role"] == "tool"
            }
            assert "PINNED_V1_SKILL_MARKER" in tool_outputs["read-shared-skill"]
            assert (
                "read-only" in tool_outputs["deny-write-skill"].lower()
                or "denied" in tool_outputs["deny-write-skill"].lower()
                or "permission" in tool_outputs["deny-write-skill"].lower()
            )
            return reply({"content": "Helper v1 verified."})

        async def tool_fn(name, args):
            assert name == "weather"
            return {"city": args["city"], "temp": 30}

        async with httpx.AsyncClient(transport=httpx.MockTransport(model_fn)) as http:
            assert await Worker(store, ChatModel(http), tool_fn).once()
            waiting = store.thread(owner, thread)
            assert waiting["status"] == "waiting"

            # Modify parent Agent to v2 while the thread is paused in waiting!
            v2 = (
                api.put(
                    f"/api/agents/{parent['id']}",
                    json={
                        "name": "Lead",
                        "instructions": "Lead coordinator v2",
                        "tools": ["github_readme"],
                        "skill_ids": [],
                    },
                )
                .raise_for_status()
                .json()
            )
            assert v2["version"] == 2

            store.enqueue(
                owner, "Singapore", "ans-sg", thread=thread, question=waiting["question_id"]
            )
            assert await Worker(store, ChatModel(http), tool_fn).once()

        done = store.thread(owner, thread)
        assert done["status"] == "completed"
        assert "Helper v1 verified." in done["messages"][-1]["text"]
        assert all(
            "weather" in tools and "github_readme" not in tools and "task" not in tools
            for tools in seen_sub_tools
        )


async def test_one_subagent_waits_for_mcp_oauth_while_completed_sibling_does_not_rerun(
    pg_dsn, monkeypatch
):
    import socket
    from concurrent.futures import ThreadPoolExecutor

    import mcp_fixture
    import uvicorn

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        base_provider = f"http://127.0.0.1:{port}"
        srv_uv = uvicorn.Server(
            uvicorn.Config(mcp_fixture.app, access_log=False, log_level="error")
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(srv_uv.run, sockets=[listener])
            while not srv_uv.started:
                pass
            try:
                async with httpx.AsyncClient(base_url=base_provider) as p_http:
                    await p_http.post("/reset")
                with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
                    login(api)
                    srv_id = (
                        api.post(
                            "/api/mcp/servers",
                            json={
                                "name": "GitHub",
                                "url": base_provider + "/bearer",
                                "auth": "bearer",
                                "github": True,
                            },
                        )
                        .raise_for_status()
                        .json()["id"]
                    )
                    mcp.set_credential(store, srv_id, "owner", {"access_token": "alice-read"})
                    api.post(f"/api/mcp/servers/{srv_id}/refresh").raise_for_status()
                    read_pr = next(
                        c for c in mcp.catalog(store, "workspace") if c["name"] == "read_pr"
                    )
                    # Forget credential so subagent A hits mcp_connection_required!
                    mcp.forget(store, srv_id, "owner")

                    leader = store.save_agent(
                        owner,
                        {
                            "name": "Parent",
                            "instructions": "Run both helpers.",
                            "model": "",
                            "tools": [read_pr["id"], "weather"],
                        },
                    )
                    task = store.enqueue(owner, "Check PR 17 and Shanghai", "m-1", agent=leader["id"])
                    thread = task["thread_id"]

                    weather_calls = 0

                    async def local_tool(name, args):
                        nonlocal weather_calls
                        weather_calls += 1
                        return {"city": args["city"], "temp": 19}

                    def model_fn(req: httpx.Request) -> httpx.Response:
                        payload = json.loads(req.content)
                        msgs = payload["messages"]
                        user_texts = [str(m.get("content") or "") for m in msgs if m.get("role") == "user"]
                        prompt0 = user_texts[0] if user_texts else ""
                        last = msgs[-1]
                        if prompt0.startswith("SUB_GH_PR_17"):
                            if last["role"] == "user":
                                return reply(
                                    instruction(
                                        read_pr["id"],
                                        {"repo": "demo/billing", "number": 17},
                                        "call-pr",
                                    )
                                )
                            return reply({"content": "PR 17 says Fix checkout totals."})
                        if prompt0.startswith("SUB_WX_SHANGHAI"):
                            if last["role"] == "user":
                                return reply(
                                    instruction("weather", {"city": "Shanghai"}, "call-wx")
                                )
                            return reply({"content": "Shanghai is 19C."})
                        if last["role"] == "user":
                            return reply(
                                {
                                    "tool_calls": [
                                        *instruction(
                                            "task",
                                            {
                                                "description": "SUB_GH_PR_17",
                                                "subagent_type": "general-purpose",
                                            },
                                            "t-gh",
                                        )["tool_calls"],
                                        *instruction(
                                            "task",
                                            {
                                                "description": "SUB_WX_SHANGHAI",
                                                "subagent_type": "general-purpose",
                                            },
                                            "t-wx",
                                        )["tool_calls"],
                                    ]
                                }
                            )
                        return reply({"content": "PR 17: Fix checkout totals; Weather: 19C."})

                    async with httpx.AsyncClient(
                        transport=httpx.MockTransport(model_fn)
                    ) as client:
                        assert await Worker(store, ChatModel(client), local_tool).once()
                        waiting = store.thread(owner, thread)
                        assert waiting["status"] == "waiting"
                        assert weather_calls == 1
                        assert waiting["mcp_servers"][0]["id"] == srv_id
                        assert (
                            waiting["mcp_servers"][0]["pending_question"] == waiting["question_id"]
                        )

                        api.put(
                            f"/api/mcp/servers/{srv_id}/credential",
                            json={"token": "alice-read", "url": base_provider + "/bearer"},
                        ).raise_for_status()
                        api.post(
                            f"/api/mcp/servers/{srv_id}/resume",
                            json={"thread": thread, "question": waiting["question_id"]},
                        ).raise_for_status()
                        assert await Worker(store, ChatModel(client), local_tool).once()

                    done = store.thread(owner, thread)
                    assert done["status"] == "completed"
                    assert "Fix checkout totals" in done["messages"][-1]["text"]
                    assert weather_calls == 1
            finally:
                srv_uv.should_exit = True
