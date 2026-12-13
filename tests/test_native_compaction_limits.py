"""Provider budgets and bounded retrieval after native history reduction."""

import json

import httpx
import pytest
import test_model_connections
from deepagents.backends.utils import create_file_data
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_graph import config, ignore_framework_receipt
from test_deep_worker import instruction, reply
from test_native_history import OWNER, exchanges, graph_turn, make_model, setup_run

from agentos.deep_graph import build_graph
from agentos.deep_model import BusinessToolError, reserved_summary
from agentos.model_history import read_transcript

workspace = test_model_connections.workspace


async def test_compaction_capacity_tracks_effective_window_and_input(workspace):
    store, thread, run = setup_run(workspace)
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return reply({"content": "Condensed."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        for window, size in [(32_000, 500), (128_000, 500), (128_000, 200_000)]:
            model = make_model(http, store, run, window)
            source = ToolMessage(content="restricted " + "z" * size, tool_call_id="one")
            assert await model.summarize([source]) == "Condensed."
    small, large, long = requests
    assert small["max_tokens"] == 1536 < large["max_tokens"] <= 6144
    assert long["max_tokens"] <= 6144
    assert all(p["model"] == "primary" and not p.get("tools") for p in requests)
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    assert "restricted" not in str(events)
    attempts = [e["data"] for e in events if e["kind"] == "model_request"]
    assert [e["max_tokens"] for e in attempts] == [p["max_tokens"] for p in requests]
    assert all(e["timeout_seconds"] == 120 for e in attempts)
    assert all(e["first_output_seconds"] == e["stall_seconds"] == 30 for e in attempts)
    assert all(p["stream"] for p in requests)


async def test_truncated_summary_reduces_only_the_saved_body_and_keeps_the_source(workspace):
    store, thread, run = setup_run(workspace)
    history = exchanges()
    for i, item in enumerate(history):
        if isinstance(item, ToolMessage):
            item.content = "x" * (10_000 if i < 7 else 21_000)
    path = "/large_tool_results/known"
    history[8].additional_kwargs["evidence_path"] = path
    history[8].content = "x" * 10_000 + "\nCorrected limit: seven days.\n" + "x" * 11_000
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if "max_tokens" in body:
            partial = {"message": {"content": "Wrong limit"}, "finish_reason": "length"}
            return httpx.Response(200, json={"choices": [partial]})
        return reply({"content": "Need the original."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        state = await graph_turn(make_model(http, store, run, 32_000), history)
    summary, sent = requests
    assert "max_tokens" in summary and "Wrong limit" not in str(sent)
    assert len(json.dumps(sent).encode()) < 32_000 * 0.85 * 3
    tools = [m for m in sent["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tools] == ["2-0", "2-1", "3-0", "3-1"]
    notice = json.loads(tools[0]["content"])["data"]
    assert "Unverified" in notice and path in notice and "/run_history/turn2" in notice
    assert all("x" * 21_000 in m["content"] for m in tools[1:])
    assert "Corrected limit" in read_transcript(state["messages"], "turn2", 19, 8)
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    [failure] = [e for e in events if e["kind"] == "compaction_degraded"]
    assert failure["data"]["error"] == "model_output_truncated"


@pytest.mark.parametrize("registered", [True, False])
async def test_saved_window_requires_a_real_file_and_can_be_read_again(workspace, registered):
    store, _, run = setup_run(workspace)
    path = "/large_tool_results/section"
    source = "\n".join(f"Line {i} " + "x" * 160 for i in range(400))
    args = {"file_path": path, "offset": 0, "limit": 400}
    call = {"name": "read_file", "args": args, "id": "initial"}
    history = [
        HumanMessage("Find the exception."),
        AIMessage(content="", id="batch", tool_calls=[call]),
        ToolMessage(content=source, tool_call_id="initial", name="read_file"),
    ]
    requests = []

    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        if len(requests) == 1:
            return reply(instruction("read_file", args | {"offset": 209, "limit": 2}, "again"))
        return reply({"content": "Done."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        graph = build_graph(
            make_model(http, store, run, 32_000),
            "",
            [],
            {},
            ignore_framework_receipt,
            InMemorySaver(),
            ignore_framework_receipt,
            native_harness=True,
        )
        state = {
            "messages": history,
            "files": {path: create_file_data(source)} if registered else {},
        }
        if not registered:
            with pytest.raises(BusinessToolError, match="model_context_exhausted"):
                await graph.ainvoke(state, config("absent"))
            assert not requests
            return
        result = await graph.ainvoke(state, config("saved"))
    # The protected tail leaves just the user request to summarize. There
    # are no observations worth sending to an empty compaction request.
    first, again = requests
    assert "Unverified" in first["messages"][-1]["content"]
    assert path in first["messages"][-1]["content"]
    assert "Line 209" in again["messages"][-1]["content"]
    assert result["files"][path]["content"] == source
    assert result["messages"][2].text == source


async def test_final_answer_never_treats_a_handle_as_verified_evidence(workspace):
    store, _, run = setup_run(workspace)
    messages = exchanges()[:4]
    messages[2].content = "z" * 80_000
    messages[2].additional_kwargs["evidence_path"] = "/large_tool_results/source"
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return reply({"content": "Unverified."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        with reserved_summary():
            await make_model(http, store, run, 32_000).ainvoke(messages)
    [payload] = sent
    assert not payload.get("tools") and "max_tokens" not in payload
    assert "Unverified" in str(payload) and "tools closed" in str(payload)
    assert "z" * 80_000 not in str(payload)


async def test_oversized_user_input_is_never_omitted_or_sent(workspace):
    store, _, run = setup_run(workspace)

    def unexpected(request):
        pytest.fail("irreducible input must not be sent")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as http:
        model = make_model(http, store, run, 32_000)
        with pytest.raises(BusinessToolError, match="model_context_exhausted"):
            await model.ainvoke([HumanMessage("Input " * 20_000)])
