"""EV-04. Inspect optional receipt hints on the native model wire."""

import json

import pytest
from test_answer_verification import execute, setup
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_workspace_delegation_graph import OWNER, define

from agentos import deep_execution
from agentos import mcp_connections as mcp
from agentos.evidence_text import cited_lines, source_segments
from agentos.store import Store

pytestmark = pytest.mark.raw_requests


@pytest.fixture
def reader(tmp_path):
    store = setup(tmp_path, designated=False)
    tool = tools_for(store, False, ("policy", True))["policy"]["id"]
    agent = define(store, "Analyst", tools=[tool])
    return store, tool, agent["id"]


async def run_task(reader, steps, key="start"):
    store, _, agent = reader
    thread = store.enqueue(OWNER, "Return JSON with only the active field.", key, agent=agent)[
        "thread_id"
    ]
    payloads = []
    responses = iter([*steps, {"content": '{"active":true}'}])

    def respond(req):
        payloads.append(json.loads(req.content))
        return reply(next(responses))

    await execute(store, respond)
    detail = store.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == '{"active":true}'
    return payloads, detail["calls"]


async def test_inline_receipt_hints_are_optional_and_run_scoped(reader, monkeypatch):
    _, tool, _ = reader
    text = "Private material\nOld rule\nException\nReplacement"

    async def lookup(store, run, entry, args):
        if args["key"] == "missing":
            raise mcp.Problem(422, "mcp_tool_failed")
        return [{"type": "text", "text": text}]

    monkeypatch.setattr(mcp, "invoke", lookup)
    reads = {
        "tool_calls": [
            instruction(tool, {"key": key}, key)["tool_calls"][0] for key in ("missing", "found")
        ]
    }
    notes = "/working_notes.md"
    payloads, (failed, found, save, read) = await run_task(
        reader,
        [
            reads,
            instruction("write_file", {"file_path": notes, "content": "Private note"}, "save"),
            instruction("read_file", {"file_path": notes}, "notes"),
        ],
    )
    assert failed["status"] == "failed"
    status = payloads[1]["messages"][-1]["content"]
    ref = f"[R{found['seq']}:L1-L4]"
    assert ref in status and "found" in status
    assert "optional" in status.lower() and "format" in status
    assert "prefer" in status.lower() and "precise" in status.lower()
    assert "each material claim" in status.lower() and "strict" in status.lower()
    for payload in payloads:
        status = payload["messages"][-1]["content"]
        assert "Private material" not in status and "Private note" not in status
        assert ref not in payload["messages"][0]["content"]
        assert all(f"[R{row['seq']}:" not in status for row in (failed, save, read))
    assert ref in status
    assert found["result"] == [{"type": "text", "text": text}]
    again, (other,) = await run_task(reader, [instruction(tool, {"key": "found"}, "found")], "next")
    other_status = again[-1]["messages"][-1]["content"]
    assert f"[R{other['seq']}:L1-L4]" in other_status and ref not in other_status


async def test_saved_window_hint_uses_root_receipt_and_delivered_lines(reader, monkeypatch):
    _, tool, _ = reader
    text = "\n".join(f"Private {i} " + "x" * 50 for i in range(300))
    blocks = [{"type": "resource", "resource": {"uri": "file:///policy", "text": text}}]

    async def lookup(*args):
        return blocks

    monkeypatch.setattr(mcp, "invoke", lookup)
    path = "/large_tool_results/saved"
    payloads, (source, page, raw) = await run_task(
        reader,
        [
            instruction(tool, {}, "saved"),
            instruction("read_file", {"file_path": path, "offset": 30, "limit": 3}, "page"),
            instruction("read_file", {"file_path": "/large_tool_results/raw/saved"}, "raw"),
        ],
    )
    status = payloads[2]["messages"][-1]["content"]
    assert "[R" not in payloads[1]["messages"][-1]["content"]
    assert f"page [R{source['seq']}:L31-L33]" in status
    sources = source_segments(json.dumps(source["result"]), mcp=True)
    assert cited_lines(sources, 31, 33) == "\n".join(text.splitlines()[28:31])
    assert "Private" not in status
    assert f"[R{page['seq']}:" not in status
    assert f"[R{raw['seq']}:" not in payloads[3]["messages"][-1]["content"]
    assert f"raw [R{source['seq']}:" not in payloads[3]["messages"][-1]["content"]
    assert source["result"] == blocks


@pytest.mark.parametrize("lines,kept", [((31, 61, 31), (61, 31)), (range(1, 10), range(2, 10))])
async def test_frozen_candidate_keeps_only_distinct_ranges_on_recovery(reader, monkeypatch, lines, kept):
    store, tool, agent = reader
    thread = store.enqueue(OWNER, "Only JSON.", "freeze", agent=agent)["thread_id"]

    async def lookup(*args):
        return [{"type": "text", "text": "Private material\n" * 9000}]

    async def interrupt(store, run, *args):
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))

    monkeypatch.setattr(mcp, "invoke", lookup)
    path = "/large_tool_results/saved"
    pages = [
        instruction("read_file", {"file_path": path, "offset": n - 1, "limit": 1}, f"page{i}")
        for i, n in enumerate(lines)
    ]
    steps = iter([instruction(tool, {}, "saved"), *pages, {"content": '{"active":true}'}])
    with monkeypatch.context() as patch:
        patch.setattr(deep_execution, "verify", interrupt)
        await execute(store, lambda req: reply(next(steps)))
    source = store.thread(OWNER, thread)["calls"][0]
    with store.connection() as db:
        frozen = json.loads(db.execute("SELECT candidate FROM run_harness_policy").fetchone()[0])
    assert frozen["_evidence_ranges"] == [f"[R{source['seq']}:L{line}-L{line}]" for line in kept]
    assert "Private material" not in json.dumps(frozen)
    await execute(Store(store.cfg), lambda req: pytest.fail("Recovery replayed the model"))
    detail = store.thread(OWNER, thread)
    assert detail["status"] == "completed" and "_evidence_ranges" not in json.dumps(detail)
    assert detail["messages"][-1]["text"] == '{"active":true}'


@pytest.mark.parametrize("fields,first", [({}, 5), ({"id": 42}, 6)])
async def test_item_pages_resolve_to_the_root_without_generated_headings(reader, monkeypatch, fields, first):
    _, tool, _ = reader
    value = [
        {"body": "x" * 6500},
        {**fields, "body": "Old rule\nNew rule"},
    ]

    async def lookup(*args):
        return value

    monkeypatch.setattr(mcp, "invoke", lookup)
    path = "/large_tool_results/items/list/002.txt"
    payloads, (source, _) = await run_task(
        reader,
        [
            instruction(tool, {}, "list"),
            instruction("read_file", {"file_path": path}, "item"),
        ],
    )
    status = payloads[-1]["messages"][-1]["content"]
    assert f"item [R{source['seq']}:L{first}-L{first + 1}]" in status
    sources = source_segments(json.dumps(source["result"]), mcp=True)
    assert cited_lines(sources, first, first + 1) == value[1]["body"]


async def test_limit_citations_and_avoid_stale_ids_on_failure(reader, monkeypatch):
    _, tool, _ = reader

    async def lookup(store, run, entry, args):
        if args["n"] == -1:
            raise mcp.Problem(422, "mcp_tool_failed")
        return "\n".join("X" * 60 for _ in range(50))

    monkeypatch.setattr(mcp, "invoke", lookup)
    reads = {
        "tool_calls": [instruction(tool, {"n": n}, f"read{n}")["tool_calls"][0] for n in range(9)]
    }
    payloads, calls = await run_task(reader, [reads, instruction(tool, {"n": -1}, "read8")])
    first = payloads[1]["messages"][-1]["content"]
    assert first.count("[R") == 8 and "read0 [R" not in first
    assert f"read8 [R{calls[8]['seq']}:L1-L36]" in first
    assert "read8 [R" not in payloads[2]["messages"][-1]["content"]


async def test_inline_reference_matches_the_grader_line_coordinates(reader, monkeypatch):
    _, tool, _ = reader

    async def lookup(*args):
        return "Heading\u2028Subheading\nReplacement rule"

    monkeypatch.setattr(mcp, "invoke", lookup)
    payloads, (source,) = await run_task(reader, [instruction(tool, {}, "read")])
    status = payloads[-1]["messages"][-1]["content"]
    assert f"read [R{source['seq']}:L1-L2]" in status


async def test_earlier_run_file_can_be_read_without_authorizing_a_new_reference(
    reader, monkeypatch
):
    store, tool, agent = reader
    thread = store.enqueue(OWNER, "Get policies", "first", agent=agent)["thread_id"]

    async def lookup(*args):
        return "Policy record\n" * 800

    monkeypatch.setattr(mcp, "invoke", lookup)
    responses = iter(
        [
            instruction(tool, {}, "policies"),
            {"content": "Saved."},
            instruction(
                "read_file", {"file_path": "/large_tool_results/policies", "limit": 2}, "again"
            ),
            {"content": "Read."},
        ]
    )
    payloads = []

    def respond(req):
        payloads.append(json.loads(req.content))
        return reply(next(responses))

    await execute(store, respond)
    store.enqueue(OWNER, "Read the opening again", "second", thread=thread)
    await execute(store, respond)
    source, page = store.thread(OWNER, thread)["calls"]
    assert source["run"] != page["run"] and page["status"] == "completed"
    latest = payloads[-1]["messages"]
    assert "Policy record" in latest[-2]["content"]
    assert "[R" not in latest[-1]["content"]
