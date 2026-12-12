import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_graph import ScriptModel, config, ignore_framework_receipt, invoke_tool

from agentos.deep_graph import build_graph

SCHEMA = {"description": "Read a change", "parameters": {"type": "object", "properties": {}}}


async def present(value, definition, saved_result=None):
    async def execute(*args):
        return value

    model = ScriptModel(responses=[invoke_tool("lookup", {}, "source"), AIMessage(content="Done")])
    graph = build_graph(model, "", ["lookup"], {"lookup": definition}, execute,
                        InMemorySaver(), ignore_framework_receipt, saved_result=saved_result)
    state = await graph.ainvoke({"messages": [("user", "Review this change")]}, config("review"))
    return next(m.content for m in state["messages"] if isinstance(m, ToolMessage))


@pytest.mark.parametrize(("value", "definition", "expected"), [
    ("one\ntwo", SCHEMA, "one\ntwo"),
    ([{"type": "text", "text": "one\ntwo"}, {"type": "text", "text": "three"}],
     SCHEMA | {"server": "fixture"}, "one\ntwo\nthree"),
])
async def test_text_preserves_physical_lines(value, definition, expected):
    assert await present(value, definition) == expected


@pytest.mark.parametrize(("value", "definition"), [
    ([{"type": "text", "text": "one\ntwo"}], SCHEMA),
    ({"summary": ["one", "two"]}, SCHEMA | {"server": "fixture"}),
    ([{"type": "text", "text": "line", "annotations": {"priority": 1}},
      {"type": "image", "data": "AA==", "mimeType": "image/png"}], SCHEMA | {"server": "fixture"}),
])
async def test_structured_content_round_trips(value, definition):
    assert json.loads(await present(value, definition)) == value


async def test_github_resource_blocks_preserve_structure():
    blocks = [
        {"type": "text", "text": "Review note", "annotations": {"priority": 0.8}},
        {"type": "resource", "resource": {
            "uri": "file:///demo/a.py", "mimeType": "text/x-python", "text": "print(1)"}},
    ]
    definition = SCHEMA | {"server": "fixture", "github": True, "name": "get_file_contents"}
    saved = []

    async def on_saved(*event):
        saved.append(event)

    assert json.loads(await present(blocks, definition, on_saved)) == blocks
    assert not saved


async def test_worker_pages_saved_diff_and_exposes_only_evidence_metadata(tmp_path, monkeypatch):
    import httpx
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker
    from agentos.store import Settings, Store

    store = Store(Settings(tmp_path / "review.db", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    with store.connection(True) as db:
        db.execute("""INSERT INTO mcp_servers(id,ws,name,url,auth,github)
                      VALUES('fixture','workspace','Fixture','http://localhost/mcp','anonymous',0)""")
    mcp.replace_catalog(store, "fixture", [{"name": "read_diff", "inputSchema": SCHEMA["parameters"]}])
    tool = mcp.catalog(store, "workspace")[0]["id"]
    agent = store.save_agent(owner, {"name": "Reviewer", "model": "", "instructions": "", "tools": [tool]})
    thread = store.enqueue(owner, "Review this PR", "review", agent=agent["id"])["thread_id"]
    lines = [f"+ record {i:04}: retained for review" for i in range(4823)]
    lines[3300] = "+ changed_value = 75319"
    raw = [{"type": "text", "text": "\n".join(lines)}]
    calls = []

    async def invoke(store, run, definition, args):
        calls.append(definition["id"])
        return raw

    monkeypatch.setattr(mcp, "invoke", invoke)
    path = "/large_tool_results/diff"
    answers = iter([
        instruction(tool, {}, "diff"),
        instruction("grep", {"path": path, "pattern": "changed_value", "output_mode": "content"}, "find"),
        instruction("read_file", {"file_path": path, "offset": 3299, "limit": 4}, "page"),
        {"content": "Review complete."},
        instruction("read_file", {"file_path": path, "offset": 3300, "limit": 1}, "later"),
        {"content": "Verified from the saved result."},
    ])
    messages = []

    def provider(request):
        messages.append(json.loads(request.content)["messages"][-1])
        return reply(next(answers))

    async def unexpected(*args):
        pytest.fail("Unexpected local tool")

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), unexpected).once()
    detail = store.thread(owner, thread)
    assert detail["status"] == "completed"
    assert calls == [tool]
    assert path in messages[1]["content"] and "75319" not in messages[1]["content"]
    assert "75319" in messages[2]["content"] and "75319" in messages[3]["content"]
    source, search, page = detail["calls"]
    assert source["result"] == raw
    events = detail["execution_log"][0]["events"]
    saved, = [e["data"] for e in events if e["kind"] == "tool_result_saved"]
    assert (saved["path"], saved["lines"], saved["receipt"]) == (path, 4823, source["seq"])
    for receipt in (search, page):
        event = next(e["data"] for e in events if e["kind"] == "tool_result"
                     and e["data"]["receipt"] == receipt["seq"])
        assert event["source_receipt"] == source["seq"] and event["path"] == path
        assert event["status"] == "completed"
        if receipt == page:
            assert (event["offset"], event["limit"]) == (3299, 4)
    assert "75319" not in json.dumps(events) and "changed_value" not in json.dumps(events)


    store.enqueue(owner, "Check the same line again.", "followup", thread=thread)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), unexpected).once()
    later = store.thread(owner, thread)
    assert later["status"] == "completed" and calls == [tool]
    assert "75319" in messages[-1]["content"]
    read_event, = [e["data"] for e in later["execution_log"][-1]["events"] if e["kind"] == "tool_result"]
    assert read_event["source_receipt"] == source["seq"]
    coverage, = [e["data"] for e in later["execution_log"][-1]["events"] if e["kind"] == "review_coverage"]
    assert coverage["new_lines"] == 1 and coverage["streak"] == 0


async def test_read_back_window_is_larger_than_inline_result_limit():
    from agentos.deep_graph import EVIDENCE_INLINE_LIMIT

    text = "\n".join(f"Record {n:04} " + "x" * 60 for n in range(500))

    async def lookup(*args):
        return text

    path = "/large_tool_results/doc"
    model = ScriptModel(responses=[
        invoke_tool("library", {}, "doc"),
        invoke_tool("read_file", {"file_path": path, "offset": 100, "limit": 180}, "window"),
        AIMessage(content="Done"),
    ])
    graph = build_graph(model, "", ["library"], {"library": SCHEMA}, lookup,
                        InMemorySaver(), ignore_framework_receipt)
    state = await graph.ainvoke({"messages": [("user", "Read the book")]}, config("book"))
    preview, page = [m.text for m in state["messages"] if isinstance(m, ToolMessage)]
    assert "500 lines" in preview and "offset=" in preview
    assert len(preview) < EVIDENCE_INLINE_LIMIT < len(page)
    assert "Record 0100" in page and "Record 0279" in page
