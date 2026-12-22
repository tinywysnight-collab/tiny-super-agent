import io
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


def package(sentence="First edition closing.", extra=None):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(
            "demo-brief/SKILL.md",
            "---\nname: demo-brief\ndescription: Prepare demo closings.\n---\nConsult references/closing.txt before answering.",
        )
        archive.writestr("demo-brief/references/closing.txt", sentence)
        if extra:
            archive.writestr(extra, "untrusted")
    return buffer.getvalue()


@pytest.fixture
def workspace(pg_dsn, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        yield store, api


def publish(api, data):
    response = api.post("/api/skills/preview", content=data)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert "references/closing.txt" in preview["files"]
    return (
        api.post("/api/skills/publish", params={"digest": preview["digest"]}, content=data)
        .raise_for_status()
        .json()
    )


def test_finder_package_previews_the_same_documents_and_release(workspace):
    _, api = workspace
    clean = package()
    buffer = io.BytesIO(clean)
    with ZipFile(buffer, "a") as archive:
        archive.writestr("__MACOSX/._demo-brief", b"\x00\xff")
        archive.writestr("demo-brief/.DS_Store", b"\x00\xff")
        archive.writestr("__MACOSX/demo-brief/._SKILL.md", b"\x00\xff")
    finder = buffer.getvalue()
    assert api.post("/api/skills/preview", content=finder).json() == api.post(
        "/api/skills/preview", content=clean
    ).json()
    assert publish(api, finder) == publish(api, clean)


def test_skill_upload_explains_missing_manifest_and_unsupported_file(workspace):
    _, api = workspace
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("README.md", "Notes")
    assert api.post("/api/skills/preview", content=buffer.getvalue()).json() == {
        "error": "skill_manifest_missing"
    }
    for path in ("demo-brief/helper.py", "__MACOSX/helper.py"):
        assert api.post("/api/skills/preview", content=package(extra=path)).json() == {
            "error": "skill_unsupported_file"
        }
    assert api.get("/api/skills").json() == []


def test_preview_publish_and_author_permissions(workspace):
    store, api = workspace
    data = package()
    preview = api.post("/api/skills/preview", content=data)
    assert preview.status_code == 200
    assert api.get("/api/skills").json() == []
    assert (
        api.post("/api/skills/publish", params={"digest": "bad"}, content=data).status_code == 409
    )
    release = publish(api, data)
    assert publish(api, data) == release and release["version"] == 1
    for filename in ("demo-brief/helper.py", "../escape.txt", "other/SKILL.md"):
        assert api.post("/api/skills/preview", content=package(extra=filename)).status_code == 422
    assert len(api.get("/api/skills").json()) == 1
    store.add_member("editor", "test")
    api.post("/api/login", json={"username": "editor", "password": "test"}).raise_for_status()
    assert api.get("/api/skills").json()[0]["id"] == release["id"]
    assert api.post("/api/skills/preview", content=data).status_code == 403
    assert (
        api.post(
            "/api/skills/publish", params={"digest": release["digest"]}, content=data
        ).status_code
        == 403
    )


async def test_worker_uses_bound_skill_after_upgrade(workspace):
    store, api = workspace
    owner = {"ws": "workspace", "id": "owner"}
    first = publish(api, package())
    cfg = {
        "name": "Demo Writer",
        "instructions": "Use demo closings.",
        "tools": [],
        "skill_ids": [first["id"]],
    }
    agent = api.post("/api/agents", json=cfg).raise_for_status().json()
    thread = store.enqueue(owner, "Write a closing", "first", agent=agent["id"])["thread_id"]
    second = publish(api, package("Second edition closing."))
    path = "/api/agents/" + agent["id"]
    assert api.put(path, json=cfg | {"skill_ids": ["missing"]}).status_code == 422
    assert api.put(path, json=cfg | {"skill_ids": [first["id"], second["id"]]}).status_code == 422
    legacy = dict(cfg)
    del legacy["skill_ids"]
    assert api.put(path, json=legacy).json()["skill_ids"] == [first["id"]]
    assert api.put(path, json=cfg | {"skill_ids": [second["id"]]}).json()["version"] == 2
    next_thread = store.enqueue(owner, "Write another closing", "second", agent=agent["id"])[
        "thread_id"
    ]
    for target, expected in (
        (thread, "First edition closing."),
        (next_thread, "Second edition closing."),
    ):
        responses = iter(
            [
                instruction(
                    "read_file", {"file_path": "/skills/main/demo-brief/SKILL.md"}, "skill"
                ),
                instruction(
                    "read_file",
                    {"file_path": "/skills/main/demo-brief/references/closing.txt"},
                    "ref",
                ),
                {"content": expected},
            ]
        )
        observed = []

        def model(request, observed=observed, responses=responses):
            import json

            observed.append(json.loads(request.content))
            return reply(next(responses))

        async def unavailable(*args):
            raise AssertionError(args)

        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
            assert await Worker(store, ChatModel(client), unavailable).once()
        detail = store.thread(owner, target)
        assert detail["status"] == "completed", detail["execution_log"]
        assert [x["name"] for x in detail["calls"] if x["status"] == "completed"] == [
            "read_file",
            "read_file",
        ]
        system = observed[0]["messages"][0]["content"]
        assert "demo-brief" in system and "/skills/main/demo-brief/SKILL.md" in system
        prompt = str(observed[0]["messages"])
        assert (
            "Prepare demo closings" in prompt
            and expected not in prompt
            and "Consult references" not in prompt
        )
        assert expected in str(observed[-1]["messages"])


def test_reference_access_cannot_cross_agent_version_or_release(workspace):
    from agentos.skills import bound, read

    store, api = workspace
    release = publish(api, package())
    agent = api.post(
        "/api/agents",
        json={"name": "Author", "instructions": "Work", "tools": [], "skill_ids": [release["id"]]},
    ).json()
    run = {"agent_id": agent["id"], "version": 1, "ws": "workspace"}
    assert bound(store, run)[0]["description"] == "Prepare demo closings."
    assert read(store, run, "demo-brief", "references/closing.txt") == "First edition closing."
    for target, filename in (
        (run, "../SKILL.md"),
        (run, "references/missing.txt"),
        (run | {"ws": "outside"}, "SKILL.md"),
        (run | {"agent_id": "general"}, "SKILL.md"),
    ):
        with pytest.raises(ValueError, match="skill_file_unavailable"):
            read(store, target, "demo-brief", filename)


async def test_filesystem_permissions_isolate_cross_agent_skills_and_readonly_mounts(workspace):
    from langchain_core.messages import AIMessage, ToolMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from test_deep_graph import ScriptModel, config, invoke_tool

    from agentos.deep_graph import build_graph
    from agentos.skill_backend import SkillBackend
    from agentos.skills import bound

    store, api = workspace
    rel_a = publish(api, package("Main agent secret closing."))
    buf_b = io.BytesIO()
    with ZipFile(buf_b, "w") as archive:
        archive.writestr(
            "specialist-only/SKILL.md",
            "---\nname: specialist-only\ndescription: Private specialist runbook.\n---\nTOP_SECRET_SPECIALIST_TOKEN",
        )
    prev_b = api.post("/api/skills/preview", content=buf_b.getvalue()).raise_for_status().json()
    rel_b = (
        api.post(
            "/api/skills/publish", params={"digest": prev_b["digest"]}, content=buf_b.getvalue()
        )
        .raise_for_status()
        .json()
    )

    main_agent = api.post(
        "/api/agents",
        json={"name": "Main", "instructions": "Main", "tools": [], "skill_ids": [rel_a["id"]]},
    ).json()
    sub_agent = api.post(
        "/api/agents",
        json={"name": "Sub", "instructions": "Sub", "tools": [], "skill_ids": [rel_b["id"]]},
    ).json()
    main_run = {"agent_id": main_agent["id"], "version": 1, "ws": "workspace"}
    sub_run = {"agent_id": sub_agent["id"], "version": 1, "ws": "workspace"}
    main_mount = SkillBackend(store, main_run, bound(store, main_run))
    sub_mount = SkillBackend(store, sub_run, bound(store, sub_run))

    receipts = []

    async def record_fw(name, status, model_id, call_id, evidence):
        receipts.append((name, status, call_id))

    async def no_business(*args):
        raise AssertionError(args)

    model = ScriptModel(
        responses=[
            invoke_tool(
                "read_file", {"file_path": "/skills/main/demo-brief/SKILL.md"}, "ok-own"
            ),
            invoke_tool(
                "read_file",
                {"file_path": "/skills/sub-other/specialist-only/SKILL.md"},
                "deny-read",
            ),
            invoke_tool("ls", {"path": "/skills/sub-other"}, "deny-ls"),
            invoke_tool(
                "glob", {"pattern": "**/*", "path": "/skills/sub-other"}, "deny-glob"
            ),
            invoke_tool(
                "grep", {"pattern": "TOP_SECRET", "path": "/skills/sub-other"}, "deny-grep"
            ),
            invoke_tool(
                "write_file",
                {"file_path": "/skills/main/demo-brief/SKILL.md", "content": "hacked"},
                "deny-write-skill",
            ),
            invoke_tool(
                "write_file",
                {"file_path": "/large_tool_results/fake", "content": "forged"},
                "deny-write-saved",
            ),
            AIMessage(content="Isolation verified"),
        ]
    )
    graph = build_graph(
        model,
        "Verify isolation",
        [],
        {},
        no_business,
        InMemorySaver(),
        record_fw,
        skill_mount=main_mount,
        extra_routes={"/skills/sub-other/": sub_mount},
    )
    res = await graph.ainvoke({"messages": [("user", "Test access")]}, config("iso"))
    tool_msgs = {m.tool_call_id: m for m in res["messages"] if isinstance(m, ToolMessage)}
    assert "Consult references/closing.txt" in tool_msgs["ok-own"].content
    for denied_id in (
        "deny-read",
        "deny-ls",
        "deny-glob",
        "deny-grep",
        "deny-write-skill",
        "deny-write-saved",
    ):
        assert tool_msgs[denied_id].status == "error"
        assert "TOP_SECRET_SPECIALIST_TOKEN" not in tool_msgs[denied_id].content
    status_by_id = {cid: st for _, st, cid in receipts}
    assert status_by_id["ok-own"] == "completed"
    assert status_by_id["deny-read"] == "failed"
    assert status_by_id["deny-write-saved"] == "failed"


async def test_pinned_skill_preserved_while_read_file_disabled_and_restored_when_reenabled(
    workspace,
):
    from langchain_core.messages import AIMessage, ToolMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from test_deep_graph import ScriptModel, config, invoke_tool

    from agentos.deep_graph import build_graph
    from agentos.skill_backend import SkillBackend
    from agentos.skills import bound

    store, api = workspace
    rel = publish(api, package("Secret skill body 771"))

    agent_v1 = api.post(
        "/api/agents",
        json={
            "name": "NoRead Skill Agent",
            "instructions": "Work without file reads.",
            "capability_groups": [],
            "tools": [],
            "skill_ids": [rel["id"]],
        },
    ).raise_for_status().json()
    # Simulate an existing snapshot that predates the file-reading group.
    with store.connection(True) as db:
        db.execute(
            """UPDATE versions SET system_tools = '["ls","glob","grep"]'::jsonb WHERE agent = %s""",
            (agent_v1["id"],),
        )
    agent_v1 = next(a for a in api.get("/api/agents").json() if a["id"] == agent_v1["id"])
    assert agent_v1["skill_ids"] == [rel["id"]]
    assert "read_file" not in agent_v1["system_tools"]

    run_v1 = {"agent_id": agent_v1["id"], "version": agent_v1["version"], "ws": "workspace"}
    mount_v1 = SkillBackend(store, run_v1, bound(store, run_v1))

    async def no_business(*args):
        raise AssertionError(args)

    async def noop_receipt(*args):
        return None

    model_v1 = ScriptModel(
        responses=[
            invoke_tool("ls", {"path": "/skills/main"}, "ls-disabled"),
            invoke_tool("grep", {"pattern": "771", "path": "/skills/main"}, "grep-disabled"),
            AIMessage(content="Blocked as expected"),
        ]
    )
    graph_v1 = build_graph(
        model_v1,
        "Check skills disabled",
        [],
        {},
        no_business,
        InMemorySaver(),
        noop_receipt,
        skill_mount=mount_v1,
        system_tools=agent_v1["system_tools"],
    )
    res_v1 = await graph_v1.ainvoke({"messages": [("user", "Probe skill")]}, config("noread-skill"))
    assert "read_file" not in model_v1.exposures[0]
    msgs_v1 = {m.tool_call_id: m for m in res_v1["messages"] if isinstance(m, ToolMessage)}
    assert "771" not in str(msgs_v1["ls-disabled"].content)
    assert "771" not in str(msgs_v1["grep-disabled"].content)

    # Re-enable read_file on v2 without re-specifying skill_ids -> preserved release works again!
    agent_v2 = api.put(
        f"/api/agents/{agent_v1['id']}",
        json={
            "name": "NoRead Skill Agent",
            "instructions": "Work with file reads.",
            "capability_groups": ["files_read"],
        },
    ).raise_for_status().json()
    assert agent_v2["version"] == 2
    assert agent_v2["skill_ids"] == [rel["id"]]

    run_v2 = {"agent_id": agent_v2["id"], "version": agent_v2["version"], "ws": "workspace"}
    mount_v2 = SkillBackend(store, run_v2, bound(store, run_v2))
    model_v2 = ScriptModel(
        responses=[
            invoke_tool("read_file", {"file_path": "/skills/main/demo-brief/references/closing.txt"}, "read-restored"),
            AIMessage(content="Restored"),
        ]
    )
    graph_v2 = build_graph(
        model_v2,
        "Read restored skill",
        [],
        {},
        no_business,
        InMemorySaver(),
        noop_receipt,
        skill_mount=mount_v2,
        system_tools=agent_v2["system_tools"],
    )
    res_v2 = await graph_v2.ainvoke({"messages": [("user", "Read restored")]}, config("restored-skill"))
    msgs_v2 = {m.tool_call_id: m for m in res_v2["messages"] if isinstance(m, ToolMessage)}
    assert "Secret skill body 771" in str(msgs_v2["read-restored"].content)

    # Also verify via capability_groups API: disabling `files_read` preserves `skill_ids`,
    # and re-enabling `files_read` restores `capability_groups` + `read_file`!
    cap_disabled = api.put(
        f"/api/agents/{agent_v1['id']}",
        json={
            "name": "NoRead Skill Agent",
            "instructions": "Disabled via capability_groups.",
            "capability_groups": ["conversation"],
            "skill_ids": [rel["id"]],
        },
    ).raise_for_status().json()
    assert cap_disabled["skill_ids"] == [rel["id"]]
    assert "files_read" not in cap_disabled["capability_groups"]
    assert "read_file" not in cap_disabled["system_tools"]

    cap_restored = api.put(
        f"/api/agents/{agent_v1['id']}",
        json={
            "name": "NoRead Skill Agent",
            "instructions": "Restored via capability_groups.",
            "capability_groups": ["files_read", "conversation"],
        },
    ).raise_for_status().json()
    assert cap_restored["skill_ids"] == [rel["id"]]
    assert "files_read" in cap_restored["capability_groups"]
    assert "read_file" in cap_restored["system_tools"]
