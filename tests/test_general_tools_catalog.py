"""Tests for Tasks 1.2–1.5: 23-tool catalog, versioned system_tools, wire aliases, and runtime deselection."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.deep_graph import wire_name
from agentos.general_tools import (
    LEGACY_DEFAULT_SYSTEM_TOOLS,
    MAIN_ONLY_SYSTEM_TOOLS,
    RESERVED_MODEL_NAMES,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
    resolve_persisted_call_target,
)
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.sqlite_import import import_sqlite_workspace
from agentos.store import RESERVED_TOOL_NAMES, Settings, Store, salted_password

EXPECTED_23_TOOLS = (
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
    "task",
    "write_todos",
    "ask_user",
    "web_search",
    "web_fetch",
    "apply_patch",
    "export_file",
    "current_time",
    "tool_search",
    "context_info",
    "read_todos",
    "compact_conversation",
    "search_history",
    "send_update",
    "sleep",
    "rename_thread",
)


def _login(client: TestClient, username: str = "owner", password: str = "testing-secret") -> dict[str, Any]:
    res = client.post("/api/login", json={"username": username, "password": password})
    assert res.status_code == 200
    return dict(res.json())


def test_23_system_tool_inventory_and_wire_reservations() -> None:
    assert SYSTEM_TOOL_NAMES == EXPECTED_23_TOOLS
    assert len(SYSTEM_TOOL_NAMES) == 23
    assert set(SYSTEM_TOOL_DEFINITIONS) == set(EXPECTED_23_TOOLS)
    assert MAIN_ONLY_SYSTEM_TOOLS == frozenset(
        {"search_history", "rename_thread", "send_update", "export_file", "task"}
    )
    assert LEGACY_DEFAULT_SYSTEM_TOOLS == (
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "glob",
        "grep",
        "task",
        "write_todos",
        "ask_user",
    )
    # Wheel upload RESERVED_TOOL_NAMES stays separate so wheels named web_fetch / apply_patch / search_history can upload.
    for ext_name in ("web_fetch", "apply_patch", "search_history"):
        assert ext_name not in RESERVED_TOOL_NAMES
        assert ext_name in RESERVED_MODEL_NAMES
        expected_alias = "agentos_wheel_" + hashlib.sha256(ext_name.encode()).hexdigest()[:48]
        assert wire_name(ext_name) == expected_alias

    for mcp_res_tool in ("list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"):
        assert mcp_res_tool in RESERVED_MODEL_NAMES

    # Legacy pre-upgrade bare wheel call resolution vs new post-upgrade requirement
    target_legacy = resolve_persisted_call_target(
        "web_fetch",
        system_tools_raw=None,
        normalized_system_tools=list(LEGACY_DEFAULT_SYSTEM_TOOLS),
        external_tools=["web_fetch"],
        framework=False,
    )
    assert target_legacy == ("external", "web_fetch")

    target_builtin = resolve_persisted_call_target(
        "web_fetch",
        system_tools_raw=["web_fetch"],
        normalized_system_tools=["web_fetch"],
        external_tools=["web_fetch"],
        framework=True,
    )
    assert target_builtin == ("system", "web_fetch")


def test_agent_api_system_tools_defaults_omission_null_and_legacy_normalization(
    pg_dsn_factory: Callable[[], str],
    tmp_path: Path,
) -> None:
    pg_dsn = pg_dsn_factory()
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.add_member("bea", "bea-secret")

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        _login(client)
        catalog = client.get("/api/tools").json()
        assert catalog["system_tools"] == list(EXPECTED_23_TOOLS)
        assert catalog["tools"] == []

        (general,) = client.get("/api/agents").json()
        assert general["id"] == "general"
        assert general["system_tools"] == list(EXPECTED_23_TOOLS)
        assert general["tools"] == []

        # POST with omitted system_tools -> all 23; omitted tools -> []
        created = client.post(
            "/api/agents",
            json={"name": "Default Agent", "instructions": "Assist."},
        )
        assert created.status_code == 200
        c_row = created.json()
        assert c_row["system_tools"] == list(EXPECTED_23_TOOLS)
        assert c_row["tools"] == []
        assert c_row["version"] == 1

        # Idempotent PUT alongside watchdog_mode and reordered system_tools does NOT bump version
        reordered = list(reversed(EXPECTED_23_TOOLS))
        same = client.put(
            f"/api/agents/{c_row['id']}",
            json={
                "name": "Default Agent",
                "instructions": "Assist.",
                "system_tools": reordered,
                "tools": [],
                "watchdog_mode": "inherit",
            },
        )
        assert same.status_code == 200
        assert same.json()["version"] == 1

        # PUT omitting system_tools preserves current selection; explicit [] clears it
        cleared = client.put(
            f"/api/agents/{c_row['id']}",
            json={
                "name": "Default Agent",
                "instructions": "Assist.",
                "system_tools": ["web_fetch"],
                "tools": [],
            },
        )
        assert cleared.status_code == 200
        assert cleared.json()["version"] == 2
        assert cleared.json()["system_tools"] == ["web_fetch"]

        preserved = client.put(
            f"/api/agents/{c_row['id']}",
            json={
                "name": "Default Agent",
                "instructions": "Updated instructions.",
            },
        )
        assert preserved.status_code == 200
        assert preserved.json()["version"] == 3
        assert preserved.json()["system_tools"] == ["web_fetch"]

        zeroed = client.put(
            f"/api/agents/{c_row['id']}",
            json={
                "name": "Default Agent",
                "instructions": "Updated instructions.",
                "system_tools": [],
            },
        )
        assert zeroed.status_code == 200
        assert zeroed.json()["version"] == 4
        assert zeroed.json()["system_tools"] == []

        # Explicit null, duplicates, unknown names, or inconsistent legacy web_search -> 422
        for bad_payload in (
            {"name": "Bad1", "instructions": "x", "system_tools": None, "tools": []},
            {"name": "Bad2", "instructions": "x", "system_tools": [], "tools": None},
            {"name": "Bad3", "instructions": "x", "system_tools": ["ls", "ls"], "tools": []},
            {"name": "Bad4", "instructions": "x", "system_tools": ["not_a_tool"], "tools": []},
            {"name": "Bad5", "instructions": "x", "system_tools": ["ls"], "tools": ["builtin:web_search"]},
        ):
            assert client.post("/api/agents", json=bad_payload).status_code == 422

        # Non-admin POST/PUT -> 403
        _login(client, "bea", "bea-secret")
        assert (
            client.post("/api/agents", json={"name": "No", "instructions": "No"}).status_code
            == 403
        )
        assert (
            client.put(
                f"/api/agents/{c_row['id']}",
                json={"name": "No", "instructions": "No"},
            ).status_code
            == 403
        )

    # Verify legacy NULL row normalization & sqlite_import preservation of system_tools IS NULL
    old_db = tmp_path / "legacy.db"
    with closing(sqlite3.connect(old_db)) as raw, raw:
        raw.executescript(
            """
            PRAGMA user_version=2;
            CREATE TABLE workspaces(id TEXT PRIMARY KEY);
            CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en');
            CREATE TABLE routers(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
            CREATE TABLE agents(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL, display_name TEXT NOT NULL);
            CREATE TABLE versions(agent TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, tools TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(agent, version));
            INSERT INTO workspaces VALUES ('ws_legacy');
            INSERT INTO routers VALUES ('r_leg', 'ws_legacy', 'u_leg');
            INSERT INTO agents VALUES ('a_leg', 'ws_legacy', 'u_leg', 'Legacy Agent');
            INSERT INTO versions VALUES ('a_leg', 1, 'Legacy Agent', 'Old prompt', '["web_search"]', '');
            """
        )
        raw.execute(
            "INSERT INTO users VALUES ('u_leg', 'ws_legacy', 'leg_owner', ?, 'en')",
            (salted_password("secret"),),
        )
    legacy_store = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    import_sqlite_workspace(legacy_store, old_db)
    with legacy_store.connection() as db:
        raw_ver = db.execute(
            "SELECT system_tools, tools FROM versions WHERE agent = 'a_leg' AND version = 1"
        ).fetchone()
        assert raw_ver is not None
        assert raw_ver["system_tools"] is None
    leg_agents = legacy_store.agents({"ws": "ws_legacy", "id": "u_leg"})
    assert leg_agents[0]["system_tools"] == [*LEGACY_DEFAULT_SYSTEM_TOOLS, "web_search"]
    assert leg_agents[0]["tools"] == []


async def test_zero_tools_and_write_only_and_deferred_mcp_runtime_gating(pg_dsn: str) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 1. All tools cleared: omits "tools" and "tool_choice" from /chat/completions and rejects forged read_file
    zero_agent = store.save_agent(
        owner,
        {"name": "Zero Tools", "instructions": "Chat only.", "system_tools": [], "tools": []},
    )
    t_zero = store.enqueue(owner, "Hello", "req-zero", agent=zero_agent["id"])
    captured_payloads: list[dict[str, Any]] = []

    def model_zero(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured_payloads.append(body)
        return httpx.Response(
            200,
            json={
                "id": "cmpl-zero",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Hi without tools!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(model_zero)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once()
    assert len(captured_payloads) == 1
    assert "tools" not in captured_payloads[0]
    assert "tool_choice" not in captured_payloads[0]
    assert store.thread(owner, t_zero["thread_id"])["status"] == "completed"

    # Forged read_file when zero tools selected -> fails run with invalid_tool
    t_forged = store.enqueue(owner, "Try forged read", "req-forged", agent=zero_agent["id"])

    def model_forged(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "cmpl-forged",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call-forged-1",
                                    "type": "function",
                                    "function": {
                                        "name": "read_file",
                                        "arguments": json.dumps({"file_path": "/secret.txt"}),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(model_forged)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once()
    d_forged = store.thread(owner, t_forged["thread_id"])
    assert d_forged["status"] == "failed"
    assert d_forged["execution_log"][-1]["error"] == "invalid_tool"

    # 2. write_file-only Agent: initializes without ValueError, offers ONLY write_file, blocks overwrite when edit_file is off
    write_only = store.save_agent(
        owner,
        {
            "name": "Write Only",
            "instructions": "Write files.",
            "system_tools": ["write_file"],
            "tools": [],
        },
    )
    t_write = store.enqueue(owner, "Create and try overwrite", "req-write-only", agent=write_only["id"])
    write_turns: list[dict[str, Any]] = []

    def model_write_only(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        write_turns.append(body)
        turn = len(write_turns)
        if turn == 1:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-w1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "w-create",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {"file_path": "/a.txt", "content": "first"}
                                            ),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
                },
            )
        if turn == 2:
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-w2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "w-overwrite",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {"file_path": "/a.txt", "content": "second"}
                                            ),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 18, "completion_tokens": 5, "total_tokens": 23},
                },
            )
        last_tool_msg = body["messages"][-1]
        return httpx.Response(
            200,
            json={
                "id": "cmpl-w3",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": f"Overwrite result: {last_tool_msg['content']}",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 24, "completion_tokens": 8, "total_tokens": 32},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(model_write_only)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once()
    offered_write_only = [f["function"]["name"] for f in write_turns[0]["tools"]]
    assert offered_write_only == ["write_file"]
    d_write = store.thread(owner, t_write["thread_id"])
    assert d_write["status"] == "completed"
    assert "edit_file" in d_write["messages"][-1]["text"]


async def test_legacy_bare_wheel_checkpoint_resumes_plugin_while_new_turn_rejects_bare_name(
    pg_dsn: str,
    tmp_path: Path,
) -> None:
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from test_worker_plugins import FILENAME, wheel

    from agentos.db import jsonb
    from agentos.deep_graph import build_graph, wire_name
    from agentos.rollouts import Rollouts
    from agentos.worker_plugins import WorkerPlugins

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    fleet = Rollouts(store)
    blob = wheel(entry="web_fetch = agentos_timezone:tool")
    digest = fleet.upload("agentos-timezone", "1.0.0", FILENAME, blob)["digest"]
    registry = WorkerPlugins(tmp_path)
    defs = await registry.load(digest, FILENAME, blob)
    fleet.register("a", "new")
    assert fleet.report("a", "new", digest, defs, None)["accepted"]
    with store.connection(True) as db:
        # Pre-upgrade Agent version: system_tools IS NULL, tools = ["web_fetch"]
        db.execute(
            "INSERT INTO agents (id, ws, owner, display_name) VALUES ('leg-fetch', 'workspace', 'owner', 'Legacy Fetch')"
        )
        db.execute(
            """INSERT INTO versions (agent, version, name, instructions, system_tools, tools, model)
               VALUES ('leg-fetch', 1, 'Legacy Fetch', 'Use wheel.', NULL, %s, '')""",
            (jsonb(["web_fetch"]),),
        )

    # 1. Seed a pre-upgrade failed checkpoint with a pending bare ToolCall(name="web_fetch")
    t_legacy = store.enqueue(owner, "Resume bare wheel call", "req-leg-ckpt", agent="leg-fetch")
    claimed1 = store.claim(worker=("a", "new"))
    assert claimed1 is not None
    assert claimed1["system_tools_raw"] is None
    assert "web_fetch" not in claimed1["system_tools"]
    assert claimed1["tools"] == ["web_fetch"]

    branch1 = f"{t_legacy['thread_id']}:{claimed1['lease']}"
    async with store.db.async_checkpointer_pool() as pg_pool:
        saver = AsyncPostgresSaver(pg_pool)
        # Build a temporary graph with bare web_fetch to write the pre-upgrade checkpoint state
        from langchain_core.language_models import BaseChatModel
        from langchain_core.outputs import ChatGeneration, ChatResult

        class _PreUpgradeModel(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "pre-upgrade"

            def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
                return self

            def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                id="pre-upgrade-ai-1",
                                content="",
                                tool_calls=[
                                    {
                                        "id": "bare-wheel-call-1",
                                        "name": "web_fetch",
                                        "args": {
                                            "time": "2026-01-12 09:00",
                                            "source_zone": "Asia/Shanghai",
                                            "target_zone": "America/New_York",
                                        },
                                    }
                                ],
                            )
                        )
                    ]
                )

        async def _abort_before_tool(*args: Any) -> object:
            raise RuntimeError("crash_before_tool_finishes")

        async def _noop_fw(*args: Any) -> None:
            return None

        g_pre = build_graph(
            _PreUpgradeModel(),
            "Pre-upgrade",
            ["web_fetch"],
            registry.definitions,
            _abort_before_tool,
            saver,
            _noop_fw,
            system_tools=claimed1["system_tools"],
            system_tools_raw=None,
            legacy_checkpoint_ai_ids={"pre-upgrade-ai-1"},
        )
        with pytest.raises(RuntimeError, match="crash_before_tool_finishes"):
            await g_pre.ainvoke(
                {"messages": [("user", "Resume bare wheel call")]},
                {"configurable": {"thread_id": branch1}},
                durability="sync",
            )
        snap = await saver.aget_tuple({"configurable": {"thread_id": branch1}})
        assert snap is not None
        failed_ref = {"lease": claimed1["lease"], "checkpoint_id": snap.checkpoint["id"]}
    store.finish(claimed1, "failed", "tool_failed", failed_checkpoint_ref=failed_ref)

    # Now rerun from checkpoint on the post-upgrade Worker: pending bare "web_fetch" must dispatch to wheel!
    store.rerun(owner, t_legacy["id"], "req-leg-rerun")
    rerun_turns: list[dict[str, Any]] = []

    def model_post_upgrade_resume(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        rerun_turns.append(body)
        return httpx.Response(
            200,
            json={
                "id": "cmpl-post-resume",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Resumed wheel!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(model_post_upgrade_resume)) as http:
        worker = Worker(store, ChatModel(http, registry.definitions), Adapter(http, registry).call)
        assert await worker.once(("a", "new"))

    d_leg = store.thread(owner, t_legacy["thread_id"])
    assert d_leg["status"] == "completed"
    # On the post-upgrade model turn, ONLY the explicit agentos_wheel_<48hex> alias was offered (not bare web_fetch!)
    offered_names = {f["function"]["name"] for f in rerun_turns[0]["tools"]}
    assert wire_name("web_fetch") in offered_names
    assert "web_fetch" not in offered_names
    wheel_calls = [c for c in d_leg["calls"] if not c["framework"]]
    assert len(wheel_calls) == 1
    assert wheel_calls[0]["name"] == "web_fetch"
    assert wheel_calls[0]["status"] == "completed"
    assert wheel_calls[0]["result"]["local_time"] == "2026-01-11 20:00"

    # 2. On a NEW post-upgrade model turn, bare "web_fetch" is rejected with invalid_tool!
    t_new_bare = store.enqueue(owner, "New turn bare call", "req-new-bare", agent="leg-fetch")

    def model_forged_bare(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "cmpl-forged-bare",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "forged-bare-1",
                                    "type": "function",
                                    "function": {
                                        "name": "web_fetch",
                                        "arguments": json.dumps(
                                            {
                                                "time": "2026-01-12 09:00",
                                                "source_zone": "Asia/Shanghai",
                                                "target_zone": "America/New_York",
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 15, "completion_tokens": 5, "total_tokens": 20},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(model_forged_bare)) as http:
        worker = Worker(store, ChatModel(http, registry.definitions), Adapter(http, registry).call)
        assert await worker.once(("a", "new"))
    d_bare = store.thread(owner, t_new_bare["thread_id"])
    assert d_bare["status"] == "failed"
    assert d_bare["execution_log"][-1]["error"] == "invalid_tool"


def test_visible_grants_follow_current_version(pg_dsn, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    visible = [
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "glob",
        "grep",
        "task",
        "ask_user",
        "web_search",
        "web_fetch",
        "apply_patch",
        "export_file",
        "current_time",
        "search_history",
        "send_update",
        "rename_thread",
    ]
    hidden = {
        "tool_search",
        "context_info",
        "write_todos",
        "read_todos",
        "compact_conversation",
        "sleep",
    }
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        _login(api)
        catalog = api.get("/api/tools").json()
        assert [d["id"] for d in catalog["system_definitions"] if d["show_in_agent_ui"]] == visible
        assert set(catalog["system_tools"]) == hidden.union(visible)
        base = {"name": "Tool tester", "instructions": "Help"}
        response = (
            api.post("/api/agents", json=dict(base, visible_system_tools=["ls"]))
            .raise_for_status()
            .json()
        )
        aid = response["id"]
        url = "/api/agents/" + aid

        def saved():
            return next(a for a in api.get("/api/agents").json() if a["id"] == aid)

        def edit(**fields):
            api.put(url, json=base | fields).raise_for_status()
            return set(saved()["system_tools"])

        assert set(saved()["system_tools"]) == hidden | {"ls"}
        for bad in [None, "ls", ["ls", "ls"], ["sleep"], ["external"], ["unknown"]]:
            assert api.put(url, json=dict(base, visible_system_tools=bad)).status_code == 422
        assert (
            api.put(url, json=dict(base, system_tools=[], visible_system_tools=[])).status_code
            == 422
        )
        assert saved()["version"] == 1
        assert edit(system_tools=["sleep"]) == {"sleep"}
        assert edit(instructions="Help again") == {"sleep"}
        assert edit(visible_system_tools=["read_file"]) == {"sleep", "read_file"}
        assert edit(visible_system_tools=[]) == set()
        assert edit(instructions="No tools") == set()
        assert edit(visible_system_tools=["ls"]) == {"ls"}
        with store.connection() as db:
            db.execute(
                "UPDATE versions SET system_tools=NULL WHERE agent=%s AND version=%s",
                (aid, saved()["version"]),
            )
        assert edit(visible_system_tools=["web_search"]) == {"web_search", "write_todos"}
        assert edit(system_tools=[]) == set()
        api.post(
            "/api/agents", json=dict(base, name="Empty", visible_system_tools=[])
        ).raise_for_status()
        assert (
            next(a for a in api.get("/api/agents").json() if a["name"] == "Empty")["system_tools"]
            == []
        )
