from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Settings, Store


def test_owner_invites_member_to_one_existing_thread(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="owner-test"))
    store.initialize()
    app = create_app(store)
    headers = {"X-Workspace-Request": "1"}
    with TestClient(app, headers=headers) as owner, TestClient(app, headers=headers) as member:
        owner.post("/api/login", json={"username": "owner", "password": "owner-test"})
        created = owner.post(
            "/api/tasks",
            json={"text": "Shared question", "request_id": "one", "agent_id": "general"},
        ).json()
        thread = f"/api/threads/{created['thread_id']}"
        invite = thread + "/members"
        assert member.post(invite, json={"username": "colleague"}).status_code == 401
        store.add_member("colleague", "member-test")
        member.post("/api/login", json={"username": "colleague", "password": "member-test"})
        assert member.get(thread).status_code == 404
        assert owner.get(thread).json()["members"] == [{"id": "owner", "username": "owner"}]
        assert "members" not in owner.get("/api/tasks").json()[0]
        assert owner.post(invite, json={"username": "missing"}).json() == {
            "error": "member_not_found"
        }
        assert owner.post(invite, json={"username": "colleague"}).json() == {"ok": True}
        store.add_member("alice", "alice-test")
        assert owner.post(invite, json={"username": "alice"}).is_success
        assert owner.post(invite, json={"username": "colleague"}).is_success
        detail = member.get(thread).json()
        assert detail["can_invite"] is False
        members = detail["members"]
        assert [m["username"] for m in members] == ["owner", "alice", "colleague"]
        assert all(set(m) == {"id", "username"} for m in members)
        assert members[0]["id"] == detail["owner"]
        assert members[-1]["id"] == member.get("/api/me").json()["id"]
        assert owner.get(thread).json()["members"] == members
        assert member.post(invite, json={"username": "owner"}).status_code == 403
        response = member.post(thread + "/messages", json={"text": "Here", "request_id": "reply"})
        assert response.is_success
        history = owner.get(thread).json()["messages"]
        assert [(m["text"], m["author_name"]) for m in history] == [
            ("Shared question", "owner"),
            ("Here", "colleague"),
        ]

        published = member.post(
            "/api/tasks",
            json={"text": "Another task", "request_id": "another", "agent_id": "general"},
        ).json()
        other = f"/api/threads/{published['thread_id']}"
        assert owner.get(other).status_code == 404
        assert member.post(other + "/members", json={"username": "owner"}).is_success
        assert owner.get(other).json()["creator_name"] == "colleague"
        assert owner.post(
            other + "/messages", json={"text": "On it", "request_id": "yes"}
        ).is_success
        assert member.get(other).json()["messages"][-1]["author_name"] == "owner"
