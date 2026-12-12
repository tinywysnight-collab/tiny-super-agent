import json

import httpx
import pytest
from test_deep_worker import instruction

from agentos.delegation_evidence import grounded_summary
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


OWNER = {"id": "owner", "ws": "workspace"}
SOURCE = "https://github.com/pallets/flask/blob/main/README.md"


def test_synthesis_keeps_sourced_absence_and_direct_tool_evidence():
    child = {"name": "Repo", "status": "completed",
             "answer": "The installation steps are absent from the recorded README. " + SOURCE,
             "evidence": [{"name": "github_readme", "result": {"source": SOURCE},
                           "finding": "The installation steps are absent from the recorded README. " + SOURCE}]}
    direct = ({"name": "github_readme", "result": {
        "text": "Workspace notes.", "truncated": True, "source": "https://example.org/readme"}},
        {"name": "calendar", "result": ["Meeting at 10:00"]})
    answer = grounded_summary([child], "en", json.dumps({"sections": [SOURCE], "direct_quotes": [[]]}), direct)
    assert child["answer"] in answer
    assert "excerpt" in answer and "https://example.org/readme" in answer
    assert "Meeting at 10:00" in answer
    malformed = grounded_summary([child], "en", json.dumps({"direct_quotes": [["invented command"]]}), direct)
    assert "invented command" not in malformed and "Workspace notes." in malformed


def define(store, name, tools=(), delegates=()):
    return store.save_agent(OWNER, {
        "name": name, "model": name.lower(), "instructions": f"You are the {name} Agent.",
        "tools": list(tools), "delegate_ids": list(delegates),
    })


def delivery(message):
    return httpx.Response(200, json={
        "choices": [{"message": message}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 3},
    })


@pytest.fixture
def workspace(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    github = define(store, "GitHub", ["github_readme"])
    weather = define(store, "Weather", ["weather"])
    project = define(store, "Project", delegates=[github["id"], weather["id"]])
    return store, project, github, weather


async def no_tool(name, args):
    pytest.fail(f"Unexpected business call {name} {args}")


@pytest.mark.parametrize("document,truncated,quotes,expected", [
    ("Flask is a lightweight framework.", False, [], "does not provide"),
    ("Flask is a lightweight framework.", True, [], "README excerpt"),
    ("# Setup\nUse the package manager:\npip install Flask", False, ["pip install Flask"], "pip install Flask"),
    ("Project information only.", False, ["pip install invented-package"], "could not verify"),
])
async def test_parent_checks_child_installation_claim_against_readme(
    workspace, document, truncated, quotes, expected,
):
    store, project, github, _ = workspace
    root = store.enqueue(OWNER, "Give the installation steps from pallets/flask's README.",
                         "request", agent=project["id"])
    reads = []
    extractions = []

    def provider(request):
        payload = json.loads(request.content)
        last = payload["messages"][-1]
        if payload.get("response_format"):
            data = json.loads(last["content"])
            extractions.append((payload["model"], data))
            return delivery({"content": json.dumps({"quotes": quotes, "subject": "installation steps"})})
        if payload["model"] == "github":
            if last["role"] == "user":
                return delivery(instruction("github_readme", {"repo": "pallets/flask"}, "read"))
            return delivery({"content": "Install with pip install invented-package. " + SOURCE})
        if last["role"] == "user":
            return delivery(instruction("delegate_to_agents", {"assignments": [
                {"agent_id": github["id"], "brief": "Find the README installation steps.", "required_tools": ["github_readme"]}
            ]}, "jobs"))
        return delivery({"content": json.dumps({"sections": [SOURCE]})})

    async def tool(name, args):
        reads.append((name, args))
        return {"text": document, "source": SOURCE, "truncated": truncated}

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), tool)
        assert await worker.once() and await worker.once()
        child = store.thread(OWNER, root["thread_id"])["children"][0]
        child_detail = store.thread(OWNER, child["thread_id"])
        child_text = child_detail["messages"][-1]["text"]
        assert "invented-package" not in child_text and expected in child_text
        assert child["preview"] == child_text and SOURCE in child_text
        replacement = Worker(Store(store.cfg), ChatModel(http), tool)
        assert await replacement.once() and not await replacement.once()
    detail = store.thread(OWNER, root["thread_id"])
    answer = detail["messages"][-1]["text"]
    assert "invented-package" not in answer
    assert SOURCE in answer and expected in answer
    if not quotes:
        assert "does not provide installation steps" in answer
    assert len(extractions) == 1 and extractions[0][0] == "github" and extractions[0][1]["readme"] == document
    assert reads == [("github_readme", {"repo": "pallets/flask"})]


async def test_parent_can_answer_without_dispatch_and_only_lists_configured_agents(workspace):
    store, project, github, weather = workspace
    unlisted = define(store, "Timezone")
    root = store.enqueue(OWNER, "Hello", "hello", agent=project["id"])
    seen = []

    def provider(request):
        data = json.loads(request.content)
        seen.append(data)
        return delivery({"content": "Hello."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), no_tool).once()
    assert len(seen) == 1 and seen[0]["model"] == "project"
    names = {entry["function"]["name"] for entry in seen[0]["tools"]}
    assert "delegate_to_agents" in names and not {"github_readme", "weather"} & names
    wire = json.dumps(seen[0])
    assert github["id"] in wire and weather["id"] in wire and unlisted["id"] not in wire
    detail = store.thread(OWNER, root["thread_id"])
    assert detail["status"] == "completed" and detail["messages"][-1]["text"] == "Hello."
    assert len(store.tasks(OWNER)) == 1


@pytest.mark.parametrize("unavailable", [False, True])
async def test_async_delegation_resumes_original_parent_after_children(workspace, unavailable):
    store, _, github, weather = workspace
    root = store.enqueue(
        OWNER, "@Project Read https://github.com/pallets/flask's README and check venue weather.", "request"
    )
    seen = []
    observed = []
    synthesis_inputs = []

    def provider(request):
        payload = json.loads(request.content)
        model, messages = payload["model"], payload["messages"]
        seen.append(model)
        last = messages[-1]
        if payload.get("response_format"):
            assert model == "github"
            return delivery({"content": json.dumps({"quotes": ["Install with pip."]})})
        if model == "project":
            if last["role"] != "tool":
                return delivery(instruction("delegate_to_agents", {"assignments": [
                    {"agent_id": weather["id"], "brief": "Check venue weather.", "required_tools": ["weather"]},
                    {"agent_id": github["id"], "brief": "Read pallets/flask installation steps.", "required_tools": ["github_readme"]},
                ]}, "batch"))
            synthesis_inputs.append(last["content"])
            assert not payload.get("tools")
            # The synthesizing model omits the README and contradicts the observed reading.
            return delivery({"content": "Shanghai 28°C."})
        assert "delegate_to_agents" not in {t["function"]["name"] for t in payload.get("tools", [])}
        if model == "weather":
            if last["role"] == "user":
                return delivery(instruction("ask_user", {"text": "Which city?"}, "city"))
            if last.get("tool_call_id") == "city":
                assert "上海" in last["content"]
                return delivery(instruction("weather", {"city": "Shanghai"}, "forecast"))
            return delivery({"content": "Shanghai 19°C."})
        assert model == "github"
        if last["role"] == "user":
            return delivery(instruction("github_readme", {"repo": "pallets/flask"}, "read"))
        return delivery({"content": "Install with pip. " + SOURCE})

    async def tool(name, args):
        observed.append((name, args))
        if name == "github_readme":
            return {"text": "Install with pip.", "source": SOURCE, "truncated": False}
        if unavailable:
            raise httpx.ReadTimeout("weather timeout")
        return {"city": "Shanghai", "current": {"temperature_2m": 19, "time": "2026-12-09T12:00"},
                "units": {"temperature_2m": "°C"}, "timezone": "Asia/Shanghai",
                "source": "https://open-meteo.com/"}

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), tool)
        assert await worker.once()
        assert store.thread(OWNER, root["thread_id"])["status"] == "awaiting_children"
        # New child agent versions after dispatch must not affect these children.
        store.save_agent(OWNER, {"name": "GitHub renamed", "model": "other-model", "tools": [],
                                 "instructions": "New version"}, github["id"])
        assert await worker.once()
        assert await worker.once()
        assert not await worker.once()
        with store.connection() as db:
            child = db.execute("SELECT thread_id, question_id FROM tasks WHERE agent_id=?",
                               (weather["id"],)).fetchone()
        assert child["question_id"]
        assert observed == [("github_readme", {"repo": "pallets/flask"})]
        reopened = Store(store.cfg)
        reopened.initialize()
        reopened.enqueue(OWNER, "上海", "city-answer", thread=child["thread_id"], question=child["question_id"])
        replacement = Worker(reopened, ChatModel(http), tool)
        assert await replacement.once()
        assert await replacement.once()
        assert not await replacement.once()
    detail = store.thread(OWNER, root["thread_id"])
    assert len(synthesis_inputs) == 1 and SOURCE in synthesis_inputs[0]
    assert [call for call, _ in observed] == ["github_readme", "weather"]
    assert seen == ["project", "weather", "github", "github", "github", "weather"] + (
        [] if unavailable else ["weather"]
    ) + ["project"]
    assert len(store.tasks(OWNER)) == 1
    assert SOURCE in " ".join(m["text"] for m in detail["messages"])
    if unavailable:
        assert detail["status"] == "failed"
        assert "19°C" not in " ".join(m["text"] for m in detail["messages"])
    else:
        answer = detail["messages"][-1]["text"]
        assert detail["status"] == "completed"
        assert "28°C" not in answer and "Shanghai" in answer and "19°C" in answer
        assert "Install with pip." in answer and SOURCE in answer
        assert "2026-12-09T12:00" in answer and "Asia/Shanghai" in answer
    assert detail["usage"]["model_calls"] == len(seen)


async def test_delegated_brief_cannot_introduce_repository(workspace):
    store, project, github, _ = workspace
    store.enqueue(OWNER, "Read https://github.com/pallets/flask", "root", agent=project["id"])
    def provider(request):
        payload = json.loads(request.content)
        if payload["model"] == "project":
            return delivery(instruction("delegate_to_agents", {"assignments": [
                {"agent_id": github["id"], "brief": "Read https://github.com/example/unrequested", "required_tools": ["github_readme"]},
            ]}, "batch"))
        return delivery(instruction("github_readme", {"repo": "example/unrequested"}, "read"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), no_tool)
        assert await worker.once()
        assert await worker.once()
    with store.connection() as db:
        assert db.execute("SELECT status FROM tasks WHERE agent_id=?", (github["id"],)).fetchone()[0] == "failed"
        assert db.execute("SELECT count(*) FROM tool_calls WHERE name='github_readme'").fetchone()[0] == 0


async def test_multiple_delegation_calls_become_one_batch(workspace):
    store, project, github, weather = workspace
    root = store.enqueue(OWNER, "Prepare a briefing", "two-calls", agent=project["id"])
    def provider(request):
        calls = []
        for specialist, brief in [(github, "Read the README."), (weather, "Check the weather.")]:
            message = instruction("delegate_to_agents", {"assignments": [
                {"agent_id": specialist["id"], "brief": brief, "required_tools": specialist["tools"]},
            ]}, "call-" + specialist["id"])
            calls.extend(message["tool_calls"])
        return delivery({"tool_calls": calls})
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), no_tool).once()
    parent = store.thread(OWNER, root["thread_id"])
    assert parent["status"] == "awaiting_children"
    assert {c["agent_id"] for c in parent["children"]} == {github["id"], weather["id"]}


async def test_model_cannot_assign_agent_outside_parent_list(workspace):
    store, project, _, _ = workspace
    other = define(store, "Another")
    root = store.enqueue(OWNER, "Delegate this", "unknown", agent=project["id"])
    def provider(request):
        return delivery(instruction("delegate_to_agents", {"assignments": [
            {"agent_id": other["id"], "brief": "Do something.", "required_tools": []},
        ]}, "forbidden"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), no_tool).once()
    detail = store.thread(OWNER, root["thread_id"])
    assert detail["status"] == "failed" and detail["messages"][-1]["text"] == "invalid_delegation"
    assert not detail["children"]


@pytest.mark.parametrize("weather_fails", [False, True])
async def test_parent_preserves_its_saved_readme_when_delegating_remaining_work(workspace, weather_fails):
    store, _, _, weather = workspace
    project = define(store, "Reader", ["github_readme"], [weather["id"]])
    thread = store.enqueue(OWNER, "Read pallets/flask", "old", agent=project["id"])["thread_id"]
    run = store.claim()
    store.tool_call(run, "github_readme", {"repo": "pallets/flask"}, {
        "source": SOURCE, "text": "Run make start.", "truncated": False,
    }, "completed", "read", "snapshot")
    store.finish(run, "completed", "Read the Flask README.")
    store.enqueue(OWNER, "Use the saved README for installation and delegate Shanghai weather.",
                  "mixed", thread=thread)

    def provider(request):
        payload = json.loads(request.content)
        last = payload["messages"][-1]
        if payload.get("response_format"):
            data = json.loads(last["content"])
            content = {"source": "saved", "document_question": "How do I install?",
                       "remaining_request": "Delegate Shanghai weather.", "required_tools": ["weather"]
                       } if "request" in data else {"quotes": ["Run make start."]}
            return delivery({"content": json.dumps(content)})
        if payload["model"] == "reader":
            if last.get("tool_call_id") == "assign":
                return delivery({"content": "Shanghai 19°C."})
            return delivery(instruction("delegate_to_agents", {"assignments": [
                {"agent_id": weather["id"], "brief": "Check Shanghai weather.", "required_tools": ["weather"]},
            ]}, "assign"))
        if last["role"] == "user":
            return delivery(instruction("weather", {"city": "Shanghai"}, "reading"))
        return delivery({"content": "Shanghai 19°C."})

    async def lookup(name, args):
        assert name == "weather" and args == {"city": "Shanghai"}
        if weather_fails:
            raise httpx.ReadTimeout("timeout")
        return {"city": "Shanghai", "current": {"temperature_2m": 19}, "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), lookup)
        assert await worker.once() and await worker.once() and await worker.once()
        assert not await worker.once()
    detail = store.thread(OWNER, thread)
    assert detail["status"] == ("failed" if weather_fails else "completed")
    answer = detail["messages"][-2 if weather_fails else -1]["text"]
    assert SOURCE in answer and "Run make start." in answer
    assert ("19°C" in answer) is not weather_fails


async def test_inline_helper_cannot_dispatch_workspace_children(workspace):
    store, project, _, _ = workspace
    thread = store.enqueue(OWNER, "Delegate a short check to a helper.", "inline",
                           agent=project["id"])["thread_id"]
    offered = []
    scripted = iter([
        instruction("task", {"subagent_type": "general-purpose", "description": "Review the note."}, "inline"),
        {"content": "Reviewed."}, {"content": "Done."},
    ])

    def provider(request):
        payload = json.loads(request.content)
        offered.append({entry["function"]["name"] for entry in payload.get("tools", [])})
        return delivery(next(scripted))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), no_tool).once()
    assert ["delegate_to_agents" in names for names in offered] == [True, False, True]
    detail = store.thread(OWNER, thread)
    assert detail["status"] == "completed" and not detail["children"]
    assert [(c["name"], c["status"]) for c in detail["calls"]] == [("task", "completed")]
