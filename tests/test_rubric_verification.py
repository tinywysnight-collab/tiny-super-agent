"""Stock RubricMiddleware verification, full /tool_receipts/ + /final_answer.md access, and exception priority tests."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def _grader_verdict(result: str, explanation: str, criteria: list[dict], call_id: str = "gv-1"):
    return instruction(
        "GraderResponse",
        {"result": result, "explanation": explanation, "criteria": criteria},
        call_id,
    )


async def test_no_verify_directive_invokes_zero_grader_calls(tmp_path):
    store = Store(Settings(tmp_path / "no_rubric.sqlite", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "Summarize Shanghai weather", "nr-1", agent="general")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply({"content": "Clear skies."}))
    ) as http:
        assert await Worker(store, ChatModel(http), lambda *a: {}).once()

    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "completed"
    assert detail["usage"]["model_calls"] == 1
    events = detail["execution_log"][0]["events"]
    assert not any(e["kind"] == "rubric_evaluation" for e in events)
    assert not any(e.get("data", {}).get("stage") == "grader" for e in events)


async def test_rubric_needs_revision_allows_real_tool_fetch_then_satisfies(tmp_path):
    store = Store(Settings(tmp_path / "revise.sqlite", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        dispatched = (
            api.post(
                "/api/tasks",
                json={
                    "agent_id": "general",
                    "request_id": "v-1",
                    "text": "Check Shanghai weather.\n/verify Must include observed humidity from the weather tool.",
                },
            )
            .raise_for_status()
            .json()
        )

    tool_calls = []

    async def weather_tool(name, args):
        tool_calls.append((name, args))
        return {"city": args["city"], "temp_c": 22, "humidity_pct": 68}

    agent_turns = iter(
        [
            {"content": "Shanghai is warm today."},
            instruction("weather", {"city": "Shanghai"}, "wx-rev"),
            {"content": "Shanghai is 22C with 68% observed humidity."},
        ]
    )
    grader_turns = iter(
        [
            _grader_verdict(
                "needs_revision",
                "Call the weather tool and report observed humidity.",
                [
                    {
                        "name": "Includes observed humidity from weather tool",
                        "passed": False,
                        "gap": "No weather tool call or humidity percentage present.",
                    }
                ],
                "g-1",
            ),
            _grader_verdict(
                "satisfied",
                "Observed 68% humidity verified.",
                [{"name": "Includes observed humidity from weather tool", "passed": True}],
                "g-2",
            ),
        ]
    )

    def transport(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        sys_text = payload["messages"][0]["content"]
        if sys_text.startswith("You are a grader."):
            return reply(next(grader_turns))
        return reply(next(agent_turns))

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), weather_tool).once()

    detail = store.thread(owner, dispatched["thread_id"])
    assert detail["status"] == "completed"
    # Inline /verify line was stripped from user-visible message text.
    assert "/verify" not in detail["messages"][0]["text"]
    assert "68% observed humidity" in detail["messages"][-1]["text"]
    assert not detail["messages"][-1].get("unverified")
    assert tool_calls == [("weather", {"city": "Shanghai"})]
    evals = [
        e["data"]
        for e in detail["execution_log"][0]["events"]
        if e["kind"] == "rubric_evaluation"
    ]
    assert [e["result"] for e in evals] == ["needs_revision", "satisfied"]


async def test_grader_reads_early_small_receipt_past_30_messages_and_untruncated_final_answer(
    tmp_path,
):
    store = Store(Settings(tmp_path / "long_rubric.sqlite", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    early_proof = "EARLY_SMALL_RECEIPT_PROOF_7741"
    tail_proof = "FINAL_CONCLUSION_BEYOND_4000_CHARS_8812"
    long_report = ("# Detailed Audit\n\n" + ("Section filler paragraph. " * 180)) + "\n" + tail_proof
    assert len(long_report) > 4500

    task = store.enqueue(
        owner,
        "Audit 18 checkpoints.\n/verify Confirm early proof and final conclusion.",
        "long-v1",
        agent="general",
    )

    async def tool_fn(name, args):
        city = args["city"]
        if city == "step-0":
            return {"step": 0, "proof": early_proof}
        return {"step": city, "status": "ok"}

    agent_seq = [
        *(instruction("weather", {"city": f"step-{i}"}, f"c-{i}") for i in range(18)),
        {"content": long_report},
    ]
    agent_iter = iter(agent_seq)
    grader_seen_tail_notices: list[str] = []
    grader_step = 0

    def transport(req: httpx.Request) -> httpx.Response:
        nonlocal grader_step
        payload = json.loads(req.content)
        sys_text = payload["messages"][0]["content"]
        if not sys_text.startswith("You are a grader."):
            return reply(next(agent_iter))

        grader_seen_tail_notices.append(str(payload["messages"][-1]["content"]))
        grader_step += 1
        if grader_step == 1:
            # Verify raw inline <transcript> actually truncated BOTH early step-0 AND >4000-char tail!
            inline_prompt = str(payload["messages"][1]["content"])
            assert early_proof not in inline_prompt
            assert tail_proof not in inline_prompt
            return reply(
                {
                    "tool_calls": [
                        *instruction(
                            "read_file",
                            {"file_path": "/tool_receipts/0001_weather.json"},
                            "gr-rec",
                        )["tool_calls"],
                        *instruction(
                            "read_file",
                            {"file_path": "/final_answer.md", "offset": 0, "limit": 500},
                            "gr-ans",
                        )["tool_calls"],
                    ]
                }
            )
        tool_Contents = "\n".join(
            str(m["content"]) for m in payload["messages"] if m["role"] == "tool"
        )
        assert early_proof in tool_Contents
        assert tail_proof in tool_Contents
        return reply(
            _grader_verdict(
                "satisfied",
                "Verified early receipt and tail conclusion via virtual filesystem.",
                [{"name": "Early proof and tail conclusion match", "passed": True}],
                "gv-long",
            )
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), tool_fn).once()

    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "completed"
    assert tail_proof in detail["messages"][-1]["text"]
    # Grader received BudgetNoticeMiddleware remaining budget + context window reminder!
    assert all("[Remaining budget:" in text and "context window" in text for text in grader_seen_tail_notices)


async def test_ordinary_grader_error_completes_unverified_while_budget_error_fails_with_preserved_draft(
    tmp_path,
):
    store = Store(Settings(tmp_path / "priority.sqlite", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    # 1) Ordinary grader HTTP 500 -> grader_error -> completes with latest answer marked unverified!
    t_err = store.enqueue(
        owner,
        "Draft summary.\n/verify Check summary.",
        "g-err",
        agent="general",
    )

    def grader_500(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content)
        if payload["messages"][0]["content"].startswith("You are a grader."):
            return httpx.Response(500, headers={"Retry-After": "0"})
        return reply({"content": "Candidate summary preserved on grader outage."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(grader_500)) as http:
        assert await Worker(store, ChatModel(http), lambda *a: {}).once()

    d_err = store.thread(owner, t_err["thread_id"])
    assert d_err["status"] == "completed"
    assert d_err["messages"][-1]["text"] == "Candidate summary preserved on grader outage."
    assert d_err["messages"][-1]["unverified"] is True
    assert d_err["messages"][-1]["rubric_result"] == "grader_error"

    # 2) Budget exhaustion inside RubricMiddleware -> FatalRunError(GraphBubbleUp) -> task FAILS with draft preserved!
    tight_agent = store.save_agent(
        owner,
        {
            "name": "Tight Budget Reviewer",
            "instructions": "Review PR.",
            "model": "",
            "tools": [],
            "harness_limits": {"max_model_calls": 1},
        },
    )
    t_budget = store.enqueue(
        owner,
        "Review PR 42.\n/verify Verify every finding.",
        "g-budget",
        agent=tight_agent["id"],
    )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: reply({"content": "# Full PR 42 Review\n\n- Finding 1: Null check missing."})
        )
    ) as http:
        assert await Worker(store, ChatModel(http), lambda *a: {}).once()

    d_budget = store.thread(owner, t_budget["thread_id"])
    assert d_budget["status"] == "failed"
    assert d_budget["can_rerun"] is True
    assert d_budget["messages"][-1]["text"] == "run_turn_limit"
    draft_msg = d_budget["messages"][-2]
    assert "# Full PR 42 Review" in draft_msg["text"]
    assert draft_msg["unverified"] is True
    assert draft_msg["failure_error"] == "run_turn_limit"
