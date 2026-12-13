"""Read-only grading of frozen large receipts through the installed native rubric."""

import json
import time

import httpx
import pytest
from test_answer_verification import CHECKS, decisions, grader, setup
from test_deep_worker import instruction
from test_harness_review_followups import tools_for
from test_workspace_delegation_graph import OWNER

from agentos.answer_verification import verify
from agentos.runtime import ChatModel

pytestmark = pytest.mark.raw_requests
OLD = "Daily check retired."
NEW = "Daily check remains mandatory under the replacement rule."
ANSWER = "The daily check remains mandatory."
SOURCE = OLD + "x" * 160_000 + NEW
CHECK = ("q", "grep", {"pattern": "Daily check", "output_mode": "content"})
GRADER_TOOLS = {"ls", "glob", "read_file", "grep", "GraderResponse"}


def source(tmp_path, content=SOURCE):
    store = setup(tmp_path)
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    store.enqueue(OWNER, "Does the daily check remain mandatory?", "ask", agent="general")
    run = store.claim()
    assert store.tool_call(run, tool, {}, {"text": content}, "completed", "turn", "lookup")
    return store, run


def file_calls(*calls):
    message = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            instruction(name, args, identifier)["tool_calls"][0] for identifier, name, args in calls
        ],
    }
    return httpx.Response(
        200,
        json={
            "id": "provider",
            "model": "test-model",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 45, "completion_tokens": 5, "total_tokens": 50},
        },
    )


async def evaluate(store, run, *replies, answer=ANSWER, budget=999_999, seconds=10):
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        response = replies[len(sent) - 1]
        return response() if callable(response) else response

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await verify(store, run, ChatModel(client), answer, time.time() + seconds, budget)
    detail = store.thread(OWNER, run["thread_id"])
    [decision] = decisions(detail)
    return sent, decision


@pytest.mark.parametrize("correct", [True, False])
async def test_large_source_uses_original_and_replacement_with_only_local_tools(tmp_path, correct):
    store, run = source(tmp_path)
    answer = ANSWER if correct else "The daily check was abolished."
    sent, result = await evaluate(store, run, file_calls(CHECK), grader(correct), answer=answer)
    assert len(sent) == result["attempts"] == 2
    for request in sent:
        assert {t["function"]["name"] for t in request["tools"]} == GRADER_TOOLS
        assert request["tool_choice"] == "required"
    assert "/evidence/R1/1.txt" in str(sent[0])
    assert answer in sent[0]["messages"][-1]["content"]
    assert NEW not in str(sent[0])
    returned = sent[1]["messages"][-2]
    assert returned["role"] == "tool" and OLD in returned["content"] and NEW in returned["content"]
    assert len(returned["content"]) < 10_000
    assert result["status"] == ("passed" if correct else "contradicted")
    assert result["checked_references"] == result["references"] == [1]
    assert result["evidence_tools"]["calls"]["grep"] == 1
    assert result["evidence_tools"]["checked"] == 1 and "search_checks" not in result
    assert "Daily check" not in json.dumps(result)
    assert store.thread(OWNER, run["thread_id"])["usage"]["total"] == 92


async def test_positive_grade_without_delivered_body_never_passes(tmp_path):
    store, run = source(tmp_path)
    sent, result = await evaluate(store, run, grader())
    assert len(sent) == 1 and result["status"] == "unverified"
    assert not result["checked_references"] and not result["revision_attempted"]


@pytest.mark.parametrize("inline", [True, False])
async def test_malformed_arguments_grant_no_credit_on_corrected_grade(tmp_path, inline):
    store, run = source(tmp_path, NEW if inline else SOURCE)
    run["verification_criteria"] = "Check the daily requirement."
    malformed = file_calls(("q", "grep", {"pattern": {"invalid": True}}))
    sent, result = await evaluate(store, run, malformed, grader(names=(*CHECKS, "Task")))
    assert len(sent) == 2 and "Correction:" in sent[1]["messages"][-1]["content"]
    assert result["status"] == ("passed" if inline else "unverified")
    assert result["checked_references"] == ([1] if inline else [])
    assert not any(result["evidence_tools"]["calls"].values())
    assert not result["revision_attempted"]


async def test_broad_search_can_be_narrowed_to_the_later_observation(tmp_path):
    store, run = source(tmp_path, ("Daily check initial.\n" * 9_000) + NEW)
    wide = ("wide", "grep", {"pattern": "Daily check", "max_count": 2, "output_mode": "content"})
    narrow = ("narrow", "grep", {"pattern": "replacement rule", "output_mode": "content"})
    sent, result = await evaluate(store, run, file_calls(wide), file_calls(narrow), grader())
    assert len(sent) == 3 and result["status"] == "passed"
    assert NEW not in str(sent[1]) and NEW in sent[2]["messages"][-2]["content"]
    assert result["evidence_tools"]["calls"]["grep"] == 2


async def test_more_than_thirty_receipts_searches_all_sources(tmp_path):
    store, run = source(tmp_path, OLD)
    for n in range(32):
        store.tool_call(
            run, "record", {}, {"text": NEW if n == 31 else "noise"}, "completed", "turn", str(n)
        )
    sent, result = await evaluate(store, run, file_calls(CHECK), grader())
    assert len(sent) == 2
    assert result["status"] == "passed"
    assert result["checked_references"] == [1, 33]


@pytest.mark.parametrize("favorable", [True, False])
async def test_failed_optional_read_does_not_hide_a_contradiction(tmp_path, favorable):
    store, run = source(tmp_path)
    with store.connection() as db:
        read = db.execute("SELECT tool FROM mcp_readonly_tools").fetchone()[0]
    store.tool_call(
        run,
        read,
        {"appendix": "private"},
        {"error": "mcp_access_denied"},
        "failed",
        "later",
        "optional",
    )
    sent, result = await evaluate(store, run, file_calls(CHECK), grader(favorable))
    assert len(sent) == 2 and "unavailable read" in str(sent[0])
    assert "private" not in str(sent)
    assert result["status"] == ("unverified" if favorable else "contradicted")
    assert result["failed_reads"] == [2]


@pytest.mark.parametrize("hard", ["uncertain", "unclassified", "child", "truncated"])
async def test_a_failed_read_cannot_mask_a_hard_gap(tmp_path, hard):
    store, run = source(tmp_path)
    with store.connection() as db:
        read = db.execute("SELECT tool FROM mcp_readonly_tools").fetchone()[0]
    store.tool_call(run, read, {}, {"error": "mcp_tool_failed"}, "failed", "later", "bad")
    if hard == "uncertain":
        with store.connection(True) as db:
            db.execute(
                "INSERT INTO pending_tool_writes VALUES(?,?,?,?,?)",
                ("reservation", run["task"], "apply", "digest", "dispatch"),
            )
    elif hard == "child":
        run["delegation_results"] = [{"status": "failed", "answer": ""}]
    elif hard == "truncated":
        store.tool_call(run, read, {"k": 1}, {"truncated": True}, "completed", "turn", "part")
    else:
        store.tool_call(run, "unknown", {}, {"error": "tool_failed"}, "failed", "turn", "x")
    sent, result = await evaluate(store, run, grader())
    assert not sent and result["status"] == "unverified"


@pytest.mark.parametrize("mode", ["changed", "revoked", "lease", "budget"])
async def test_recheck_before_sending_any_excerpt(tmp_path, mode):
    store, run = source(tmp_path)

    def change():
        with store.connection(True) as db:
            if mode == "changed":
                db.execute("UPDATE tool_calls SET result='{}'")
            elif mode == "revoked":
                db.execute("UPDATE mcp_tools SET active=0")
            elif mode == "lease":
                db.execute("UPDATE runs SET lease_until=0")
            else:
                db.execute(
                    "INSERT INTO run_events(run,kind,data,created) VALUES(?,?,?,?)",
                    (
                        run["id"],
                        "model_request",
                        json.dumps(
                            {"request_id": "other", "model": "test", "estimated_input": 999999}
                        ),
                        time.time(),
                    ),
                )
        return file_calls(CHECK)

    sent = []

    def respond(req):
        sent.append(json.loads(req.content))
        return change() if len(sent) == 1 else grader()

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await verify(store, run, ChatModel(client), ANSWER, time.time() + 10, 999_999)
    assert len(sent) == 1 and NEW not in str(sent[0])
    results = decisions(store.thread(OWNER, run["thread_id"]))
    if mode == "lease":
        assert not results
    else:
        [result] = results
        assert result["status"] == "unverified" and not result["checked_references"]


async def test_small_model_uses_search_when_inline_sources_exceed_window(tmp_path):
    store, run = source(tmp_path, OLD + "x" * 95_000 + NEW)
    sent, result = await evaluate(store, run | {"context_window": 32_000}, file_calls(CHECK), grader())
    assert len(sent) == 2 and result["status"] == "passed"
    assert NEW not in str(sent[0]) and NEW in str(sent[1])


async def test_native_rubric_can_reject_an_unsupported_second_paragraph(tmp_path):
    store, run = source(tmp_path)
    assertion = "Independent assertion about the quarterly report."
    answer = ANSWER + "\n\n" + assertion
    failure = grader().json()
    action = failure["choices"][0]["message"]["tool_calls"][0]["function"]
    verdict = json.loads(action["arguments"])
    verdict["result"] = "needs_revision"
    verdict["criteria"][1].update(passed=False, gap="Unsupported second paragraph")
    action["arguments"] = json.dumps(verdict)
    sent, result = await evaluate(
        store, run, file_calls(CHECK), httpx.Response(200, json=failure), answer=answer,
    )
    assert len(sent) == 2
    assert "[Answer section 2]\n" + assertion in sent[0]["messages"][-1]["content"]
    assert result["status"] == "unverified" and result["checked_references"] == [1]


async def test_long_draft_with_many_paragraphs_keeps_all_material(tmp_path):
    store, run = source(tmp_path)
    answer = "\n\n".join(f"Section {i}: {ANSWER}" for i in range(35))
    sent, verdict = await evaluate(store, run, file_calls(CHECK), grader(), answer=answer)
    assert len(sent) == 2
    assert "Section 0:" in str(sent[0]) and "Section 34:" in str(sent[0])
    assert verdict["status"] == "passed"


async def test_worker_preserves_json_and_never_repeats_external_lookup(tmp_path, monkeypatch):
    from dataclasses import replace

    from test_answer_verification import execute
    from test_deep_worker import reply
    from test_workspace_delegation_graph import define

    from agentos import mcp_connections
    from agentos.store import Store

    store = setup(tmp_path)
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    agent = define(store, "Reader", tools=[tool])
    store = Store(replace(store.cfg, high_risk_agents=(f"{agent['id']}@1",)))
    th = store.enqueue(OWNER, "Check the rule. Return JSON.", "one", agent=agent["id"])["thread_id"]
    calls = []

    async def invoke(*args):
        calls.append(1)
        return {"document": SOURCE}

    monkeypatch.setattr(mcp_connections, "invoke", invoke)
    answer = '{"mandatory":false}'
    replies = iter(
        [
            reply(instruction(tool, {}, "one")),
            reply({"content": answer}),
            file_calls(CHECK),
            grader(False),
        ]
    )
    await execute(store, lambda request: next(replies))
    detail = store.thread(OWNER, th)
    [check] = decisions(detail)
    assert check["status"] == "contradicted" and check["attempts"] == 2
    assert detail["messages"][-1]["text"] == answer
    assert calls == [1]


@pytest.mark.parametrize("mode", ["partial", "counterexample", "complete", "revoked"])
async def test_shared_window_respects_delivered_scope(tmp_path, monkeypatch, mode):
    from test_shared_evidence import setup as shared_setup
    from test_shared_evidence import source as peer_source
    from test_shared_evidence import split

    from agentos import mcp_connections as mcp

    store, tool = shared_setup(tmp_path, monkeypatch)
    left, right = split(store, store.claim())
    right["verification_trigger"] = "designated"
    body = {"text": OLD + NEW}
    stored = json.dumps(body)
    rid = peer_source(store, left, tool, body)
    store.model_call(right, "reader", right["model"], 10, 2)
    windows = [(0, stored.index(NEW))]
    if mode == "complete":
        windows.append((stored.index(NEW) - 2, len(stored) - stored.index(NEW) + 2))
    for idx, (offset, length) in enumerate(windows):
        assert store.tool_call(
            right,
            "read_shared_evidence",
            {"source_receipt": rid, "offset": offset, "limit": length},
            {},
            "completed",
            "reader",
            str(idx),
            framework=True,
        )
    if mode == "revoked":
        mcp.set_credential(store, "test", "owner", {"access_token": "changed"})
    sent, result = await evaluate(store, right, grader(mode != "counterexample"))
    if mode == "revoked":
        assert sent == [] and result["status"] == "unverified"
    else:
        assert len(sent) == 1 and OLD in str(sent[0]) and result["references"] == [rid]
        assert (NEW in str(sent[0])) == (mode == "complete")
        assert (
            result["status"]
            == {
                "partial": "unverified",
                "counterexample": "contradicted",
                "complete": "passed",
            }[mode]
        )
        assert result["partial_reads"] == ([] if mode == "complete" else [rid])


@pytest.mark.parametrize(
    "sizes, length, paragraphs",
    [
        ([3013, 18375, 25018, 13681, 16916], 8937, 31),
        ([3619, 21084, 3501, 25530, 4166, 22496], 8139, 25),
        ([3619, 21084, 3501, 25530, 4166, 22496], 8139, 16),
        ([25_000] * 6, 8139, 10),
    ],
)
async def test_pack_child_reports_without_clipping(tmp_path, sizes, length, paragraphs):
    store, run = source(tmp_path)
    run["context_window"] = 128_000
    run["delegation_results"] = [
        {
            "status": "completed",
            "assignment": f"Assignment-{n}".ljust(263, "a"),
            "answer": f"Begin-{n}".ljust(size - 268, "z") + f"End-{n}",
        }
        for n, size in enumerate(sizes)
    ]
    paragraph = "Daily check" + "x" * (length // paragraphs - 17)
    answer = "\n\n".join(f"{i:02}. {paragraph}" for i in range(paragraphs)).ljust(length, "y")
    assert len(answer) == length
    sent, verdict = await evaluate(store, run, file_calls(CHECK), grader(), answer=answer)
    if sum(sizes) > 120_000:
        assert not sent and verdict["status"] == "unverified"
        return
    assert len(sent) == 2 and verdict["status"] == "passed"
    transcript = sent[0]["messages"][-1]["content"]
    assert "...(truncated)" not in transcript
    assert transcript.count("z") >= sum(
        child["answer"].count("z") for child in run["delegation_results"]
    )
    for i in range(len(sizes)):
        assert all(f"{tag}-{i}" in transcript for tag in ("Assignment", "Begin", "End"))
    assert transcript.count("Daily check") == paragraphs
    if paragraphs == 16:
        assert transcript.count("[Answer section ") == 16
    assert NEW in str(sent[1])


@pytest.mark.parametrize("kind", ["duplicate", "mixed", "unknown"])
async def test_refuse_conflicting_grader_actions_without_executing_search(tmp_path, kind):
    store, run = source(tmp_path)
    data = file_calls(CHECK).json()
    calls = data["choices"][0]["message"]["tool_calls"]
    if kind == "duplicate":
        calls.append(instruction("ls", {"path": "/evidence"}, "q")["tool_calls"][0])
    elif kind == "mixed":
        calls.append(grader().json()["choices"][0]["message"]["tool_calls"][0])
    else:
        calls.append(instruction("write_file", {"file_path": "/x", "content": "x"}, "bad")["tool_calls"][0])
    sent, result = await evaluate(store, run, httpx.Response(200, json=data))
    assert result["status"] == "unverified" and not result["checked_references"]
    assert len(sent) == result["attempts"] == 1
    assert "Daily check" not in json.dumps(result)
