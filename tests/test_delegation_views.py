from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Settings, Store


def test_root_members_follow_children_questions_usage_and_revisions(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="testing"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    store.add_member("member", "testing")
    store.add_member("outside", "testing")
    token, member = store.login("member", "testing", None)
    sessions = (store.digest(token),)
    app = create_app(store)
    with TestClient(app, headers={"X-Workspace-Request": "1"}) as api:
        api.post("/api/login", json={"username": "outside", "password": "testing"})
        base = {"name": "Git", "tools": [], "model": "", "instructions": "Help"}
        git = store.save_agent(owner, base)["id"]
        project = store.save_agent(owner, base | {"name": "Project", "delegate_ids": [git, "general"]})
        root = store.enqueue(owner, "Research", "start", agent=project["id"])
        parent = store.claim()
        store.delegate(parent, [{"agent_id": git, "brief": "Repo?", "required_tools": []}, {"agent_id": "general", "brief": "City?", "required_tools": []}],
                       checkpoint_ref={"lease": parent["lease"]}, interrupt_id="interrupt")
        a, b = store.claim(), store.claim()
        store.model_call(a, "receipt-a", "glm-5.4", 2, 3)
        store.finish(a, "waiting", "Which repo?", question_options=["Flask"])
        store.finish(b, "waiting", "Which city?")
        detail = store.thread(owner, root["thread_id"])
        assert [x["status"] for x in detail["children"]] == ["waiting", "waiting"]
        first, second = detail["children"]
        assert first["question_text"] == "Which repo?" and first["question_options"] == ["Flask"]
        assert second["question_text"] == "Which city?" and second["question_id"] != first["question_id"]
        assert detail["usage"]["model_calls"] == 1 and detail["own_usage"]["model_calls"] == 0
        assert len(store.tasks(owner)) == 1 and store.tasks(owner)[0]["usage"] == detail["usage"]
        assert store.tasks(member) == [] and store.workspace_usage(member).model_calls == 0
        child_url = "/api/threads/" + first["thread_id"]
        payload = {"request_id": "choice", "question_id": first["question_id"], "text": "Flask"}
        assert api.get(child_url).status_code == 404
        assert api.post(child_url + "/messages", json=payload).status_code == 404
        store.invite(owner, root["thread_id"], "member")
        assert store.workspace_usage(member).model_calls == 1
        revision = store.session_revisions(sessions)
        api.post("/api/login", json={"username": "member", "password": "testing"})
        assert api.get(child_url).json()["parent_thread_id"] == root["thread_id"]
        assert api.post(child_url + "/messages", json=payload).is_success
        assert api.post(child_url + "/messages", json=payload).is_success
        answered = api.get(child_url).json()
        assert sum(m["text"] == "Flask" for m in answered["messages"]) == 1
        assert store.session_revisions(sessions)[sessions[0]] > revision[sessions[0]]
        parent_after_reply = store.thread(owner, root["thread_id"])
        selected, pending = parent_after_reply["children"]
        assert selected["accepted_reply"] == {
            "question_id": first["question_id"], "author_name": "member", "text": "Flask",
            "created": answered["messages"][-1]["created"], "time_source": "sent",
        }
        assert selected["preview"] is None and selected["question_text"] is None
        assert pending["question_id"] == second["question_id"] and pending["accepted_reply"] is None
        store.finish(store.claim(), "waiting", "Which branch?")
        selected = store.thread(member, root["thread_id"])["children"][0]
        assert selected["question_text"] == "Which branch?"
        assert selected["accepted_reply"]["text"] == "Flask"
        store.enqueue(owner, "main", "branch", thread=first["thread_id"], question=selected["question_id"])
        store.finish(store.claim(), "completed", "README read from main.")
        selected = store.thread(member, root["thread_id"])["children"][0]
        assert selected["preview"] == "README read from main."
        assert selected["accepted_reply"]["text"] == "main" and selected["accepted_reply"]["author_name"] == "owner"
