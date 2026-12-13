"""Generic handoff through the installed rubric and the real Worker."""

import json
import time

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from test_answer_verification import decisions, execute, setup
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_large_answer_verification import GRADER_TOOLS, file_calls
from test_native_revision import DRAFT, FIXED, grader, scripted, start
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.answer_verification import freeze, verify
from agentos.runtime import ChatModel
from agentos.store import Store
from agentos.verification_search import EvidenceFiles

pytestmark = pytest.mark.raw_requests
CURRENT = "Current limit 7."
LATER = "Amended to eight."
DOC = "unrelated\n" * 30 + CURRENT + "\n" + "padding\n" * 20_000 + LATER
REF = "[R1:L31-L31]"


def frozen(tmp_path, ranges, *, body=DOC, answer=FIXED):
    store = setup(tmp_path, designated=False)
    start(store)
    run = store.claim()
    tool = tools_for(store, False, ("policy", True))["policy"]["id"]
    store.tool_call(run, tool, {}, [{"type": "text", "text": body}], "completed", "t", "lookup")
    candidate = {"state": "completed", "text": answer}
    if ranges is not None:
        candidate["_evidence_ranges"] = ranges
    assert freeze(store, run, candidate)
    return store, run


async def check(store, run, *responses, answer=FIXED, budget=999_999):
    model, sent = scripted(*responses)
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        await verify(store, run, ChatModel(client), answer, time.time() + 20, budget)
    [decision] = decisions(store.thread(OWNER, run["thread_id"]))
    return sent, decision


@pytest.mark.parametrize("read", [False, True])
async def test_read_window_saves_one_grading_request_with_strict_json(tmp_path, monkeypatch, read):
    store = setup(tmp_path, designated=False)
    tool = tools_for(store, False, ("policy", True))["policy"]["id"]
    agent = define(store, "Analyst", tools=[tool])
    thread = store.enqueue(OWNER, "Return JSON only.", "a", agent=agent["id"],
                           verification_criteria="Use the observed value.")["thread_id"]
    lookups = []

    async def lookup(*args):
        lookups.append(1)
        return [{"type": "text", "text": DOC}]

    monkeypatch.setattr(mcp, "invoke", lookup)
    steps = [reply(instruction(tool, {}, "saved"))]
    if read:
        steps += [reply(instruction("read_file", {"file_path": "/large_tool_results/saved",
                                                  "offset": 30, "limit": 1}, "page"))]
    steps += [reply(instruction("write_file", {"file_path": "/notes.md", "content": "PRIVATE"}, "n")),
              reply(instruction("read_file", {"file_path": "/notes.md"}, "note")), reply({"content": FIXED})]
    observed = []

    def respond(req):
        if steps:
            return steps.pop(0)
        body = json.loads(req.content)
        observed.append(body)
        if CURRENT in str(body["messages"]):
            return grader()
        return file_calls(("p", "read_file", {"file_path": "/evidence/R1/1.txt", "offset": 30, "limit": 1}))

    await execute(store, respond)
    detail = store.thread(OWNER, thread)
    [decision] = decisions(detail)
    assert len(observed) == decision["attempts"] == (1 if read else 2)
    assert decision["status"] == "passed" and lookups == [1]
    assert decision["evidence_tools"]["handoff"] == int(read)
    if read:
        assert "without rereading" in str(observed[0]["messages"])
    assert decision["evidence_tools"]["citations"] == 0
    assert decision["evidence_tools"]["calls"]["read_file"] == int(not read)
    assert detail["messages"][-1]["text"] == FIXED and decision["checked_references"] == [1]
    assert "PRIVATE" not in str(observed) and "padding" not in str(observed)
    assert CURRENT not in str(detail["execution_log"])
    assert {t["function"]["name"] for t in observed[0]["tools"]} == GRADER_TOOLS


async def test_recheck_resolves_again_and_can_seek_counterevidence(tmp_path):
    store, run = frozen(tmp_path, [REF, REF, "[R1:L30-L31]"])
    lookup = ("amendment", "grep", {"pattern": "Amended", "output_mode": "content"})
    sent, decision = await check(store, run, file_calls(lookup), grader(False), DRAFT,
                                 file_calls(lookup), grader())
    assert decision["status"] == "passed" and decision["attempts"] == 4
    assert decision["evidence_tools"]["handoff"] == 1
    for request in (sent[0], sent[3]):
        assert str(request).count(CURRENT) == 1 and LATER not in str(request)
    assert CURRENT in str(sent[2]) and LATER in str(sent[2]) and not sent[2].get("tools")


@pytest.mark.parametrize("case", ["inline", "legacy", "invalid", "cited", "unknown", "malformed", "partial"])
async def test_priorities_and_unsupported_ranges(tmp_path, case):
    refs = {"legacy": None, "malformed": [17, "text", "[R1:L0-L1]", "[R1:L1-L55]"],
            "unknown": ["[R999:L1-L1]"]}.get(case, [REF])
    if case == "partial":
        files = EvidenceFiles({1: DOC}, partial=[1], ranges=refs)
        assert not files.handoff
        return
    answer = {"invalid": "See [R9:L1-L2]", "cited": "See [R1:L2-L2]"}.get(case, FIXED)
    store, run = frozen(tmp_path, refs, body=CURRENT if case == "inline" else DOC, answer=answer)
    sent, decision = await check(store, run, grader(), answer=answer)
    if case == "invalid":
        assert not sent and decision["grade_detail"] == "invalid_reference"
        return
    assert (decision["status"] == "passed") == (case in ("inline", "cited"))
    assert decision["evidence_tools"]["handoff"] == 0
    assert decision["evidence_tools"]["citations"] == int(case == "cited")
    assert (CURRENT in str(sent)) == (case == "inline")


@pytest.mark.parametrize("bound", ["shared", "run", "context"])
async def test_optional_ranges_respect_weakest_allowance(tmp_path, bound):
    store, run = frozen(tmp_path, [REF])
    if bound == "shared":
        run.update(budget_batch=run["id"], budget_child=False, budget_limit=7_000)
    if bound == "context":
        run["context_window"] = 9_000
    sent, decision = await check(store, run, grader(), budget=7_000 if bound == "run" else 999_999)
    assert len(sent) == 1 and CURRENT not in str(sent)
    assert decision["evidence_tools"]["handoff"] == 0 and not decision["checked_references"]


def test_native_transcript_never_drops_required_messages_or_credits_undelivered_ranges():
    files = EvidenceFiles({1: DOC}, ranges=[REF])
    files.handoff_budget = 100_000
    required = [HumanMessage("request")] + [AIMessage(str(n)) for n in range(29)]
    assert files.prepare_messages(required) == required
    original, passage, draft = files.prepare_messages(required[:2])
    assert original == required[0] and draft == required[1] and CURRENT in passage.text
    assert files.diagnostics["handoff"] == 0 and not files.matched and not files.excerpts


def test_handoff_caps_whole_observations_by_estimated_cost():
    body = "界" * 2000
    files = EvidenceFiles({n: body for n in range(1, 9)}, ranges=[f"[R{n}:L1-L1]" for n in range(1, 9)])
    files.handoff_budget = 100_000
    messages = files.prepare_messages([HumanMessage("ask"), AIMessage("reply")])
    assert len(messages) == 3 and messages[1].text == "[R8:L1-L1]\n" + body


@pytest.mark.parametrize("revoked", [True, False])
async def test_frozen_recovery_rechecks_access_and_never_reruns_lookup(tmp_path, revoked):
    store, run = frozen(tmp_path, [REF])
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")
        if revoked:
            db.execute("UPDATE mcp_tools SET active=0")
    model, sent = scripted(grader())
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, run["thread_id"])
    assert len(sent) == int(not revoked) and len(detail["calls"]) == 1
    if not revoked:
        assert CURRENT in str(sent) and decisions(detail)[0]["status"] == "passed"
        assert detail["messages"][-1]["text"] == FIXED
    else:
        assert detail["status"] == "failed" and "source_unavailable" in str(detail)
