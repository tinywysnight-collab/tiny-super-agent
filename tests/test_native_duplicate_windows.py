"""NT-03. Inspect native model history while keeping the replay transcript intact."""

import httpx
import pytest
import test_model_connections
from deepagents.backends import StateBackend
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_native_history import make_model, setup_run

from agentos.deep_model import reserved_summary
from agentos.model_history import read_transcript
from agentos.native_history import history_middleware

workspace = test_model_connections.workspace

PATH = "/large_tool_results/catalog"
OTHER = "/large_tool_results/appendix"
NOTES = "/working_notes.md"
BODY = "lines 1-20 of 100\n" + "".join(f"item {i}: {'a' * 90}\n" for i in range(20))
FILES = {path: {"content": BODY.splitlines()} for path in (PATH, OTHER, NOTES)}


def batch(turn, path=PATH, *, body=BODY, offset=0, limit=20, status="success"):
    args = {"file_path": path, "offset": offset, "limit": limit}
    return [
        AIMessage(
            content="",
            id=turn,
            tool_calls=[{"name": "read_file", "id": turn + "-read", "args": args}],
            additional_kwargs={"reasoning_content": "private " + turn},
        ),
        ToolMessage(name="read_file", content=body, tool_call_id=turn + "-read", status=status),
    ]


def separated(first, last):
    return [
        HumanMessage("Compare catalogs."),
        *first,
        *batch("middle", NOTES, body="notes"),
        *batch("before", OTHER),
        *last,
    ]


@pytest.fixture
async def project(workspace):
    store, _, run = setup_run(workspace)
    async with httpx.AsyncClient() as client:
        model = make_model(client, store, run, 128_000)
        middleware = history_middleware(model, StateBackend())

        async def capture(messages, files=FILES, **state):
            request = ModelRequest(
                model=model,
                messages=messages,
                state={"messages": messages, "files": files, **state},
            )
            view = []

            async def handle(outbound):
                view.extend(outbound.messages)
                return ModelResponse(result=[])

            await middleware.awrap_model_call(request, handle)
            return view

        yield capture


async def test_exact_window_clears_only_older_body_and_preserves_replay(project):
    first = batch("first")
    sibling = batch("sibling", OTHER, body="sibling " * 120)
    first[0].tool_calls.extend(sibling[0].tool_calls)
    first.insert(1, sibling[1])  # Parallel results can arrive in a different order.
    messages = separated(first, batch("again"))
    original = [message.model_dump() for message in messages]
    view = await project(messages)
    assert len(view) == len(messages)
    assert "/run_history/first" in view[3].text and PATH in view[3].text
    assert len(view[3].text) < len(BODY)
    assert [msg.tool_call_id for msg in view if isinstance(msg, ToolMessage)] == [
        msg.tool_call_id for msg in messages if isinstance(msg, ToolMessage)
    ]
    assert all(
        seen == msg if isinstance(msg, AIMessage) else seen.text == msg.text
        for i, (seen, msg) in enumerate(zip(view, messages, strict=True))
        if i != 3
    )
    assert [message.model_dump() for message in messages] == original
    recovered = read_transcript(messages, "first", 0, 120)
    assert BODY.strip() in recovered and "private first" not in recovered
    assert (await project(messages + batch("other", NOTES)))[: len(view)] == view
    with reserved_summary():
        assert (await project(messages))[3].text == BODY


async def test_native_summary_still_starts_at_original_batch_boundary(project):
    messages = separated(batch("first"), batch("again"))
    summary = HumanMessage("Prior context", additional_kwargs={"lc_source": "summarization"})
    event = {"cutoff_index": 3, "summary_message": summary}
    view = await project(messages, _summarization_event=event)
    assert [m.text for m in view] == [
        messages[0].text,
        summary.text,
        *(m.text for m in messages[3:]),
    ]
    assert view[2] == messages[3]


async def test_pressure_still_clears_other_saved_results(project):
    messages = separated(batch("first"), batch("last"))
    messages[3:5] = batch("large", OTHER, body="catalog row\n" * 19_000)
    view = await project(messages)
    assert "/run_history/first" in view[2].text
    assert "/run_history/large" in view[4].text
    assert [m.text for m in view[-4:]] == [m.text for m in messages[-4:]]
    assert [m for m in view if isinstance(m, AIMessage)] == messages[1::2]


async def test_different_or_untrusted_windows_are_preserved(project):
    for change in (
        {"offset": 10},
        {"limit": 50},
        {"path": OTHER},
        {"body": BODY + "changed"},
        {"status": "error"},
    ):
        messages = separated(batch("one"), batch("two", **change))
        assert (await project(messages))[2].text == BODY
    for change in (
        {"path": NOTES},
        {"body": "short text"},
        {"offset": True},
        {"limit": -1},
    ):
        messages = separated(batch("one", **change), batch("two", **change))
        assert (await project(messages))[2].text == messages[2].text
    messages = separated(batch("one"), batch("two"))
    assert (await project(messages, files={OTHER: FILES[OTHER]}))[2].text == BODY
    messages[2].status = "error"
    assert (await project(messages))[2].text == BODY
    messages[2].status = "success"
    messages[1].id = None
    assert (await project(messages))[2].text == BODY
    messages[1].id = "one"
    messages[1].tool_calls += [messages[1].tool_calls[0].copy()]
    assert (await project(messages))[2].text == BODY


async def test_only_real_successful_reads_can_trigger_clearing(project):
    messages = separated(batch("one"), batch("two"))
    messages[-1].additional_kwargs["source_result_digest"] = "suppressed"
    assert (await project(messages))[2].text == BODY
    messages[-1].additional_kwargs.clear()
    assert (await project(messages, files={PATH: None}))[2].text == BODY
    messages[-1].name = "lookup"
    assert (await project(messages))[2].text == BODY


async def test_recent_duplicate_waits_for_another_matching_read(project):
    messages = batch("first") + batch("second") + batch("third")
    view = await project(messages)
    assert all(view[i].text == BODY for i in (1, 3, 5))
    unrelated = batch("notes", NOTES) + batch("appendix", OTHER)
    assert (await project(messages + unrelated))[: len(view)] == view
    repeated = await project(messages + batch("fourth"))
    assert "/run_history/first" in repeated[1].text
    assert all(repeated[i].text == BODY for i in (3, 5, 7))
