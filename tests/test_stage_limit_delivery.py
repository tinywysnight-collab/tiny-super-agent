"""SB-07. Keep safe public work and the terminal error on native limit failures."""

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from test_answer_verification import execute, setup
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_native_history import make_model
from test_native_revision import scripted
from test_workspace_delegation_graph import OWNER

from agentos import mcp_connections as mcp
from agentos import synthesis_retry
from agentos.deep_model import BusinessToolError
from agentos.store import Problem, Settings, Store
from agentos.tool_batch import ToolBatch

pytestmark = pytest.mark.raw_requests


def truncated():
    return httpx.Response(200, json={
        "choices": [{"finish_reason": "length", "message": {
            "content": "Public fragment", "reasoning_content": "PRIVATE thought",
            **instruction("ls", {"path": "PRIVATE argument"}, "cut"),
        }}],
        "usage": {"prompt_tokens": 901, "completion_tokens": 32},
    })


def failure(store, thread, code):
    detail = store.thread(OWNER, thread)
    log = detail["execution_log"][-1]
    assert detail["status"] == log["state"] == "failed"
    event = log["events"][-1]
    assert event["kind"] == "failed"
    messages = [m["text"] for m in detail["messages"] if m["role"] == "assistant"]
    assert messages.pop() == log["error"] == event["data"]["error"] == code
    assert "PRIVATE" not in str(messages) + str(event)
    return messages, event["data"]["limit_detail"]


@pytest.mark.parametrize("case", ["summary", "interrupted", "truncated", "revoked"])
async def test_partial_delivery_rechecks_access_and_keeps_only_safe_receipts(tmp_path, monkeypatch, case):
    store = setup(tmp_path, designated=False)
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    agent = store.save_agent(OWNER, {
        "name": "Report", "tools": [tool], "model": "", "instructions": "",
        "harness_limits": {"turn_limit": 2},
    })
    thread = store.enqueue(OWNER, "Inspect records", "one", agent=agent["id"])["thread_id"]

    async def lookup(*args):
        return {"result": "PRIVATE raw payload"}

    monkeypatch.setattr(mcp, "invoke", lookup)
    if case == "interrupted":
        run = store.claim()
        store.tool_call(run, tool, {}, {"data": "PRIVATE raw payload"}, "completed", "step", "read")
        store.trace(run, "review_synthesis", {
            "reason": "run_turn_limit", "model_turns": 2, "turn_limit": 2,
        })
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0")
        model, calls = scripted()
        await execute(store, model)
        assert not calls
        code = "review_summary_interrupted"
    else:
        steps = [reply(instruction(tool, {}, "read"))]
        if case == "summary":
            steps += [reply(instruction("ls", {}, "more")), httpx.Response(400, text="PRIVATE error")]
            code = "model_http_400"
        else:
            steps.append(truncated())
            code = "model_output_truncated"
        model, calls = scripted(*steps)

        def respond(request):
            if case == "revoked" and calls:
                with store.connection(True) as db:
                    db.execute("UPDATE mcp_tools SET active=0")
            return model(request)

        await execute(store, respond)
        assert len(calls) == len(steps)
    messages, info = failure(store, thread, code)
    if case in ("summary", "interrupted"):
        assert info == {"stage": "summary", "kind": "turns", "trigger": "run_turn_limit",
                        "used": 2, "limit": 2}
    else:
        assert info["stage"] == "collection" and info["kind"] == "output" and info["used"] == 32
    if case == "revoked":
        assert not messages
    else:
        assert "Tool receipts #" in str(messages)
        assert ("Public fragment" in str(messages)) == (case == "truncated")
    with pytest.raises(Problem):
        store.thread({"id": "outsider", "ws": OWNER["ws"]}, thread)


async def test_budget_summary_failure_without_receipts_keeps_terminal_reason(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = store.enqueue(OWNER, "Inspect records", "one", agent="general")["thread_id"]
    model, calls = scripted(httpx.Response(200, json={
        "choices": [{"message": instruction("ls", {}, "unused")}],
        "usage": {"prompt_tokens": 1_500_000, "completion_tokens": 1},
    }), httpx.Response(400, text="PRIVATE provider error"))
    await execute(store, model)
    assert len(calls) == 2 and not calls[-1].get("tools")
    messages, info = failure(store, thread, "model_http_400")
    assert not messages
    assert info == {"stage": "summary", "kind": "input", "trigger": "review_input_budget",
                    "used": 1_500_000, "limit": 1_500_000}


@pytest.mark.parametrize("reason,kind", [("review_input_budget", "input"), ("batch_input_budget", "shared_input")])
def test_input_denial_keeps_child_summary_and_projects_only_safe_fields(tmp_path, reason, kind):
    store = setup(tmp_path, designated=False)
    thread = store.enqueue(OWNER, "Compare", "one", agent="general")["thread_id"]
    run = store.claim()
    run["delegation_results"] = [{"name": "Child", "status": "completed", "answer": "Blue",
                                  "evidence": [{"data": "PRIVATE raw tool result"}]}]
    store.trace(run, reason, {"input_tokens": 420, "input_limit": 500, "estimated_input": 100,
                              "stage": "agent", "extra": "PRIVATE diagnostic"})
    store.finish(run, "failed", reason)
    messages, info = failure(store, thread, reason)
    assert "Child" in str(messages) and "Blue" in str(messages)
    assert info["stage"] == "collection" and info["kind"] == kind
    assert (info["used"], info["limit"], info["estimated_input"]) == (420, 500, 100)


@pytest.mark.parametrize("mode", ["json", "prompt_json", "subagent"])
async def test_truncated_internal_messages_are_not_public_answers(tmp_path, mode):
    store = setup(tmp_path, designated=False)
    store.enqueue(OWNER, "Compare", "one", agent="general")
    run = store.claim()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: truncated())) as http:
        model = make_model(http, store, run, 32_000)
        messages = [HumanMessage("Read the document")]
        with pytest.raises(BusinessToolError, match="model_output_truncated") as error:
            if mode == "subagent":
                task = AIMessage("", id="turn", tool_calls=[{"id": "a", "name": "task", "args": {}}])
                async with ToolBatch(set(), True).slot(task, "a", 0):
                    await model.ainvoke(messages)
            else:
                model._plain_json = mode == "prompt_json"
                await model.json_reply(messages)
        assert error.value.partial_text is None


async def test_synthesis_retry_retains_an_authorized_truncated_answer(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = store.enqueue(OWNER, "Compare", "one", agent="general")["thread_id"]
    run = store.claim()
    store.tool_call(run, "lookup", {}, {"data": "PRIVATE"}, "completed")
    store.trace(run, "review_synthesis", {"reason": "run_turn_limit", "model_turns": 2, "turn_limit": 2})
    store.finish(run, "failed", "model_http_400")
    synthesis_retry.enqueue(store, OWNER, run["task"], run["id"])
    model, calls = scripted(truncated())
    await execute(store, model)
    assert len(calls) == 1
    messages, info = failure(store, thread, "model_output_truncated")
    assert info["kind"] == "output" and info["stage"] == "summary"
    assert "Public fragment" in messages[-1] and "Tool receipts #" in messages[-1]


@pytest.mark.parametrize("access", ["revoked", "membership", "reader", "revision", "downgraded", "retained", "legacy"])
async def test_native_completion_rechecks_access_inside_checkpoint_commit(tmp_path, monkeypatch, access):
    store = Store(Settings(tmp_path / "workspace.sqlite", password="test", native_harness=access != "legacy"))
    store.initialize()
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    agent = store.save_agent(OWNER, {"name": "Helper", "tools": [tool], "model": "", "instructions": ""})
    thread = store.enqueue(OWNER, "Start", "first", agent=agent["id"])["thread_id"]
    await execute(store, scripted("Existing answer")[0])
    with store.connection() as db:
        prior = db.execute("SELECT checkpoint_ref FROM thread_checkpoints").fetchone()[0]
    store.enqueue(OWNER, "Inspect records", "next", thread=thread)

    if access == "reader":
        store.add_member("outsider", "test")

    async def lookup(store, run, entry, args):
        run["read_grant_revision"] = "anonymous"
        return {"result": "PRIVATE raw payload"}

    finish = store.finish

    def revoke_before_commit(run, *args, **kwargs):
        with store.connection(True) as db:
            if access == "membership":
                db.execute("DELETE FROM task_members")
            elif access == "reader":
                db.execute("UPDATE mcp_read_scopes SET member=(SELECT id FROM users WHERE username='outsider')")
            elif access == "revision":
                db.execute("UPDATE mcp_read_scopes SET revision='other'")
            elif access == "downgraded":
                db.execute("DELETE FROM mcp_readonly_tools")
            elif access != "retained":
                db.execute("UPDATE mcp_tools SET active=0")
        finish(run, *args, **kwargs)

    monkeypatch.setattr(mcp, "invoke", lookup)
    monkeypatch.setattr(store, "finish", revoke_before_commit)
    model, calls = scripted(reply(instruction(tool, {}, "read")), "Sensitive answer")
    await execute(store, model)
    assert len(calls) == 2
    with store.connection() as db:
        ref = db.execute("SELECT checkpoint_ref FROM thread_checkpoints").fetchone()[0]
        messages = [m[0] for m in db.execute("SELECT text FROM messages WHERE role='assistant' ORDER BY seq")]
        status = db.execute("SELECT status FROM tasks").fetchone()[0]
        assert not db.execute("SELECT candidate FROM run_harness_policy WHERE candidate IS NOT NULL").fetchone()
    if access not in ("retained", "legacy"):
        assert status == "failed" and ref == prior
        assert messages == ["Existing answer", "source_unavailable"]
    else:
        assert status == "completed" and ref != prior
        assert messages == ["Existing answer", "Sensitive answer"]
