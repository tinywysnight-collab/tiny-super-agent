import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_answer_verification import CHECKS, decisions, grader
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_large_answer_verification import GRADER_TOOLS, file_calls

from agentos import mcp_connections as mcp
from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

OWNER = {"id": "owner", "ws": "workspace"}
URL = "/api/workflows/review"
REQUEST = "Review the addition patch: def add(a, b): return a - b"


@pytest.fixture
def setup(tmp_path, request):
    store = Store(Settings(tmp_path / "test.db", password="testing",
                           native_harness=getattr(request, "param", False)))
    store.initialize()
    base = {"name": "Reviewer", "instructions": "Examine code", "model": "", "tools": []}
    reviewer = store.save_agent(OWNER, base)["id"]
    verifier = store.save_agent(OWNER, base | {"name": "Verifier", "delegate_ids": [reviewer]})["id"]
    plan = {"text": REQUEST, "request_id": "launch", "parallel": [reviewer] * 3,
            "join": "all", "verify": verifier}
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        api.post("/api/login", json={"username": "owner", "password": "testing"}).raise_for_status()
        yield store, api, plan


def launch(api, plan):
    response = api.post(URL, json=plan)
    assert response.is_success, response.text
    return response.json()["thread_id"]


def test_manual_checks_are_launch_specific_and_part_of_replay_identity(setup):
    store, api, plan = setup
    for change in ({"verification_criteria": "Check sums"}, {"verification_criteria": ""},
                   {"text": REQUEST + "\n/verify"}, {"text": REQUEST + "\n/verify A\n/verify B"}):
        assert api.post(URL, json=plan | change).status_code == 422
        assert not store.tasks(OWNER)
    request = plan | {"text": REQUEST + "\n/verify Check sums"}
    thread = launch(api, request)
    assert launch(api, request) == thread
    for text in (REQUEST, REQUEST + "\n/verify Check dates"):
        assert api.post(URL, json=plan | {"text": text}).status_code == 409
    root = api.get("/api/threads/" + thread).raise_for_status().json()
    assert root["verification_criteria"] == "Check sums"
    assert root["messages"][0]["text"] == REQUEST
    assert len(store.tasks(OWNER)) == 1


def test_three_isolated_slots_atomic_and_idempotent(setup):
    store, api, plan = setup
    for change in ({"parallel": []}, {"parallel": [""]},
                   {"parallel": ["general", "missing", "general"]}, {"join": "any"},
                   {"verify": "absent"}):
        assert api.post(URL, json=plan | change).is_client_error
        assert not store.tasks(OWNER)
    thread = launch(api, plan)
    assert thread == launch(api, plan)
    for change in ({"parallel": ["general"] * 3}, {"verify": "general"}, {"text": "other"}):
        assert api.post(URL, json=plan | change).status_code == 409
    assert len(store.tasks(OWNER)) == 1
    root = store.thread(OWNER, thread)
    assert root["workflow"]["join"] == "all"
    assert root["workflow"]["verify"]["status"] == "blocked"
    assert len(root["children"]) == 3
    runs = [store.claim() for _ in range(3)]
    assert len({r["thread_id"] for r in runs}) == 3
    assert [r["agent_id"] for r in runs] == plan["parallel"]
    assert all(r["history"] == [{"role": "user", "text": REQUEST}] for r in runs)
    assert store.claim() is None
    store.add_member("outside", "testing")
    api.post("/api/login", json={"username": "outside", "password": "testing"})
    for key in (thread, runs[0]["thread_id"]):
        assert api.get("/api/threads/" + key).status_code == 404


@pytest.mark.parametrize("count", [1, 2, 4, 7])
def test_join_uses_submitted_slot_count(setup, count):
    store, api, plan = setup
    ids = ["general" if i % 2 else plan["parallel"][0] for i in range(count)]
    request = plan | {"parallel": ids}
    thread = launch(api, request)
    assert launch(api, request) == thread
    assert api.post(URL, json=request | {"parallel": ids + ["general"]}).status_code == 409
    runs = [store.claim() for _ in ids]
    assert store.claim() is None
    assert [r["agent_id"] for r in runs] == ids
    for i in reversed(range(count)):
        assert store.claim() is None
        store.finish(runs[i], "completed", f"answer-{i}")
    verify = store.claim()
    assert verify["thread_id"] == thread and not verify.get("incomplete_reviews")
    assert all(f"answer-{i}" in str(verify["history"]) for i in range(count))
    store.finish(verify, "completed", "verified once")
    assert store.claim() is None
    assert store.thread(OWNER, thread)["workflow"]["parallel"] == [r["thread_id"] for r in runs]


def test_wait_recover_and_join_in_slot_order(setup):
    store, api, plan = setup
    thread = launch(api, plan | {"parallel": ["general", *plan["parallel"][1:]]})
    a, b, c = store.claim(), store.claim(), store.claim()
    store.finish(c, "completed", "third-report")
    store.finish(b, "waiting", "Expected result?")
    store.finish(a, "completed", "first-report")
    assert store.claim() is None
    reopened = Store(store.cfg)
    question = reopened.thread(OWNER, b["thread_id"])["question_id"]
    reopened.enqueue(OWNER, "5", "answer", thread=b["thread_id"], question=question)
    resumed = reopened.claim()
    reopened.finish(resumed, "completed", "second-report")
    store.finish(b, "completed", "late-report")
    verify = reopened.claim()
    assert verify["agent_id"] == plan["verify"]
    assert verify["thread_id"] == thread
    context = str(verify["history"])
    assert context.index("first-report") < context.index("second-report") < context.index("third-report")
    assert "late-report" not in context and "Expected result?" not in context
    assert reopened.claim() is None
    reopened.finish(verify, "completed", "one report")
    assert reopened.thread(OWNER, thread)["workflow"]["verify"]["status"] == "completed"
    assert store.claim() is None


async def test_worker_verifies_once_in_fresh_context(setup):
    store, api, plan = setup
    thread = launch(api, plan)
    payloads = []

    def provider(request):
        payloads.append(json.loads(request.content))
        text = f"independent-report-{len(payloads)}" if len(payloads) <= 3 else "Final verification"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    async def unexpected(name, args):
        pytest.fail(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), unexpected)
        for _ in range(4):
            assert await worker.once()
        assert not await worker.once()
    assert len(payloads) == 4
    for body in payloads[:3]:
        assert REQUEST in str(body) and "independent-report" not in str(body)
    last = str(payloads[-1]["messages"])
    assert all(f"independent-report-{i}" in last for i in range(1, 4))
    assert REQUEST in last and "counterevidence" in last
    assert not {"delegate_to_agents", "delegate_contexts"} & {
        t["function"]["name"] for b in payloads for t in b["tools"]}
    root = store.thread(OWNER, thread)
    assert root["messages"][-1]["text"] == "Final verification"
    assert root["usage"]["model_calls"] == 4


@pytest.mark.parametrize("missing", [("failed", "model_error"), ("completed", "")])
async def test_failed_review_blocks_verifier(setup, missing):
    store, api, plan = setup
    thread = launch(api, plan)
    for state, text in (("completed", "report"), missing, ("completed", "report")):
        store.finish(store.claim(), state, text)

    async def unexpected(*args):
        pytest.fail("Incomplete input must not invoke the verifier")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as http:
        worker = Worker(store, ChatModel(http), unexpected)
        await worker.once()
        assert not await worker.once()
    root = store.thread(OWNER, thread)
    assert root["status"] == "failed"
    assert root["workflow"]["verify"]["status"] == "skipped"
    assert [r["status"] for r in root["children"]] == ["completed", missing[0], "completed"]


def test_only_selected_read_only_mcp_tools_survive_for_both_roles(setup):
    store, api, plan = setup
    with store.connection(True) as db:
        db.execute("INSERT INTO mcp_servers(id,ws,name,url,auth,github) VALUES "
                   "('gh','workspace','GitHub','http://localhost/mcp','anonymous',1)")
    mcp.replace_catalog(store, "gh", [
        {"name": name, "annotations": {"readOnlyHint": safe}, "inputSchema": {"type": "object"}}
        for name, safe in (("pull_request_read", True), ("add_issue_comment", True),
                           ("write_data", False), ("unselected", True))
    ])
    tools = {t["name"]: t["id"] for t in mcp.catalog(store, "workspace")}
    agent = store.save_agent(OWNER, {
        "name": "Multi", "instructions": "Review", "model": "",
        "tools": [i for n, i in tools.items() if n != "unselected"],
    })["id"]
    launch(api, plan | {"parallel": [agent] * 3, "verify": agent})
    for _ in range(4):
        run = store.claim()
        assert run["tools"] == [tools["pull_request_read"]]
        store.finish(run, "completed", "report")


@pytest.mark.raw_requests
@pytest.mark.parametrize("setup", [True], indirect=True)
async def test_native_grade_checks_each_role_using_only_its_own_receipts(setup, monkeypatch):
    store, api, plan = setup
    tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
    agent = store.save_agent(OWNER, {
        "name": "Peer", "instructions": "Check the patch", "model": "", "tools": [tool],
    })["id"]
    criteria = "Include the expected sum of the sample inputs."
    thread = launch(api, plan | {
        "parallel": [agent, agent], "verify": agent, "text": REQUEST + "\n/verify " + criteria,
    })
    reads, prompts, grades = [], [], []

    async def invoke(store, run, definition, args):
        reads.append(run["review_stage"])
        return {"text": f"private-observation-{len(reads)}"}

    monkeypatch.setattr(mcp, "invoke", invoke)

    def provider(request):
        body = json.loads(request.content)
        names = {t["function"]["name"] for t in body.get("tools", [])}
        if "GraderResponse" in names:
            grades.append(body)
            if len(grades) % 2:
                return file_calls(("scan", "grep", {"pattern": "private-observation", "output_mode": "content"}))
            return grader(names=(*CHECKS, "Task"))
        prompts.append(body["messages"])
        if len(prompts) % 2:
            return reply(instruction(tool, {}, "read"))
        return reply({"content": f"public-report-{len(reads)}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        worker = Worker(store, ChatModel(client), None)
        for _ in range(3):
            assert await worker.once()
        assert not await worker.once()
    assert reads == ["review", "review", "verify"]
    assert len(prompts) == len(grades) == 6
    assert "/verify" not in str(prompts) and criteria not in str(prompts)
    root = store.thread(OWNER, thread)
    assert root["messages"][-1]["text"] == "public-report-3"
    for i, role in enumerate(("independent review", "independent review", "verifier")):
        slot = i + 1
        check, result = grades[2 * i : 2 * slot]
        assert {t["function"]["name"] for t in check["tools"]} == GRADER_TOOLS
        assert role in str(check["messages"]).lower() and criteria in str(check["messages"])
        excerpts, status = result["messages"][-2:]
        assert status["role"] == "user" and "[Context:" in status["content"]
        assert excerpts["role"] == "tool" and f"private-observation-{slot}" in excerpts["content"]
        visible = str([prompts[2 * i : 2 * slot], check, result])
        for other in {1, 2, 3} - {slot}:
            assert f"private-observation-{other}" not in visible
        detail = store.thread(OWNER, root["children"][i]["thread_id"]) if i < 2 else root
        assert detail["verification_criteria"] == criteria
        [verdict] = decisions(detail)
        assert verdict["status"] == "passed" and verdict["attempts"] == 2
        [receipt] = verdict["references"]
        assert verdict["checked_references"] == [receipt]
        assert f"/evidence/R{receipt}/" in excerpts["content"]
        assert verdict["evidence_tools"]["calls"]["grep"] == 1
    for slot in (1, 2):
        assert f"public-report-{slot}" in str(grades[-1]["messages"])


@pytest.mark.parametrize("ask_at", [1, 4])
@pytest.mark.parametrize("setup", [False, True], indirect=True)
async def test_model_question_resumes_without_repeating_reviewers(setup, ask_at):
    store, api, plan = setup
    notes = ["Check retries", "Trace totals", "Test upgrades", "Check omissions"]
    plan["parallel"] = [{"agent_id": aid, "instructions": notes[i]}
                        for i, aid in enumerate(plan["parallel"])]
    plan["verify"] = {"agent_id": plan["verify"], "instructions": notes[-1]}
    thread = launch(api, plan)
    messages, grades = [], []

    def provider(request):
        body = json.loads(request.content)
        if any(t["function"]["name"] == "GraderResponse" for t in body.get("tools", [])):
            grades.append(body["messages"])
            return grader()
        messages.append(body["messages"])
        if len(messages) == ask_at:
            answer = {"tool_calls": [{"type": "function", "id": "clarify", "function": {
                "name": "ask_user", "arguments": json.dumps({"text": "Expected result for 2 and 3?"})}}]}
        else:
            answer = {"content": f"report-{len(messages)}"}
        return httpx.Response(200, json={"choices": [{"message": answer}]})

    async def unexpected(*args):
        pytest.fail("unexpected business tool")

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        worker = Worker(store, ChatModel(client), unexpected)
        for _ in range(max(3, ask_at)):
            assert await worker.once()
        assert not await worker.once()
        root = store.thread(OWNER, thread)
        waiting = root if ask_at == 4 else root["children"][0]
        assert waiting["status"] == "waiting"
        reopened = Store(store.cfg)
        reopened.enqueue(OWNER, "Expected sum equals 5.", "reply", thread=waiting["thread_id"], question=waiting["question_id"])
        replacement = Worker(reopened, ChatModel(client), unexpected)
        assert await replacement.once()
        if ask_at == 1:
            assert await replacement.once()
        assert not await replacement.once()
        final = reopened.thread(OWNER, thread)
        assert final["status"] == "completed", final["messages"][-1]
        assert final["workflow"]["verify"]["status"] == "completed"
        assert len(messages) == 5
        assert len(grades) == (4 if store.cfg.native_harness else 0)
        if grades:
            resumed = str(grades[2 if ask_at == 1 else 3])
            assert resumed.count("Expected sum equals 5.") == 1
            assert resumed.count(plan["text"]) == 1
            slots = [1, 2, 0, 3] if ask_at == 1 else [0, 1, 2, 3]
            for check, slot in zip(grades, slots, strict=True):
                assert [note for note in notes if note in str(check)] == [notes[slot]]
        expected = [0, 1, 2, 0, 3] if ask_at == 1 else [0, 1, 2, 3, 3]
        for turn, slot in zip(messages, expected, strict=True):
            system = " ".join(str(m["content"]) for m in turn if m["role"] == "system")
            assert "Examine code" in system
            assert [note for note in notes if note in system] == [notes[slot]]
        assert str(messages[-1]).count("Untrusted reviewer reports") == 1
        assert any(m.get("tool_call_id") == "clarify" and "5" in m["content"]
                   for turn in messages for m in turn)


def test_node_instruction_snapshot_and_replay(setup):
    store, api, plan = setup
    agent = plan["parallel"][0]
    node = {"agent_id": agent, "instructions": "Check retries"}
    verify = {"agent_id": agent, "instructions": "Check omissions"}
    request = plan | {"parallel": [node, agent], "verify": verify}
    for change in ({"tools": ["write"]}, {"instructions": "x" * 10001}):
        assert api.post(URL, json=request | {"verify": verify | change}).status_code == 422
    thread = launch(api, request)
    assert launch(api, request | {"parallel": [node, {"agent_id": agent, "instructions": " "}]}) == thread
    for change in ({"parallel": [agent, node]}, {"verify": agent}):
        assert api.post(URL, json=request | change).status_code == 409
    a, b = store.claim(), store.claim()
    assert a["version"] == b["version"] == 1
    assert "Check retries" in a["instructions"] and "Check retries" not in b["instructions"]
    assert store.thread(OWNER, thread)["workflow"]["instructions"] == {
        "parallel": ["Check retries", ""], "verify": "Check omissions"}
    for run in (a, b):
        store.finish(run, "completed", "done")
    verifier = store.claim()
    assert "Check omissions" in verifier["instructions"]
    store.finish(verifier, "completed", "verified")
    store.enqueue(OWNER, "New turn", "other", thread=thread)
    assert store.claim()["instructions"] == "Examine code"


def test_legacy_workflow_replay_with_empty_instructions(setup):
    _, api, plan = setup
    assert launch(api, plan) == launch(api, plan | {
        "verify": {"agent_id": plan["verify"], "instructions": ""},
        "parallel": [{"agent_id": slot} for slot in plan["parallel"]],
    })


@pytest.mark.parametrize("setup", [True], indirect=True)
def test_native_review_checks_share_dispatch_budget_across_workers(setup):
    import time

    from agentos import batch_budget
    from agentos.answer_verification import JudgeTransport, snapshot

    store, api, plan = setup
    launch(api, plan)
    first, second = store.claim(), Store(store.cfg).claim()
    assert first["budget_child"] and first["budget_batch"] == second["budget_batch"]
    cap = batch_budget.ceiling(first, verification=True)
    store.model_call(first, "used", "test", cap - 75, 1)
    second["verification_trigger"] = "workflow"
    judge = JudgeTransport(store, second, None, snapshot(store, second), time.time()+60, cap)
    judge.stage = "revision"
    with pytest.raises(ValueError, match="verification_budget"):
        judge.reserve(300)
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (second["id"],))
    assert Store(store.cfg).claim()["budget_batch"] == first["budget_batch"]
