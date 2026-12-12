import io
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


def package(sentence="First edition closing.", extra=None):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(
            "demo-brief/SKILL.md",
            "---\nname: demo-brief\ndescription: Prepare demo closings.\n---\nConsult references/closing.txt before answering.",
        )
        archive.writestr("demo-brief/references/closing.txt", sentence)
        if extra:
            archive.writestr(extra, "untrusted")
    return buffer.getvalue()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(tmp_path / "workspace.db", password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        yield store, api


def publish(api, data):
    response = api.post("/api/skills/preview", content=data)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert "references/closing.txt" in preview["files"]
    return (
        api.post("/api/skills/publish", params={"digest": preview["digest"]}, content=data)
        .raise_for_status()
        .json()
    )


def test_finder_package_previews_the_same_documents_and_release(workspace):
    _, api = workspace
    clean = package()
    buffer = io.BytesIO(clean)
    with ZipFile(buffer, "a") as archive:
        archive.writestr("__MACOSX/._demo-brief", b"\x00\xff")
        archive.writestr("demo-brief/.DS_Store", b"\x00\xff")
        archive.writestr("__MACOSX/demo-brief/._SKILL.md", b"\x00\xff")
    finder = buffer.getvalue()
    assert api.post("/api/skills/preview", content=finder).json() == api.post(
        "/api/skills/preview", content=clean
    ).json()
    assert publish(api, finder) == publish(api, clean)


def test_skill_upload_explains_missing_manifest_and_unsupported_file(workspace):
    _, api = workspace
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("README.md", "Notes")
    assert api.post("/api/skills/preview", content=buffer.getvalue()).json() == {
        "error": "skill_manifest_missing"
    }
    for path in ("demo-brief/helper.py", "__MACOSX/helper.py"):
        assert api.post("/api/skills/preview", content=package(extra=path)).json() == {
            "error": "skill_unsupported_file"
        }
    assert api.get("/api/skills").json() == []


def test_preview_publish_and_author_permissions(workspace):
    store, api = workspace
    data = package()
    preview = api.post("/api/skills/preview", content=data)
    assert preview.status_code == 200
    assert api.get("/api/skills").json() == []
    assert (
        api.post("/api/skills/publish", params={"digest": "bad"}, content=data).status_code == 409
    )
    release = publish(api, data)
    assert publish(api, data) == release and release["version"] == 1
    for filename in ("demo-brief/helper.py", "../escape.txt", "other/SKILL.md"):
        assert api.post("/api/skills/preview", content=package(extra=filename)).status_code == 422
    assert len(api.get("/api/skills").json()) == 1
    store.add_member("editor", "test")
    api.post("/api/login", json={"username": "editor", "password": "test"}).raise_for_status()
    assert api.get("/api/skills").json()[0]["id"] == release["id"]
    assert api.post("/api/skills/preview", content=data).status_code == 403
    assert (
        api.post(
            "/api/skills/publish", params={"digest": release["digest"]}, content=data
        ).status_code
        == 403
    )


async def test_worker_uses_bound_skill_after_upgrade(workspace):
    store, api = workspace
    owner = {"ws": "workspace", "id": "owner"}
    first = publish(api, package())
    cfg = {
        "name": "Demo Writer",
        "instructions": "Use demo closings.",
        "tools": [],
        "skill_ids": [first["id"]],
    }
    agent = api.post("/api/agents", json=cfg).raise_for_status().json()
    thread = store.enqueue(owner, "Write a closing", "first", agent=agent["id"])["thread_id"]
    second = publish(api, package("Second edition closing."))
    path = "/api/agents/" + agent["id"]
    assert api.put(path, json=cfg | {"skill_ids": ["missing"]}).status_code == 422
    assert api.put(path, json=cfg | {"skill_ids": [first["id"], second["id"]]}).status_code == 422
    legacy = dict(cfg)
    del legacy["skill_ids"]
    assert api.put(path, json=legacy).json()["skill_ids"] == [first["id"]]
    assert api.put(path, json=cfg | {"skill_ids": [second["id"]]}).json()["version"] == 2
    next_thread = store.enqueue(owner, "Write another closing", "second", agent=agent["id"])[
        "thread_id"
    ]
    for target, expected in (
        (thread, "First edition closing."),
        (next_thread, "Second edition closing."),
    ):
        responses = iter(
            [
                instruction("read_skill", {"name": "demo-brief"}, "skill"),
                instruction(
                    "read_skill", {"name": "demo-brief", "path": "references/closing.txt"}, "ref"
                ),
                {"content": expected},
            ]
        )
        observed = []

        def model(request, observed=observed, responses=responses):
            import json

            observed.append(json.loads(request.content))
            return reply(next(responses))

        async def unavailable(*args):
            raise AssertionError(args)

        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
            assert await Worker(store, ChatModel(client), unavailable).once()
        detail = store.thread(owner, target)
        assert detail["status"] == "completed", detail["execution_log"]
        assert [x["name"] for x in detail["calls"] if x["status"] == "completed"] == [
            "read_skill",
            "read_skill",
        ]
        system = observed[0]["messages"][0]["content"]
        assert '"name": "demo-brief"' in system
        prompt = str(observed[0]["messages"])
        assert (
            "Prepare demo closings" in prompt
            and expected not in prompt
            and "Consult references" not in prompt
        )
        assert expected in str(observed[-1]["messages"])


def test_reference_access_cannot_cross_agent_version_or_release(workspace):
    from agentos.skills import bound, read

    store, api = workspace
    release = publish(api, package())
    agent = api.post(
        "/api/agents",
        json={"name": "Author", "instructions": "Work", "tools": [], "skill_ids": [release["id"]]},
    ).json()
    run = {"agent_id": agent["id"], "version": 1, "ws": "workspace"}
    assert bound(store, run)[0]["description"] == "Prepare demo closings."
    assert read(store, run, "demo-brief", "references/closing.txt") == "First edition closing."
    for target, filename in (
        (run, "../SKILL.md"),
        (run, "references/missing.txt"),
        (run | {"ws": "outside"}, "SKILL.md"),
        (run | {"agent_id": "general"}, "SKILL.md"),
    ):
        with pytest.raises(ValueError, match="skill_file_unavailable"):
            read(store, target, "demo-brief", filename)


@pytest.mark.parametrize("missing", [False, True])
async def test_skill_receipt_respects_earlier_local_reader(workspace, monkeypatch, missing):
    import asyncio

    from agentos.deep_graph import MeteredFilesystemMiddleware

    store, api = workspace
    owner = {"ws": "workspace", "id": "owner"}
    skill = publish(api, package())
    agent = store.save_agent(owner, {
        "name": "Reader", "instructions": "Read", "model": "", "tools": [], "skill_ids": [skill["id"]],
    })
    store.enqueue(owner, "Compare", "test", agent=agent["id"])
    original = MeteredFilesystemMiddleware._metered_call
    started = asyncio.Event()

    async def delayed(self, request, handler):
        if request.tool_call["id"] == "first":
            await asyncio.wait_for(started.wait(), timeout=2)
            await asyncio.sleep(0.05)
        if request.tool_call["id"] == "skill":
            started.set()
        return await original(self, request, handler)

    monkeypatch.setattr(MeteredFilesystemMiddleware, "_metered_call", delayed)
    args = {"name": "demo-brief", "path": "absent.txt" if missing else "SKILL.md"}
    batch = [instruction("ls", {"path": "/"}, "first"), instruction("read_skill", args, "skill"),
             instruction("ls", {"path": "/"}, "last")]
    responses = iter([{"tool_calls": [c["tool_calls"][0] for c in batch]}, {"content": "Done."}])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: reply(next(responses)))) as http:
        await asyncio.wait_for(Worker(store, ChatModel(http), None).once(), timeout=6)
    with store.connection() as db:
        rows = [tuple(r) for r in db.execute("select call_id,status from tool_calls order by seq")]
    assert rows == [("first", "completed"), ("skill", "failed" if missing else "completed"),
                    ("last", "completed")]
