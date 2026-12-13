"""NT-01 and NT-02, using the native worker with scripted model responses."""

import asyncio
import json

import httpx
import pytest
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import HumanMessage
from test_answer_verification import CHECKS, grader, setup
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.evidence_harness import EvidenceHarness
from agentos.runtime import ChatModel, Worker

pytestmark = pytest.mark.raw_requests


@pytest.fixture
def workspace(tmp_path):
    return setup(tmp_path, designated=False)


def scripted(responses, requests):
    steps = iter(responses)

    def provider(request):
        if b"GraderResponse" in request.content:
            return grader(names=[*CHECKS, "Plan"])
        requests.append(json.loads(request.content))
        return reply(next(steps))

    return httpx.MockTransport(provider)


async def test_group_independent_reads_before_dependent_lookup(workspace, monkeypatch):
    ops = tools_for(workspace, False, ("total", True), ("details", True), ("post", False))
    total, details, post = (ops[name]["id"] for name in ("total", "details", "post"))
    agent = define(workspace, "Analyst", tools=[total, details])
    tid = workspace.enqueue(
        OWNER,
        "Get East and West totals, then details for the larger region.",
        "start",
        agent=agent["id"],
    )["thread_id"]
    east_started, west_done = asyncio.Event(), asyncio.Event()
    completed = []

    async def lookup(store, run, entry, args):
        if entry["id"] == post:
            pytest.fail("A withheld operation reached dispatch")
        region = args["region"]
        if entry["id"] == total:
            if region == "East":
                east_started.set()
                await asyncio.wait_for(west_done.wait(), 2)
            else:
                await asyncio.wait_for(east_started.wait(), 2)
                west_done.set()
        completed.append((entry["id"], region))
        return {"region": region, "total": 3 if region == "East" else 5}

    monkeypatch.setattr(mcp, "invoke", lookup)
    requests = []
    responses = [
        {
            "tool_calls": [
                instruction(total, {"region": region}, region)["tool_calls"][0]
                for region in ("East", "West")
            ]
        },
        instruction(details, {"region": "West"}, "detail"),
        {"content": "West has five."},
        instruction(post, {}, "unauthorized"),
    ]
    async with httpx.AsyncClient(transport=scripted(responses, requests)) as http:
        worker = Worker(workspace, ChatModel(http), None)
        assert await worker.once()
        denied = workspace.enqueue(OWNER, "Publish", "next", agent=agent["id"])["thread_id"]
        assert await worker.once()
    assert workspace.thread(OWNER, denied)["status"] == "failed"
    assert completed == [(total, "West"), (total, "East"), (details, "West")]
    receipts = workspace.thread(OWNER, tid)["calls"]
    assert all(r["status"] == "completed" for r in receipts)
    assert [(r["name"], r["args"]["region"]) for r in receipts] == [
        (total, "East"),
        (total, "West"),
        (details, "West"),
    ]
    assert [m["tool_call_id"] for m in requests[1]["messages"] if m["role"] == "tool"] == [
        "East",
        "West",
    ]
    assert post not in str(requests[0])
    prompt = requests[0]["messages"][0]["content"]
    assert "You are the Analyst Agent." in prompt
    assert "independent authorized read-only calls in one turn" in prompt
    assert "dependent calls" in prompt and "writes ordered" in prompt


async def test_continue_from_private_notes_without_saved_results(workspace):
    agent = define(workspace, "Analyst")
    tid = workspace.enqueue(
        OWNER,
        "Compare the catalog regions. Save progress and ask which month.",
        "start",
        agent=agent["id"],
    )["thread_id"]
    path = "/working_notes.md"
    body = "East checked, West pending"
    todo = {"status": "in_progress", "content": "Check West"}
    requests = []
    responses = [
        instruction("write_todos", {"todos": [todo]}, "plan"),
        instruction("write_file", {"file_path": path, "content": body}, "save"),
        instruction("ask_user", {"text": "Which month?"}, "month"),
        instruction("read_file", {"file_path": path}, "resume"),
        instruction(
            "task", {"subagent_type": "general-purpose", "description": "Check West"}, "child"
        ),
        instruction("read_file", {"file_path": path}, "child-read"),
        {"content": "West unavailable."},
        {"content": "May totals unavailable."},
        instruction("read_file", {"file_path": path}, "other-read"),
        {"content": "No records."},
    ]
    async with httpx.AsyncClient(transport=scripted(responses, requests)) as http:
        worker = Worker(workspace, ChatModel(http), None)
        assert await worker.once()
        waiting = workspace.thread(OWNER, tid)
        assert waiting["status"] == "waiting"
        workspace.enqueue(OWNER, "May", "answer", thread=tid, question=waiting["question_id"])
        assert await worker.once()
        workspace.enqueue(OWNER, "Get the notes", "other", agent=agent["id"])
        assert await worker.once()
    assert workspace.thread(OWNER, tid)["status"] == "completed"
    assert body in str([m for m in requests[4]["messages"] if m.get("tool_call_id") == "resume"])
    for index in (6, 9):
        assert body not in str(requests[index]) and "not found" in str(requests[index])
    assert all(body not in req["messages"][0]["content"] for req in requests)
    assert not any(
        e["kind"] == "review_coverage"
        for run in workspace.thread(OWNER, tid)["execution_log"]
        for e in run["events"]
    )
    resumed = requests[3]["messages"][-1]["content"]
    assert body not in resumed and path in resumed and "read_file" in resumed
    assert "1 open" in resumed and "before repeating" in resumed
    assert "edit_file" in resumed and "write_todos" in resumed
    assert "source evidence" in resumed
    child = requests[5]["messages"][0]["content"]
    assert GENERAL_PURPOSE_SUBAGENT["system_prompt"] in child
    assert "independent authorized read-only calls in one turn" in child
    assert "private" in child and "write_todos" in child


@pytest.mark.parametrize("with_tools", [True, False])
async def test_summary_only_points_to_existing_notes_when_tools_are_available(
    workspace, with_tools
):
    workspace.enqueue(OWNER, "Compare regions", "start", agent="general")
    harness = EvidenceHarness(workspace, workspace.claim(), set())
    summary = HumanMessage("Prior progress", additional_kwargs={"lc_source": "summarization"})
    files = {"/working_notes.md": {"content": "Private record"}}
    request = ModelRequest(
        model=FakeListChatModel(responses=["unused"]),
        messages=[summary],
        tools=[{"name": "read_file"}, {"name": "edit_file"}, {"name": "write_todos"}]
        if with_tools
        else [],
        state={"messages": [summary], "files": files},
    )

    async def inspect(view):
        assert view.tools == request.tools
        status = view.messages[-1].text
        assert "Private record" not in status
        assert ("/working_notes.md" in status) == with_tools
        assert ("read_file" in status) == with_tools
        return ModelResponse(result=[])

    await harness.awrap_model_call(request, inspect)
