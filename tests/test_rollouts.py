from copy import deepcopy

import pytest

from agentos.rollouts import Rollouts
from agentos.store import Problem, Settings, Store

TOOL = {
    "id": "convert_timezone",
    "label": "Time zones",
    "description": "Convert a timestamp between two time zones",
    "parameters": {"type": "object", "properties": {"time": {"type": "string"}}},
}
OWNER = {"id": "owner", "ws": "workspace"}


@pytest.fixture
def fleet(tmp_path):
    store = Store(Settings(tmp_path / "agent.db", password="test-only"))
    store.initialize()
    return Rollouts(store)


def upload(fleet, content=b"wheel", name="timezones"):
    return fleet.upload(name, "1.0", f"{name}-1.0-py3-none-any.whl", content)


def test_rollout_publishes_only_after_last_load_and_keeps_receipts(fleet):
    fleet.register("a", "a1")
    fleet.register("b", "b1")
    release = upload(fleet)
    digest = release["digest"]
    assert release["state"] == "installing" and release["total"] == 2
    assert upload(fleet)["digest"] == digest and len(fleet.list()) == 1
    assert fleet.download(digest) == b"wheel"
    with pytest.raises(Problem, match="conflict"):
        upload(fleet, b"changed")

    fleet.report("a", "a1", digest, [TOOL], None)
    assert fleet.list()[0]["ready"] == 1
    data = {
        "name": "Time agent",
        "instructions": "Convert times",
        "model": "",
        "tools": [TOOL["id"]],
    }
    with pytest.raises(Problem, match="invalid_tool"):
        fleet.store.save_agent(OWNER, data)
    assert not fleet.catalog() and fleet.revision() == 0
    assert not fleet.register("c", "c1")["eligible"]
    fleet.store.enqueue(OWNER, "Quel temps?", "task", agent="general")
    assert fleet.store.claim(("c", "c1")) is None
    assert fleet.store.claim() is None
    fleet.report("b", "b1", digest, None, "import failed")
    assert not fleet.heartbeat("b", "b1")["assignments"]
    assert not fleet.catalog()
    assert fleet.list()[0]["workers"][1]["error"] == "import failed"
    fleet.retry(digest, "b")
    (retry,) = fleet.heartbeat("b", "b1")["assignments"]
    assert retry["digest"] == digest
    assert not fleet.heartbeat("a", "a1")["assignments"]
    fleet.report("b", "b1", digest, [TOOL], None, retry["attempt"])
    assert fleet.catalog() == [TOOL] and fleet.list()[0]["state"] == "published"
    assert fleet.revision() == 1
    fleet.report("b", "b1", digest, [TOOL], None, retry["attempt"])
    assert fleet.revision() == 1
    agent = fleet.store.save_agent(OWNER, data)
    assert agent["tools"] == [TOOL["id"]]
    assert fleet.store.claim(("c", "c1")) is None
    assert fleet.report("c", "c1", digest, [TOOL], None)["eligible"]
    assert fleet.store.claim(("c", "c1")) is not None


def test_wait_for_first_worker_and_fence_previous_instance(fleet):
    release = upload(fleet)
    digest = release["digest"]
    assert release["state"] == "waiting" and release["total"] == 0
    assert not fleet.register("a", "old")["eligible"]
    fleet.report("a", "old", digest, [TOOL], None)
    assert fleet.revision() == 1
    assert not fleet.register("a", "new")["eligible"]
    for stale in (
        lambda: fleet.report("a", "old", digest, [TOOL], None),
        lambda: fleet.register("a", "old"),
        lambda: fleet.heartbeat("a", "old"),
        lambda: fleet.drain("a", "old"),
    ):
        with pytest.raises(Problem):
            stale()
    assert fleet.heartbeat("a", "new")["assignments"][0]["digest"] == digest
    fleet.store.enqueue(OWNER, "test", "job", agent="general")
    assert fleet.store.claim(("a", "old")) is None
    assert fleet.store.claim(("a", "new")) is None
    assert fleet.report("a", "new", digest, [TOOL], None)["eligible"]
    assert fleet.store.claim(("a", "new"))
    assert fleet.revision() == 1


def test_explicit_drain_releases_gate_but_all_offline_cannot_publish(fleet, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("agentos.rollouts.time.time", lambda: now[0])
    fleet.register("a", "1")
    fleet.register("b", "2")
    fleet.store.enqueue(OWNER, "old task", "o", agent="general")
    active = fleet.store.claim(("b", "2"))
    digest = upload(fleet)["digest"]
    fleet.report("a", "1", digest, [TOOL], None)
    now[0] += 1000
    fleet.heartbeat("a", "1")
    assert not fleet.catalog() and fleet.list()[0]["total"] == 2
    now[0] += 1000
    fleet.drain("b", "2")
    assert not fleet.catalog()  # A is ready but is no longer online.
    assert fleet.store.claim(("b", "2")) is None
    fleet.store.finish(active, "completed", "finished the leased task")
    fleet.heartbeat("a", "1")
    assert fleet.catalog() == [TOOL]
    assert not fleet.list()[0]["workers"][1]["target"]


def test_retiring_last_eligible_worker_and_new_worker_loading(fleet):
    fleet.register("a", "a")
    fleet.register("b", "b")
    digest = upload(fleet)["digest"]
    fleet.report("a", "a", digest, [TOOL], None)
    fleet.drain("a", "a")
    fleet.drain("b", "b")
    assert not fleet.catalog()
    assert not fleet.register("c", "c")["eligible"]
    assert fleet.report("c", "c", digest, [TOOL], None)["eligible"]
    assert fleet.catalog() == [TOOL]


def test_definition_mismatch_and_reserved_id_keep_existing_registry(fleet):
    fleet.register("a", "1")
    fleet.register("b", "2")
    digest = upload(fleet)["digest"]
    fleet.report("a", "1", digest, [TOOL], None)
    other = deepcopy(TOOL)
    other["description"] = "other schema"
    fleet.report("b", "2", digest, [other], None)
    assert fleet.list()[0]["workers"][1]["status"] == "failed"
    assert not fleet.catalog()
    fleet.retry(digest, "b")
    (retry,) = fleet.heartbeat("b", "2")["assignments"]
    fleet.report("b", "2", digest, [TOOL], None, retry["attempt"])
    second = upload(fleet, b"two", "other")["digest"]
    for reserved in ("ask_user", "weather", "github_readme", TOOL["id"]):
        (assignment,) = fleet.heartbeat("a", "1")["assignments"]
        fleet.report("a", "1", second, [TOOL | {"id": reserved}], None, assignment["attempt"])
        assert fleet.catalog() == [TOOL] and fleet.revision() == 1
        fleet.retry(second, "a")


def test_deployment_plugins_can_only_be_granted_in_deployment_workspace(fleet):
    fleet.register("a", "1")
    digest = upload(fleet)["digest"]
    fleet.report("a", "1", digest, [TOOL], None)
    with fleet.store.connection(True) as db:
        db.execute("INSERT INTO workspaces VALUES('other-workspace')")
        db.execute(
            "INSERT INTO users(id,ws,username,password) VALUES('other','other-workspace','another', 'unused')"
        )
    data = {"name": "Helper", "instructions": "Help", "model": "", "tools": [TOOL["id"]]}
    author = {"id": "other", "ws": "other-workspace"}
    with pytest.raises(Problem, match="invalid_tool"):
        fleet.store.save_agent(author, data)
    assert fleet.store.save_agent(author, data | {"tools": ["weather"]})["version"] == 1


def test_worker_offline_before_upload_does_not_block_first_online_worker(fleet, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("agentos.rollouts.time.time", lambda: now[0])
    fleet.register("a", "a1")
    now[0] += 120
    release = upload(fleet)
    assert (release["state"], release["total"]) == ("waiting", 0)
    assert not release["workers"][0]["target"]
    assert not release["workers"][0]["online"]

    initial = fleet.register("b", "b1")
    assert not initial["eligible"] and initial["assignments"][0]["digest"] == release["digest"]
    assert fleet.list()[0]["total"] == 1
    assert fleet.report("b", "b1", release["digest"], [TOOL], None)["eligible"]
    assert fleet.catalog() == [TOOL]
    published = fleet.list()[0]
    assert (published["ready"], published["total"]) == (1, 1)
    assert not fleet.heartbeat("a", "a1")["eligible"]
    assert fleet.report("a", "a1", release["digest"], [TOOL], None)["eligible"]


@pytest.mark.parametrize("contact", ["heartbeat", "register", "report"])
def test_selected_offline_worker_keeps_target_but_must_catch_up_before_claim(
    fleet, monkeypatch, contact
):
    now = [1000.0]
    monkeypatch.setattr("agentos.rollouts.time.time", lambda: now[0])
    fleet.register("a", "a1")
    fleet.register("b", "b1")
    first = upload(fleet, b"first", "first")["digest"]
    old_tool = TOOL | {"id": "old_clock"}
    fleet.report("a", "a1", first, [old_tool], None)
    fleet.report("b", "b1", first, [old_tool], None)
    digest = upload(fleet)["digest"]
    fleet.report("b", "b1", digest, [TOOL], None)
    now[0] += 120
    assert fleet.heartbeat("b", "b1")["eligible"]
    pending = fleet.list()[0]
    assert (pending["state"], pending["ready"], pending["total"]) == ("installing", 1, 2)
    assert pending["workers"][0]["target"] and not pending["workers"][0]["online"]

    if contact == "report":
        state = fleet.report("a", "a1", first, [old_tool], None)
    else:
        state = getattr(fleet, contact)("a", "a1")
    assert not state["eligible"] and state["assignments"][0]["digest"] == digest
    fleet.store.enqueue(OWNER, "time", "job", agent="general")
    assert fleet.store.claim(("a", "a1")) is None
    assert fleet.report("a", "a1", digest, [TOOL], None)["eligible"]
    assert fleet.list()[0]["state"] == "published"
    assert fleet.store.claim(("a", "a1")) is not None


def test_worker_still_preparing_at_upload_is_not_an_initial_target(fleet):
    first = upload(fleet, b"first", "first")["digest"]
    assert not fleet.register("a", "a1")["eligible"]
    second = upload(fleet)
    assert (second["state"], second["total"]) == ("waiting", 0)
    assert not fleet.heartbeat("a", "a1")["eligible"]
    assert fleet.list()[0]["total"] == 0
    assert not fleet.register("b", "b1")["eligible"]
    assert fleet.list()[0]["total"] == 1
    fleet.report("b", "b1", first, [TOOL | {"id": "other"}], None)
    fleet.report("b", "b1", second["digest"], [TOOL], None)
    assert fleet.catalog() == [TOOL]


def test_returning_process_adopts_empty_cohort_and_replacement_finishes_after_drain(
    fleet, monkeypatch
):
    now = [1000.0]
    monkeypatch.setattr("agentos.rollouts.time.time", lambda: now[0])
    fleet.register("a", "a1")
    now[0] += 120
    release = upload(fleet)
    assert release["total"] == 0
    assert not fleet.heartbeat("a", "a1")["eligible"]
    assert fleet.list()[0]["total"] == 1
    assert not fleet.register("b", "b1")["eligible"]
    fleet.drain("a", "a1")
    assert fleet.list()[0]["total"] == 0
    assert fleet.report("b", "b1", release["digest"], [TOOL], None)["eligible"]
    published = fleet.list()[0]
    assert (published["state"], published["ready"], published["total"]) == ("published", 1, 1)
