"""In-process specialist SubAgent delegation, version pinning, and multi-interrupt recovery tests."""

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
    tmp_path,
):
    settings = Settings(tmp_path / "delegation.sqlite", password="test")
    store = Store(settings)
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    venue = store.save_agent(
        owner,
        {
            "name": "Venue Specialist",
            "instructions": "Check venue city.",
            "model": "",
            "tools": ["weather"],
        },
    )
    schedule = store.save_agent(
        owner,
        {
            "name": "Schedule Specialist",
            "instructions": "Confirm schedule date.",
            "model": "",
            "tools": [],
        },
    )
    leader = store.save_agent(
        owner,
        {
            "name": "Coordinator",
            "instructions": "Coordinate venue and schedule specialists.",
            "model": "",
            "tools": [],
            "delegate_ids": [venue["id"], schedule["id"]],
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
        system = payload["messages"][0]["content"]
        last = payload["messages"][-1]
        if "Coordinate venue and schedule specialists." in system:
            if last["role"] == "user":
                return reply(
                    {
                        "tool_calls": [
                            *instruction(
                                "task",
                                {
                                    "description": "Ask for city and fetch weather",
                                    "subagent_type": "venue-specialist",
                                },
                                "sub-venue",
                            )["tool_calls"],
                            *instruction(
                                "task",
                                {
                                    "description": "Ask for event date",
                                    "subagent_type": "schedule-specialist",
                                },
                                "sub-schedule",
                            )["tool_calls"],
                        ]
                    }
                )
            return reply({"content": "Event planned: Shanghai (21C) on Friday."})
        if "Check venue city." in system:
            if last["role"] == "user":
                return reply(instruction("ask_user", {"text": "Which city?"}, "ask-city"))
            if last.get("tool_call_id") == "ask-city":
                city = last["content"].split("\n\n[Remaining budget:")[0]
                return reply(instruction("weather", {"city": city}, "wx-1"))
            return reply({"content": "Venue weather in Shanghai is 21C."})
        assert "Confirm schedule date." in system
        if last["role"] == "user":
            return reply(instruction("ask_user", {"text": "Which date?"}, "ask-date"))
        date = last["content"].split("\n\n[Remaining budget:")[0]
        return reply({"content": f"Schedule locked for {date}."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(route_model)) as http:
        assert await Worker(store, ChatModel(http), tool_fn).once()
        d1 = store.thread(owner, thread)
        assert d1["status"] == "waiting"
        assert len(d1["pending_questions"]) == 2
        by_text = {q["text"]: q["question_id"] for q in d1["pending_questions"]}
        assert set(by_text) == {"Which city?", "Which date?"}

        # Answer the SECOND specialist question ("Which date?") first!
        store.enqueue(
            owner, "Friday", "ans-date", thread=thread, question=by_text["Which date?"]
        )
        assert await Worker(store, ChatModel(http), tool_fn).once()

        d2 = store.thread(owner, thread)
        assert d2["status"] == "waiting"
        assert len(d2["pending_questions"]) == 1
        # The remaining question_id for "Which city?" is preserved verbatim!
        assert d2["pending_questions"][0]["question_id"] == by_text["Which city?"]
        assert d2["pending_questions"][0]["text"] == "Which city?"

    # Simulate Worker restart: open a brand-new Store & Worker against the SQLite DB!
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


async def test_specialist_version_and_skills_stay_pinned_and_isolated_during_wait(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(tmp_path / "pinned.sqlite", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        parent_zip = _skill_zip("parent-secret", "Parent only skill", "PARENT_PRIVATE_MARKER")
        p_prev = api.post("/api/skills/preview", content=parent_zip).raise_for_status().json()
        p_rel = (
            api.post("/api/skills/publish", params={"digest": p_prev["digest"]}, content=parent_zip)
            .raise_for_status()
            .json()
        )

        sub_zip = _skill_zip("sub-runbook", "Sub v1 skill", "SUB_V1_RUNBOOK_MARKER")
        s_prev = api.post("/api/skills/preview", content=sub_zip).raise_for_status().json()
        s_rel = (
            api.post("/api/skills/publish", params={"digest": s_prev["digest"]}, content=sub_zip)
            .raise_for_status()
            .json()
        )

        specialist = api.post(
            "/api/agents",
            json={
                "name": "Analyst",
                "instructions": "PINNED_V1_INSTRUCTIONS",
                "tools": ["weather"],
                "skill_ids": [s_rel["id"]],
            },
        ).raise_for_status().json()
        parent = api.post(
            "/api/agents",
            json={
                "name": "Lead",
                "instructions": "Lead coordinator",
                "tools": ["github_readme"],
                "skill_ids": [p_rel["id"]],
                "delegate_ids": [specialist["id"]],
            },
        ).raise_for_status().json()

        task = store.enqueue(owner, "Run specialist check", "pin-1", agent=parent["id"])
        thread = task["thread_id"]

        seen_sub_systems: list[str] = []
        seen_sub_tools: list[set[str]] = []
        sub_step = 0

        def model_fn(req: httpx.Request) -> httpx.Response:
            nonlocal sub_step
            payload = json.loads(req.content)
            sys_text = payload["messages"][0]["content"]
            tool_names = {t["function"]["name"] for t in payload.get("tools", [])}
            if "Lead coordinator" in sys_text:
                if payload["messages"][-1]["role"] == "user":
                    return reply(
                        instruction(
                            "task",
                            {"description": "Inspect skills and weather", "subagent_type": "analyst"},
                            "t-sub",
                        )
                    )
                return reply({"content": "Parent synthesized: " + payload["messages"][-1]["content"]})
            seen_sub_systems.append(sys_text)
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
                                {"file_path": f"/skills/sub-{specialist['id']}/sub-runbook/SKILL.md"},
                                "read-own-skill",
                            )["tool_calls"],
                            *instruction(
                                "read_file",
                                {"file_path": "/skills/main/parent-secret/SKILL.md"},
                                "read-parent-skill",
                            )["tool_calls"],
                            *instruction("weather", {"city": "Singapore"}, "wx-sg")["tool_calls"],
                        ]
                    }
                )
            tool_outputs = {
                m["tool_call_id"]: m["content"]
                for m in payload["messages"]
                if m["role"] == "tool"
            }
            assert "SUB_V1_RUNBOOK_MARKER" in tool_outputs["read-own-skill"]
            assert "PARENT_PRIVATE_MARKER" not in tool_outputs["read-parent-skill"]
            return reply({"content": "Analyst v1 verified."})

        async def tool_fn(name, args):
            assert name == "weather"
            return {"city": args["city"], "temp": 30}

        async with httpx.AsyncClient(transport=httpx.MockTransport(model_fn)) as http:
            assert await Worker(store, ChatModel(http), tool_fn).once()
            waiting = store.thread(owner, thread)
            assert waiting["status"] == "waiting"

            # Modify specialist to v2 while the thread is paused in waiting!
            v2 = (
                api.put(
                    f"/api/agents/{specialist['id']}",
                    json={
                        "name": "Analyst",
                        "instructions": "MUTATED_V2_INSTRUCTIONS",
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
        assert "Analyst v1 verified." in done["messages"][-1]["text"]
        # Resumed subagent STILL ran pinned v1 instructions and v1 tools ("weather", NOT "github_readme")!
        assert all("PINNED_V1_INSTRUCTIONS" in s and "MUTATED_V2_INSTRUCTIONS" not in s for s in seen_sub_systems)
        assert all("weather" in tools and "github_readme" not in tools for tools in seen_sub_tools)


async def test_one_subagent_waits_for_mcp_oauth_while_completed_sibling_does_not_rerun(
    tmp_path, monkeypatch
):
    import socket
    from concurrent.futures import ThreadPoolExecutor

    import mcp_fixture
    import uvicorn

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "oauth_sub.sqlite", password="testing-secret"))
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

                    gh_sub = store.save_agent(
                        owner,
                        {
                            "name": "GitHub Sub",
                            "instructions": "Read PR.",
                            "model": "",
                            "tools": [read_pr["id"]],
                        },
                    )
                    wx_sub = store.save_agent(
                        owner,
                        {
                            "name": "Weather Sub",
                            "instructions": "Read weather.",
                            "model": "",
                            "tools": ["weather"],
                        },
                    )
                    leader = store.save_agent(
                        owner,
                        {
                            "name": "Parent",
                            "instructions": "Run both specialists.",
                            "model": "",
                            "tools": [],
                            "delegate_ids": [gh_sub["id"], wx_sub["id"]],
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
                        sys_text = payload["messages"][0]["content"]
                        last = payload["messages"][-1]
                        if "Run both specialists." in sys_text:
                            if last["role"] == "user":
                                return reply(
                                    {
                                        "tool_calls": [
                                            *instruction(
                                                "task",
                                                {
                                                    "description": "Read PR 17",
                                                    "subagent_type": "github-sub",
                                                },
                                                "t-gh",
                                            )["tool_calls"],
                                            *instruction(
                                                "task",
                                                {
                                                    "description": "Check Shanghai weather",
                                                    "subagent_type": "weather-sub",
                                                },
                                                "t-wx",
                                            )["tool_calls"],
                                        ]
                                    }
                                )
                            return reply({"content": "PR 17: Fix checkout totals; Weather: 19C."})
                        if "Read PR." in sys_text:
                            if last["role"] == "user":
                                return reply(
                                    instruction(
                                        read_pr["id"],
                                        {"repo": "demo/billing", "number": 17},
                                        "call-pr",
                                    )
                                )
                            return reply({"content": "PR 17 says Fix checkout totals."})
                        assert "Read weather." in sys_text
                        if last["role"] == "user":
                            return reply(
                                instruction("weather", {"city": "Shanghai"}, "call-wx")
                            )
                        return reply({"content": "Shanghai is 19C."})

                    async with httpx.AsyncClient(
                        transport=httpx.MockTransport(model_fn)
                    ) as client:
                        assert await Worker(store, ChatModel(client), local_tool).once()
                        waiting = store.thread(owner, thread)
                        assert waiting["status"] == "waiting"
                        # Sibling weather subagent ALREADY ran once before the pause!
                        assert weather_calls == 1
                        # Parent has tools=[], yet specialist's MCP server surfaces pending_question!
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
                    # Completed sibling weather subagent was NOT re-executed on OAuth resume!
                    assert weather_calls == 1
            finally:
                srv_uv.should_exit = True
