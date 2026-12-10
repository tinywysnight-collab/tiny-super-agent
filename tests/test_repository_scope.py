import pytest

from agentos.runtime import ModelReply, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


@pytest.fixture
def workspace(tmp_path):
    store = Store(Settings(tmp_path / "scope.db", password="test-only"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    reader = store.save_agent(
        user,
        {
            "name": "Reader",
            "instructions": "Read the README.",
            "tools": ["github_readme"],
            "model": "",
        },
    )
    return store, user, reader["id"]


class Reader:
    def __init__(self, *targets):
        self.targets = targets
        self.reads = []

    async def decide(self, model, instructions, history, tools):
        if history[-1]["role"] in ("tool", "tool_batch"):
            return ModelReply({"action": "finish", "text": "Read the README."}, model, 1, 1)
        calls = [
            {"action": "tool", "name": "github_readme", "arguments": {"repo": target}}
            for target in self.targets
        ]
        return ModelReply({"action": "tools", "calls": calls}, model, 1, 1)

    async def tool(self, name, args):
        self.reads.append(args["repo"])
        return {"text": "A library.", "source": "https://github.com/pallets/flask"}


@pytest.mark.parametrize(
    "prompt",
    [
        "请读 https://github.com/Pallets/Flask/ 的 README。",
        "Read pallets/flask. See also the file /tmp/other/repo and https://example.org/other/repo.",
        "Read https://github.com/pallets/flask/blob/main/README.md (file: docs/guide.md).",
    ],
)
async def test_refuse_mismatched_read_before_any_tool_in_batch(workspace, prompt):
    store, user, agent = workspace
    task = store.enqueue(user, prompt, "initial", agent=agent)
    model = Reader("pallets/flask", "other/repo")
    await Worker(store, model, model.tool).once()
    detail = store.thread(user, task["thread_id"])
    assert not model.reads
    assert detail["messages"][-1]["text"] == "repository_not_requested"
    assert not detail["calls"]


async def test_refresh_keeps_or_replaces_previous_user_repository(workspace):
    store, user, agent = workspace
    task = store.enqueue(user, "Read https://github.com/Pallets/Flask.git", "initial", agent=agent)

    async def read(*names):
        model = Reader(*names)
        assert await Worker(store, model, model.tool).once()
        return model.reads

    assert await read("pallets/flask") == ["pallets/flask"]
    thread = task["thread_id"]
    store.enqueue(user, "check again", "second", thread=thread)
    assert await read("another/project") == []
    store.enqueue(user, "switch to example/new-project and org/companion", "third", thread=thread)
    assert await read("example/new-project", "org/companion") == [
        "example/new-project",
        "org/companion",
    ]
    store.enqueue(user, "compare again", "fourth", thread=thread)
    assert await read("pallets/flask") == []


@pytest.mark.parametrize("target", ["docs/example", "sample/project.md"])
async def test_named_repository_shorthand_and_url_grant_same_target(workspace, target):
    store, user, agent = workspace
    for ref in (target, f"https://github.com/{target}"):
        task = store.enqueue(user, f"Read {ref}", ref, agent=agent)
        model = Reader(target)
        await Worker(store, model, model.tool).once()
        assert model.reads == [target]
        assert store.thread(user, task["thread_id"])["status"] == "completed"


@pytest.mark.parametrize("possessive", ["'s", "’s"])
async def test_possessive_github_url_authorizes_the_repository(workspace, possessive):
    store, user, agent = workspace
    prompt = f"Read https://github.com/pallets/flask{possessive} README."
    store.enqueue(user, prompt, "read", agent=agent)
    model = Reader("pallets/flask")
    await Worker(store, model, model.tool).once()
    assert model.reads == ["pallets/flask"]


@pytest.mark.parametrize(
    ("prompt", "target"),
    [
        ("Show me the README for docs/example", "docs/example"),
        ("请看 sample/project.md 的 README", "sample/project.md"),
        ("Change repository to encode/httpx", "encode/httpx"),
    ],
)
async def test_followup_names_new_repository_for_readme(workspace, prompt, target):
    store, user, agent = workspace
    task = store.enqueue(user, "Read previous/repository", "initial", agent=agent)
    first = Reader("previous/repository")
    await Worker(store, first, first.tool).once()
    store.enqueue(user, prompt, "followup", thread=task["thread_id"])
    second = Reader(target)
    await Worker(store, second, second.tool).once()
    assert second.reads == [target]


async def test_file_path_does_not_grant_scope_or_replace_thread_target(workspace):
    store, user, agent = workspace
    task = store.enqueue(
        user, "Read https://github.com/pallets/flask (file: docs/guide.md).", "first", agent=agent
    )
    wrong = Reader("docs/guide.md")
    await Worker(store, wrong, wrong.tool).once()
    assert not wrong.reads

    store.enqueue(user, "Try again and check docs/guide.md", "next", thread=task["thread_id"])
    right = Reader("pallets/flask")
    await Worker(store, right, right.tool).once()
    assert right.reads == ["pallets/flask"]


@pytest.mark.parametrize(
    "followup",
    [
        "Read docs/guide.md in that same repository.",
        "Read docs/guide.md",
        "请读 docs/guide.md",
        "docs/guide.md in the current repository, please.",
        "请读 docs/guide.md 和 docs/intro.md，都在刚才的仓库里。",
        "In the current repository: docs/guide.md",
        "在原仓库：docs/guide.md",
    ],
)
async def test_original_repository_file_then_explicit_switch(workspace, followup):
    store, user, agent = workspace
    task = store.enqueue(user, "Read pallets/flask", "first", agent=agent)
    thread = task["thread_id"]

    async def read(*targets):
        model = Reader(*targets)
        assert await Worker(store, model, model.tool).once()
        return model.reads

    assert await read("pallets/flask") == ["pallets/flask"]
    store.enqueue(user, followup, "file", thread=thread)
    assert await read("pallets/flask") == ["pallets/flask"]
    store.enqueue(user, "Check again", "batch", thread=thread)
    assert await read("pallets/flask", "docs/guide.md") == []
    store.enqueue(user, "Switch to the repository docs/guide.md", "switch", thread=thread)
    assert await read("docs/guide.md") == ["docs/guide.md"]


async def test_fully_qualified_targets_take_precedence_over_incidental_short_path(workspace):
    store, user, agent = workspace
    store.enqueue(
        user,
        "Read https://github.com/pallets/flask and https://github.com/pallets/werkzeug; inspect src/server.",
        "first",
        agent=agent,
    )
    model = Reader("src/server")
    await Worker(store, model, model.tool).once()
    assert not model.reads


@pytest.mark.parametrize(
    "prompt",
    [
        "Compare https://github.com/pallets/flask and https://github.com/encode/httpx",
        "Compare https://github.com/pallets/flask and encode/httpx",
        "Compare pallets/flask and https://github.com/encode/httpx",
        "Read https://github.com/pallets/flask, then compare it with encode/httpx",
        "Read pallets/flask; then read https://github.com/encode/httpx",
    ],
)
async def test_multiple_repository_list(workspace, prompt):
    store, user, agent = workspace
    store.enqueue(user, prompt, "compare", agent=agent)
    model = Reader("pallets/flask", "encode/httpx")
    await Worker(store, model, model.tool).once()
    assert model.reads == ["pallets/flask", "encode/httpx"]


async def test_guess_without_user_repository_asks_and_resumes(workspace):
    store, user, agent = workspace
    store.locale(user, "zh-CN")
    task = store.enqueue(user, "请读 Flask 的 README", "initial", agent=agent)
    model = Reader("pallets/flask")
    worker = Worker(store, model, model.tool)
    await worker.once()
    detail = store.thread(user, task["thread_id"])
    assert detail["status"] == "waiting" and "仓库" in detail["messages"][-1]["text"]
    assert not model.reads
    store.enqueue(
        user,
        "https://github.com/pallets/flask",
        "confirm",
        thread=task["thread_id"],
        question=detail["question_id"],
    )
    await worker.once()
    assert model.reads == ["pallets/flask"]
