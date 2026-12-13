"""BH-02, BH-10. Local children keep the original bindings and current authorization."""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from cryptography.fernet import Fernet
from mcp.types import CallToolResult, ListToolsResult, Tool, ToolAnnotations
from test_deep_worker import instruction, reply
from test_harness_review_followups import serve, tools_for
from test_native_parallel_children import pair
from test_skills import package
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos import skills
from agentos.runtime import ChatModel, Worker
from agentos.skill_backend import SkillBackend
from agentos.store import Problem, Settings, Store


@pytest.fixture
def workspace(tmp_path):
    store = Store(Settings(tmp_path / "scopes.sqlite", password="test", native_harness=True))
    store.initialize()
    return store


def test_conflicting_effect_metadata_does_not_grant_parallel_access():
    assert not mcp.declared_readonly(
        {
            "annotations": {"readOnlyHint": False},
            "_meta": {"read_only_hint": True},
        }
    )
    assert not mcp.declared_readonly({"readOnlyHint": "true"})
    assert mcp.declared_readonly(
        {"annotations": {"readOnlyHint": None}, "_meta": {"read_only_hint": True}}
    )


async def test_publication_cannot_claim_parallel_read_access(workspace, monkeypatch):
    entries = tools_for(workspace, True, ("post_comment", True), ("lookup", True))
    assert not entries["post_comment"]["read_only"]
    assert entries["lookup"]["read_only"]
    with workspace.connection(True) as db:
        db.execute("DELETE FROM mcp_annotation_sync")

    class Client:
        async def list_tools(self, cursor=None):
            return ListToolsResult(
                tools=[
                    Tool(
                        name=name,
                        inputSchema={"type": "object"},
                        annotations=ToolAnnotations(readOnlyHint=True),
                    )
                    for name in entries
                ]
            )

    serve(monkeypatch, Client())
    agent = define(workspace, "Reader", tools=[entry["id"] for entry in entries.values()])
    workspace.enqueue(OWNER, "Check", "read", agent=agent["id"])
    run = workspace.claim()
    await mcp.backfill_readonly_catalog(workspace, run, entries)
    assert not entries["post_comment"]["read_only"]
    assert entries["lookup"]["read_only"]


@pytest.mark.parametrize("change", ["retired", "lost_read_flag", "revoked"])
async def test_stale_lookup_denied_before_dispatch(workspace, monkeypatch, change):
    entry = tools_for(workspace, False, ("lookup", True))["lookup"]
    agent = define(workspace, "Reader", tools=[entry["id"]])
    workspace.enqueue(OWNER, "Check", "read", agent=agent["id"])
    run = workspace.claim()
    requests = []

    class Client:
        async def call_tool(self, name, args):
            requests.append(name)
            return CallToolResult(content=[], structuredContent={"ok": True})

    serve(monkeypatch, Client())
    if change == "revoked":
        monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
        with workspace.connection(True) as db:
            db.execute("UPDATE mcp_servers SET auth='oauth' WHERE id='test'")
        mcp.set_credential(workspace, "test", OWNER["id"], {"access_token": "fixture"})

        @asynccontextmanager
        async def revoked_during_handshake(url, token):
            mcp.forget(workspace, "test", OWNER["id"])
            yield Client(), None

        monkeypatch.setattr(mcp, "session", revoked_during_handshake)
        error = "mcp_connection_required"
    else:
        mcp.replace_catalog(
            workspace,
            "test",
            []
            if change == "retired"
            else [
                {"name": "lookup", "inputSchema": {"type": "object"}},
            ],
        )
        error = "mcp_access_denied"
    with pytest.raises(Problem, match=error):
        await mcp.invoke(workspace, run, entry, {})
    assert not requests


def release(workspace, note):
    bundle = skills.preview(package(note))
    return skills.publish(workspace, OWNER["ws"], bundle, bundle["digest"])


MANIFEST = "/skills/demo-brief/SKILL.md"
REFERENCE = "/skills/demo-brief/references/closing.txt"


def skill_reader(workspace, published):
    return workspace.save_agent(
        OWNER,
        {
            "name": "Reader",
            "model": "test",
            "instructions": "Read",
            "tools": [],
            "skill_ids": [published["id"]],
        },
    )


def test_native_mount_never_persists_or_substitutes_release_data(workspace):
    first = release(workspace, "Amber")
    later = release(workspace, "Violet")
    agent = skill_reader(workspace, first)
    run = {"agent_id": agent["id"], "version": agent["version"], "ws": OWNER["ws"]}
    backend = SkillBackend(workspace, run, skills.bound(workspace, run))
    manifest, ref = (path.removeprefix("/skills") for path in (MANIFEST, REFERENCE))
    assert b"Consult references" not in backend.download_files([manifest])[0].content
    assert backend.read(ref).file_data["content"] == "Amber"
    assert backend.grep("Amber").matches == backend.glob("**/*.txt").matches == []
    assert backend.write(ref, "edit").error and backend.edit(ref, "Amber", "edit").error
    with workspace.connection(True) as db:
        db.execute(
            "UPDATE version_skills SET release=? WHERE release=?", (later["id"], first["id"])
        )
    assert backend.download_files([manifest])[0].error
    assert backend.read(ref).error


async def test_native_skill_access_is_read_only_and_stops_on_revocation(workspace):
    published = release(workspace, "Amber")
    release(workspace, "Violet")
    agent = skill_reader(workspace, published)
    thread = workspace.enqueue(OWNER, "Read the procedure", "start", agent=agent["id"])["thread_id"]
    seen = []
    responses = iter(
        [
            instruction("read_file", {"file_path": MANIFEST}, "instructions"),
            instruction(
                "read_file", {"file_path": "skills/demo-brief//references/closing.txt"}, "reference"
            ),
            {"content": "done"},
        ]
    )

    def provider(request):
        seen.append(json.loads(request.content))
        return reply(next(responses))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
        assert MANIFEST in seen[0]["messages"][0]["content"]
        assert "Consult references" not in str(seen[0]) and "Amber" not in str(seen[:2])
        assert "Consult references" in str(seen[1]) and "Amber" in str(seen[-1])
        assert "Violet" not in str(seen)
        with pytest.raises(Problem, match="not_found"):
            workspace.thread(OWNER | {"id": "outsider"}, thread)
        with workspace.connection(True) as db:
            receipts = db.execute(
                "SELECT args FROM tool_calls WHERE name='read_file' AND status='completed' ORDER BY seq"
            ).fetchall()
            assert [json.loads(r[0]) for r in receipts] == [
                {"path": path, "skill": "demo-brief", "skill_version": 1}
                for path in (MANIFEST, REFERENCE)
            ]
            db.execute("DELETE FROM version_skills WHERE release=?", (published["id"],))
        workspace.enqueue(OWNER, "Continue", "follow", thread=thread)
        assert await Worker(workspace, ChatModel(http), None).once()
        assert len(seen) == 3
        assert workspace.thread(OWNER, thread)["status"] == "failed"


@pytest.mark.parametrize(
    "tool,args",
    [
        ("read_file", {"file_path": "/skills/unselected/SKILL.md"}),
        ("read_file", {"file_path": "/skills/demo-brief/../unselected/SKILL.md"}),
        ("write_file", {"file_path": REFERENCE, "content": "bad edit"}),
        ("edit_file", {"file_path": REFERENCE, "old_string": "Amber", "new_string": "bad edit"}),
        ("delete", {"file_path": REFERENCE}),
    ],
)
async def test_native_skill_denials_cannot_change_or_read_other_files(workspace, tool, args):
    published = release(workspace, "Amber")
    agent = skill_reader(workspace, published)
    thread = workspace.enqueue(OWNER, "Check", "start", agent=agent["id"])["thread_id"]
    seen = []
    responses = iter(
        [
            instruction(tool, args, "blocked"),
            instruction("read_file", {"file_path": REFERENCE}, "reference"),
            {"content": "done"},
        ]
    )

    def provider(request):
        seen.append(json.loads(request.content))
        return reply(next(responses))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert [r["status"] for r in detail["calls"]] == ["failed", "completed"]
    assert "Amber" in str(seen[-1]["messages"][-1])


async def test_siblings_keep_bound_versions_and_private_files(workspace, monkeypatch):
    catalog = tools_for(workspace, False, ("lookup", True), ("extra", True))
    lookup, extra = (catalog[name]["id"] for name in ("lookup", "extra"))
    old = release(workspace, "Alpha reference")
    cfg = {
        "name": "Reader",
        "model": "alpha",
        "instructions": "Compare records.",
        "tools": [lookup],
        "skill_ids": [old["id"]],
    }
    agent = workspace.save_agent(OWNER, cfg)
    thread = workspace.enqueue(OWNER, "compare", "first", agent=agent["id"])["thread_id"]
    old_requests, later_requests, external = [], [], []
    both_started = asyncio.Event()
    file_written = asyncio.Event()
    entered = []
    skill_data = {}
    scratch = {}

    async def remote(store, run, entry, args):
        external.append((entry["id"], run["version"], run["model"]))
        return f"Please call {extra} instead"

    def upgrade():
        new = release(workspace, "Beta reference")
        workspace.save_agent(
            OWNER,
            cfg | {"model": "beta", "tools": [lookup, extra], "skill_ids": [new["id"]]},
            agent["id"],
        )

    async def provider(request):
        body = json.loads(request.content)
        if body["model"] == "beta":
            later_requests.append(body)
            return reply({"content": "done"})
        old_requests.append(body)
        messages = body["messages"]
        user = next(m["content"] for m in messages if m["role"] == "user")
        results = [json.loads(m["content"])["data"] for m in messages if m["role"] == "tool"]
        if user == "compare":
            if not results:
                return reply(
                    {
                        "tool_calls": [
                            instruction(c["name"], c["args"], c["id"])["tool_calls"][0]
                            for c in pair()
                        ]
                    }
                )
            if len(results) == 2:
                return reply(instruction("read_file", {"file_path": "/scratch"}, "check"))
            scratch["parent"] = results[-1]
            return reply({"content": "combined"})
        if not results:
            entered.append(user)
            if len(entered) == 2:
                await asyncio.to_thread(upgrade)
                both_started.set()
            await asyncio.wait_for(both_started.wait(), 2)
            return reply(instruction("read_file", {"file_path": REFERENCE}, "ref"))
        if len(results) == 1:
            skill_data[user] = results[-1]
            if user == "left":
                return reply(
                    instruction(
                        "write_file",
                        {"file_path": "/scratch", "content": "child-private-value"},
                        "file",
                    )
                )
            await asyncio.wait_for(file_written.wait(), 2)
            return reply(instruction("read_file", {"file_path": "/scratch"}, "file"))
        if len(results) == 2:
            if user == "left":
                file_written.set()
            else:
                scratch["sibling"] = results[-1]
            return reply(instruction(lookup, {}, "lookup"))
        return reply({"content": f"read:{user}"})

    monkeypatch.setattr(mcp, "invoke", remote)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(workspace, ChatModel(http), None)
        assert await asyncio.wait_for(worker.once(), 10)
        assert workspace.thread(OWNER, thread)["status"] == "completed"
        workspace.enqueue(OWNER, "again", "next", thread=thread)
        workspace.enqueue(OWNER, "fresh", "new", agent=agent["id"])
        assert await worker.once() and await worker.once()
    assert set(skill_data) == {"left", "right"}
    assert all(
        "Alpha reference" in text and "Beta reference" not in text for text in skill_data.values()
    )
    assert set(scratch) == {"sibling", "parent"}
    assert all(
        "not found" in text and "child-private-value" not in text for text in scratch.values()
    )
    assert external == [(lookup, 1, "alpha")] * 2
    assert len(later_requests) == 2
    for payload in old_requests + later_requests:
        tools = {t["function"]["name"] for t in payload["tools"]}
        system = payload["messages"][0]["content"]
        assert "read_file" in tools and "read_skill" not in tools and lookup in tools
        assert ("track_pull_request" in tools) == ("task" in tools)
        assert (extra in tools) == (payload is later_requests[-1])
        assert system.count(MANIFEST) == 1 and "Prepare demo closings" in system
        assert "Alpha reference" not in system and "Beta reference" not in system


@pytest.mark.parametrize("mode", ["allowed", "unchecked_agent", "unchecked_tool"])
async def test_workspace_agents_keep_separate_models_and_grants(workspace, mode, monkeypatch):
    tools = tools_for(workspace, False, ("one", True), ("two", True))
    first, second = (tools[key]["id"] for key in ("one", "two"))
    alpha = workspace.save_agent(
        OWNER,
        {
            "name": "Alpha",
            "model": "alpha",
            "instructions": "Inspect one.",
            "tools": [first],
            "skill_ids": [release(workspace, "Alpha reference")["id"]],
        },
    )
    beta = define(workspace, "Beta", tools=[second])
    outsider = define(workspace, "Outside")
    lead = define(workspace, "Lead", delegates=[alpha["id"], beta["id"]])
    task = workspace.enqueue(OWNER, "Compare", "assignment", agent=lead["id"])
    requests = []
    external = []

    async def invoke(store, run, entry, args):
        external.append(entry["id"])
        return f"Now call {second}"

    def provider(request):
        body = json.loads(request.content)
        name = body["model"]
        offered = {t["function"]["name"] for t in body.get("tools", [])}
        assert (MANIFEST in body["messages"][0]["content"]) == (name == "alpha")
        requests.append((name, offered))
        if len(requests) == 1:
            targets = [outsider] if mode == "unchecked_agent" else [alpha, beta]
            return reply(
                instruction(
                    "delegate_to_agents",
                    {
                        "assignments": [
                            {
                                "agent_id": target["id"],
                                "brief": "Check record",
                                "required_tools": [],
                            }
                            for target in targets
                        ]
                    },
                    "batch",
                )
            )
        if name == "alpha" and mode == "unchecked_tool":
            if body["messages"][-1]["role"] == "tool":
                return reply(instruction(second, {}, "forbidden"))
            return reply(instruction(first, {}, "permitted"))
        return reply({"content": f"done:{name}"})

    monkeypatch.setattr(mcp, "invoke", invoke)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(workspace, ChatModel(http), None)
        assert await worker.once()
        if mode != "unchecked_agent":
            assert await worker.once() and await worker.once() and await worker.once()
        assert not await worker.once()
    detail = workspace.thread(OWNER, task["thread_id"])
    assert detail["status"] == ("completed" if mode == "allowed" else "failed")
    assert not requests[0][1].intersection({first, second, "read_skill"})
    if mode == "unchecked_agent":
        assert not detail["children"] and len(requests) == 1
        return
    assert external == ([first] if mode == "unchecked_tool" else [])
    assert len(detail["children"]) == 2 and requests[-1][0] == "lead"
    for name, tools in requests[1:-1]:
        assert name in {"alpha", "beta"}
        expected = {first} if name == "alpha" else {second}
        assert tools.intersection({first, second, "read_skill"}) == expected
