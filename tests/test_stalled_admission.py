"""ST-03. A stalled stream grants no new budget, authorization or attempts."""

import httpx
import pytest
import test_model_connections
from langchain_core.messages import HumanMessage
from test_harness_model_policy import reply
from test_harness_review_followups import tools_for
from test_native_history import make_model, setup_run
from test_stalled_collection import stall
from test_streaming_verification import events

from agentos import batch_budget, model_recovery
from agentos.deep_model import BusinessToolError

pytestmark = pytest.mark.raw_requests
workspace = test_model_connections.workspace
USAGE = {"prompt_tokens": 123, "completion_tokens": 7}


@pytest.mark.parametrize("case", [
    "input", "estimate", "shared", "turn", "deadline", "cooldown", "lease", "access", "fallback",
])
async def test_stalled_attempt_cannot_bypass_admission(workspace, monkeypatch, case):
    store, _, run = setup_run(workspace)
    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: 0)
    question = HumanMessage("Check the policy." + ("x" * 6_000 if case == "estimate" else ""))
    # In the fallback case three reported inputs fit, but a fourth estimate cannot.
    limits = {"input": 200, "estimate": 3_000, "fallback": 400}
    if case in limits:
        run["harness_limits"] = {"input_limit": limits[case]}
    elif case == "shared":
        run.update(budget_batch=run["id"], budget_child=False, budget_limit=240)
    elif case == "turn":
        run["harness_limits"] = {"turn_limit": 1}
    elif case == "access":
        tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
        assert store.tool_call(run, tool, {}, {"text": "East total 6."}, "completed", "step", "a")
    calls = []

    def respond(request):
        calls.append(request.url.host)
        if case == "deadline":
            model.collection_deadline = 0
        elif case == "cooldown":
            scope = model_recovery.binding_scope(run, model.base_url, None)
            exc = httpx.HTTPStatusError("quota", request=request, response=httpx.Response(402))
            model_recovery.open_cooldown(store, scope, exc)
        elif case in ("lease", "access"):
            with store.connection(True) as db:
                if case == "lease":
                    db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
                else:
                    db.execute("UPDATE mcp_tools SET active=0")
        return stall({"content": "unfinished"}, None if case == "estimate" else USAGE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 128_000)
        with pytest.raises(BusinessToolError):
            await model.ainvoke([question])
    attempts = 3 if case == "fallback" else 1
    assert calls == ["primary.test"] * attempts
    requests = events(store, run, "model_request")
    assert len(requests) == attempts
    with store.connection() as db:
        expected = requests[0]["estimated_input"] if case == "estimate" else attempts * 123
        assert batch_budget.used_for_run(db, run) == expected


@pytest.mark.parametrize("recover,limit", [(True, 3), (False, 3), (False, 1)])
async def test_stalled_attempts_obey_each_connection_limit(workspace, monkeypatch, recover, limit):
    store, _, run = setup_run(workspace)
    delay = 0 if limit == 3 else model_recovery.RETRY_SECONDS + 1
    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: delay)
    calls = []

    def respond(request):
        calls.append(request.url.host)
        if recover and request.url.host == "secondary.test":
            return reply({"content": "East total 6."}, 40, 3)
        return stall({"content": "unfinished"}, USAGE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 128_000)
        if recover:
            assert (await model.ainvoke([HumanMessage("Check the policy.")])).text == "East total 6."
        else:
            with pytest.raises(BusinessToolError, match="model_stream_stalled"):
                await model.ainvoke([HumanMessage("Check the policy.")])
    assert calls == ["primary.test"] * limit + ["secondary.test"] * (1 if recover else limit)
    requests = events(store, run, "model_request")
    attempts = list(range(1, limit + 1))
    assert [r["attempt"] for r in requests] == (attempts * 2)[:len(calls)]
    assert len(events(store, run, "model_fallback")) == 1
    receipts = events(store, run, "model_response")
    assert [r["request_id"] for r in requests] == [r["call_id"] for r in receipts]
    assert [r["connection_id"] for r in requests] == [r["connection_id"] for r in receipts]
    assert [(r["input"], r["output"]) for r in receipts] == (
        [(123, 7)] * limit + [(40, 3)] if recover else [(123, 7)] * (2 * limit)
    )
