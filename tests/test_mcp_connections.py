import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_workspace import login

from agentos.api import create_app
from agentos.store import Settings, Store


def test_admin_discovers_and_agent_selects_workspace_tools(tmp_path, monkeypatch):
    from agentos import mcp_connections as mcp

    store = Store(Settings(tmp_path / "workspace.db", password="testing-secret"))
    store.initialize()
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())

    async def discover(endpoint, token):
        return [{"name": "read_pr", "description": "Read a PR", "inputSchema": {"type": "object"}}], None

    monkeypatch.setattr(mcp, "discover", discover)
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        registered = api.post(
            "/api/mcp/servers",
            json={"name": "QA", "url": "http://127.0.0.1:5190/mcp", "auth": "bearer"},
        )
        assert registered.status_code == 200, registered.text
        server = registered.json()["id"]
        assert api.post(f"/api/mcp/servers/{server}/refresh").status_code == 409
        assert api.put(
            f"/api/mcp/servers/{server}/credential", json={"token": "fixture-secret"}
        ).is_success
        assert api.post(f"/api/mcp/servers/{server}/refresh").is_success
        (entry,) = api.get("/api/tools").json()["definitions"]
        assert entry["server_name"] == "QA" and entry["name"] == "read_pr"
        cfg = {"name": "reader", "instructions": "Read", "tools": [entry["id"]]}
        agent = api.post("/api/agents", json=cfg).raise_for_status().json()
        old = store.enqueue({"id": "owner", "ws": "workspace"}, "Read", "old", agent=agent["id"])
        second = api.post(
            "/api/mcp/servers",
            json={"name": "QA 2", "url": "http://localhost:5190/anonymous", "auth": "anonymous"},
        ).json()["id"]
        api.post(f"/api/mcp/servers/{second}/refresh").raise_for_status()
        duplicate = next(
            r for r in api.get("/api/tools").json()["definitions"] if r["server"] == second
        )
        assert duplicate["id"] != entry["id"] and duplicate["name"] == entry["name"]
        resource = "/api/agents/" + agent["id"]
        assert api.put(resource, json=cfg | {"tools": ["missing"]}).status_code == 422
        assert api.put(resource, json=cfg | {"tools": [duplicate["id"]]}).json()["version"] == 2
        old_run = store.claim()
        assert old_run["tools"] == [entry["id"]] and old_run["task"] == old["id"]
        assert "fixture-secret" not in api.get("/api/mcp/servers").text
        assert (
            api.post(
                "/api/mcp/servers",
                json={"name": "bad", "url": "http://example.org/mcp", "auth": "anonymous"},
            ).status_code
            == 422
        )
        store.add_member("other", "test")
        api.post("/api/login", json={"username": "other", "password": "test"})
        assert api.post(f"/api/mcp/servers/{server}/refresh").status_code == 403
        assert api.get("/api/mcp/servers").json()[0]["connected"] is False


def test_save_large_tool_selection(tmp_path, monkeypatch):
    from agentos import mcp_connections as mcp

    store = Store(Settings(tmp_path / "workspace.db", password="testing-secret"))
    store.initialize()
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        server = api.post("/api/mcp/servers", json={
            "name": "Catalog", "url": "http://localhost/mcp", "auth": "anonymous",
        }).raise_for_status().json()
        mcp.replace_catalog(store, server["id"], [
            {"name": f"lookup_{i}", "inputSchema": {"type": "object"}} for i in range(46)
        ], None)
        tools = [item["id"] for item in api.get("/api/tools").json()["definitions"]]
        assert len(tools) == 46
        cfg = {"name": "Catalog Assistant", "instructions": "Help with tools.", "tools": tools}
        agent = api.post("/api/agents", json=cfg).raise_for_status().json()

        def saved():
            return next(a for a in api.get("/api/agents").json() if a["id"] == agent["id"])

        assert set(saved()["tools"]) == set(tools)
        api.put("/api/agents/" + agent["id"], json=cfg | {"tools": tools[:17]}).raise_for_status()
        updated = saved()
        assert updated["version"] == agent["version"] + 1
        assert set(updated["tools"]) == set(tools[:17])


@pytest.fixture
def provider():
    import socket
    import time
    from concurrent.futures import ThreadPoolExecutor

    import uvicorn
    from mcp_fixture import app

    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        work = pool.submit(server.run, sockets=[listener])
        try:
            while not server.started:
                if work.done():
                    work.result()
                time.sleep(0.01)
            yield "http://127.0.0.1:" + str(listener.getsockname()[1])
        finally:
            server.should_exit = True
            work.result(timeout=10)


async def test_actual_discovery_call_and_oauth_callback(provider, tmp_path, monkeypatch):
    import html
    import re
    from urllib.parse import parse_qs, urlsplit

    import httpx

    from agentos import mcp_connections as mcp

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "live.db", password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        reg = api.post(
            "/api/mcp/servers",
            json={
                "name": "OAuth demo",
                "url": provider + "/oauth",
                "auth": "oauth",
                "github": True,
                "client_id": "workspace-test",
                "callback": "http://localhost/api/mcp/callback",
            },
        )
        assert reg.is_success, reg.text
        prefix = "/api/mcp/servers/" + reg.json()["id"]
        begin = api.post(prefix + "/authorize", json={})
        assert begin.is_success, begin.text
        async with httpx.AsyncClient() as client:
            form = await client.get(begin.json()["url"])
        callback = html.unescape(re.search('href="([^"]+)', form.text)[1])
        params = {k: v[0] for k, v in parse_qs(urlsplit(callback).query).items()}
        store.add_member("other", "test")
        api.post("/api/login", json={"username": "other", "password": "test"}).raise_for_status()
        assert api.post("/api/mcp/callback", json=params).status_code == 404
        login(api)
        assert api.post("/api/mcp/callback", json=params).is_success
        assert api.get("/api/mcp/servers").json()[0]["account"] == "alice"
        assert api.post("/api/mcp/callback", json=params).status_code == 404
        refreshed = api.post(prefix + "/refresh")
        assert refreshed.is_success, refreshed.text
        assert refreshed.json() == {"tools": 4}
        entries = mcp.catalog(store, "workspace")
        item = next(e for e in entries if e["name"] == "read_pr")
        run = {"ws": "workspace", "author": "owner", "tools": [item["id"]]}
        answer = await mcp.invoke(store, run, item, {"repo": "demo/billing", "number": 17})
        assert answer[0]["text"] == "Fix checkout totals"
        server_id = item["server"]
        grant, _ = mcp.stored_grant(store, server_id, "owner")
        mcp.set_credential(store, server_id, "owner", grant | {"expires_at": 0})
        srv = mcp.server(store, "workspace", server_id)
        assert await mcp.token_for(store, srv, "owner") != grant["access_token"]
        rotated, revision = mcp.stored_grant(store, server_id, "owner")
        from agentos import mcp_oauth

        original = mcp_oauth.exchange

        async def concurrent_disconnect(*args, **kwargs):
            result = await original(*args, **kwargs)
            mcp.forget(store, server_id, "owner")
            return result

        monkeypatch.setattr(mcp_oauth, "exchange", concurrent_disconnect)
        with pytest.raises(Exception, match="mcp_connection_required"):
            await mcp_oauth.refresh(store, srv, "owner", rotated, revision)
        assert api.delete(prefix + "/credential").is_success
        with pytest.raises(Exception, match="mcp_connection_required"):
            await mcp.invoke(store, run, item, {"repo": "demo/billing", "number": 17})


@pytest.mark.parametrize(
    ("decline", "mode"), [(True, "bearer"), (False, "bearer"), (False, "oauth")]
)
async def test_authorization_wait_resumes_once_on_replacement_worker(
    provider, tmp_path, monkeypatch, decline, mode
):
    import httpx
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    store = Store(Settings(tmp_path / "jobs", password="testing-secret", native_harness=decline))
    store.initialize()
    store.add_member("teammate", "test")
    user = {"id": "owner", "ws": "workspace"}
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        reg = api.post(
            "/api/mcp/servers",
            json={
                "name": "GitHub QA",
                "url": provider + "/" + mode,
                "auth": mode,
                "client_id": "workspace-test",
                "callback": "http://localhost/api/mcp/callback",
                "github": True,
            },
        ).json()
        prefix = "/api/mcp/servers/" + reg["id"]

        async def authorize(context):
            import html
            import re
            from urllib.parse import parse_qs, urlsplit

            start = api.post(prefix + "/authorize", json=context).raise_for_status().json()
            async with httpx.AsyncClient() as client:
                consent = await client.get(start["url"])
            url = html.unescape(re.search('href="([^"]+)', consent.text)[1])
            params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            assert api.post("/api/mcp/callback", json=params).raise_for_status().json()[
                "thread"
            ] == context.get("thread", "")
            assert api.post("/api/mcp/callback", json=params).status_code == 404

        if mode == "oauth":
            await authorize({})
        else:
            api.put(prefix + "/credential", json={"token": "alice-read"}).raise_for_status()
        api.post(prefix + "/refresh").raise_for_status()
        entry = next(e for e in mcp.catalog(store, "workspace") if e["name"] == "read_pr")
        agent = store.save_agent(
            user,
            {"name": "QA Reader", "instructions": "Read PR", "model": "", "tools": [entry["id"]]},
        )
        api.delete(prefix + "/credential").raise_for_status()
        thread = store.enqueue(user, "Read PR 17", "work", agent=agent["id"])["thread_id"]
        responses = iter(
            [
                instruction(entry["id"], {"repo": "demo/billing", "number": 17}, "call-1"),
                {"content": "Done"},
            ]
        )

        async def unused(*args):
            raise AssertionError(args)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: reply(next(responses)))
        ) as http:
            assert await Worker(store, ChatModel(http), unused).once()
            detail = store.thread(user, thread)
            question = detail["question_id"]
            assert (
                detail["status"] == "waiting"
                and detail["mcp_servers"][0]["pending_question"] == question
            )
            api.post(
                f"/api/threads/{thread}/members", json={"username": "teammate"}
            ).raise_for_status()
            api.post(
                "/api/login", json={"username": "teammate", "password": "test"}
            ).raise_for_status()
            assert (
                api.post(
                    f"/api/threads/{thread}/messages",
                    json={"text": "yes", "request_id": "other", "question_id": question},
                ).status_code
                == 403
            )
            login(api)
            context = {"thread": thread, "question": question}
            if decline:
                api.post(prefix + "/view", json=context).raise_for_status()
            if mode == "oauth":
                await authorize(context)
            else:
                api.put(prefix + "/credential", json={"token": "alice-read"}).raise_for_status()
            if not decline and mode == "bearer":
                api.post(prefix + "/resume", json=context).raise_for_status()
                api.post(prefix + "/resume", json=context).raise_for_status()
            assert await Worker(store, ChatModel(http), unused).once()
            final = store.thread(user, thread)
            assert final["status"] == "completed", final["execution_log"]
            assert len(
                [
                    c
                    for c in final["calls"]
                    if c["name"] == entry["id"] and c["status"] == "completed"
                ]
            ) == (0 if decline else 1)
            if decline:
                assert [c["status"] for c in final["calls"] if c["name"] == entry["id"]] == ["failed"]
                assert any(e["kind"] == "answer_verification" and e["data"]["status"] != "passed"
                           for e in final["execution_log"][-1]["events"])


@pytest.mark.parametrize("reconnect", [False, True])
async def test_poll_approval_and_skill_share_one_thread(provider, tmp_path, monkeypatch, reconnect):
    import httpx
    from mcp_fixture import ledger
    from test_deep_worker import instruction, reply
    from test_skills import package, publish

    from agentos import mcp_connections as mcp
    from agentos.pr_actions import decide
    from agentos.pr_tracking import GitHubPoller, save_sync_token, track
    from agentos.runtime import ChatModel, Worker

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", provider)
    store = Store(Settings(tmp_path / "integration", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    store.add_member("teammate", "test")
    _, bob = store.login("teammate", "test", None)
    async with httpx.AsyncClient(base_url=provider) as http:
        await http.post("/reset")
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            login(api)
            release = publish(api, package())
            srv = api.post(
                "/api/mcp/servers",
                json={
                    "name": "Test GitHub",
                    "url": provider + "/bearer",
                    "github": True,
                    "auth": "bearer",
                },
            ).json()["id"]
            url = "/api/mcp/servers/" + srv
            api.put(url + "/credential", json={"token": "alice-read"}).raise_for_status()
            api.post(url + "/refresh").raise_for_status()
            diff = next(t for t in mcp.catalog(store, "workspace") if t["name"] == "read_diff")
            tool_id = diff["id"]
            agent = api.post(
                "/api/agents",
                json={
                    "name": "Reviewer",
                    "instructions": "Review the diff using the selected skill.",
                    "tools": [tool_id],
                    "skill_ids": [release["id"]],
                },
            ).json()
            thread = store.enqueue(owner, "Track PR 17", "a", agent=agent["id"])["thread_id"]
            run = store.claim()
            save_sync_token(store, owner, "alice-sync")
            track(store, run, "https://github.com/demo/billing/pull/17")
            store.finish(run, "completed", "Tracking")
            store.invite(owner, thread, "teammate")
            await http.post(
                "/fixture/change",
                data={"op": "comment", "number": 17, "who": "sam", "text": "@Agent review it"},
            )
            await GitHubPoller(store, http).once()
            (item,) = store.thread(owner, thread)["pr_actions"]
            assert item["state"] == "pending" and store.claim() is None
            mcp.set_credential(store, srv, bob["id"], {"access_token": "bob-read"})
            with pytest.raises(Exception, match="mcp_access_denied"):
                await mcp.invoke(
                    store,
                    {"ws": "workspace", "author": bob["id"], "tools": [tool_id]},
                    diff,
                    {"repo": "demo/billing", "number": 17},
                )
            await http.post("/fixture/change", data={"op": "allow", "number": 17, "who": "bob"})
            decide(store, bob, item["message"], "approve", "thread")
            responses = iter(
                [
                    instruction("read_skill", {"name": "demo-brief"}, "procedure"),
                    instruction("ask_user", {"text": "Which file should I review?"}, "clarify"),
                    instruction(tool_id, {"repo": "demo/billing", "number": 17}, "diff"),
                    {"content": "Reviewed in thread."},
                ]
            )

            async def unavailable(*args):
                raise AssertionError(args)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: reply(next(responses)))
            ) as model:
                assert await Worker(store, ChatModel(model), unavailable).once()
                question = store.thread(owner, thread)["question_id"]
                assert question
                if reconnect:
                    mcp.forget(store, srv, bob["id"])
                store.enqueue(owner, "Review the README.", "clarification", thread=thread, question=question)
                ledger.clear()
                assert await Worker(store, ChatModel(model), unavailable).once()
                if reconnect:
                    waiting = store.thread(bob, thread)
                    assert waiting["status"] == "waiting"
                    assert waiting["mcp_servers"][0]["pending_question"] == waiting["question_id"]
                    assert store.thread(owner, thread)["mcp_servers"][0]["pending_question"] is None
                    assert not any(e.get("tool") == "read_diff" for e in ledger)
                    # A workspace upgraded during consent may still name the clarifying member.
                    with store.connection(True) as db:
                        db.execute("UPDATE mcp_waits SET member=? WHERE question=?", (owner["id"], waiting["question_id"]))
                    store.initialize()
                    assert store.thread(bob, thread)["mcp_servers"][0]["pending_question"] == waiting["question_id"]
                    api.post("/api/login", json={"username": "teammate", "password": "test"}).raise_for_status()
                    api.put(url + "/credential", json={"token": "bob-read"}).raise_for_status()
                    api.post(url + "/resume", json={"thread": thread, "question": waiting["question_id"]}).raise_for_status()
                    assert await Worker(store, ChatModel(model), unavailable).once()
            assert [e["user"] for e in ledger if e.get("tool") == "read_diff"] == ["bob"]
            detail = store.thread(owner, thread)
            clarification = next(m for m in detail["messages"] if m["text"] == "Review the README.")
            assert clarification["author_id"] == owner["id"]
            assert (
                detail["status"] == "completed"
                and detail["pr_actions"][0]["approver"] == "teammate"
                and detail["pr_actions"][0]["destination"] == "thread"
            )
            assert [(c["name"], c["status"]) for c in detail["calls"]] == [
                ("read_skill", "completed"),
                (tool_id, "completed"),
            ]
            assert (
                detail["calls"][-1]["server_name"] == "Test GitHub"
                and detail["pr_tracking"][0]["sync_owner"] == "owner"
            )
            assert "bob-read" not in str(detail)
        await http.post("/reset")


async def test_delegated_read_uses_the_member_who_requested_it(provider, tmp_path, monkeypatch):
    import httpx
    from test_delegation_queue import dispatch

    from agentos import mcp_connections as mcp

    store = Store(Settings(tmp_path / "delegated", password="testing-secret"))
    store.initialize()
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    owner = {"id": "owner", "ws": "workspace"}
    store.add_member("bob", "test")
    _, bob = store.login("bob", "test", None)
    async with httpx.AsyncClient(base_url=provider) as http:
        await http.post("/reset")
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        server_id = api.post(
            "/api/mcp/servers",
            json={"name": "GitHub", "url": provider + "/bearer", "auth": "bearer", "github": True},
        ).json()["id"]
        mcp.set_credential(store, server_id, "owner", {"access_token": "alice-read"})
        mcp.set_credential(store, server_id, bob["id"], {"access_token": "bob-read"})
        api.post("/api/mcp/servers/" + server_id + "/refresh").raise_for_status()
        read = next(item for item in mcp.catalog(store, "workspace") if item["name"] == "read_pr")
        cfg = {"name": "Reader", "instructions": "Read a PR", "tools": [read["id"]], "model": ""}
        child = store.save_agent(owner, cfg)
        parent = store.save_agent(
            owner, cfg | {"name": "Project", "tools": [], "delegate_ids": [child["id"]]}
        )
        thread = store.enqueue(owner, "Start the project", "p", agent=parent["id"])["thread_id"]
        store.finish(store.claim(), "completed", "Ready")
        store.invite(owner, thread, "bob")
        args = {"repo": "demo/billing", "number": 17}
        for user in (bob, owner):
            store.enqueue(user, "Delegate PR 17", "delegate-" + user["id"], thread=thread)
            root = store.claim()
            with pytest.raises(Exception, match="invalid_tool"):
                await mcp.invoke(store, root, read, args)
            assert dispatch(store, root, [{"agent_id": child["id"], "brief": "Read PR 17", "required_tools": [read["id"]]}])
            work = store.claim()
            assert work["author"] == user["id"] and work["agent_id"] == child["id"]
            if user == bob:
                with pytest.raises(Exception, match="mcp_access_denied"):
                    await mcp.invoke(store, work, read, args)
                store.finish(work, "failed", "Repository access denied")
            else:
                assert (await mcp.invoke(store, work, read, args))[0][
                    "text"
                ] == "Fix checkout totals"
                store.finish(work, "completed", "Fix checkout totals")
            store.finish(store.claim(), "completed", "Reported")


async def test_two_track_schedules_takeover_and_external_publication(
    provider, tmp_path, monkeypatch
):
    import asyncio
    import time

    import httpx
    import mcp_fixture

    from agentos import mcp_connections as mcp
    from agentos.pr_actions import decide, takeover
    from agentos.pr_tracking import GitHubPoller, save_sync_token, track
    from agentos.store import Problem

    clock = tmp_path / "clock"
    clock.write_text(str(time.time()))
    monkeypatch.setattr(mcp_fixture, "clock_path", clock)
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_CLOCK", str(clock))
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", provider)
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(tmp_path / "tracking", password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    peers = []
    for name in ("bob", "sam"):
        store.add_member(name, "test")
        peers.append(store.login(name, "test", None)[1])
    async with httpx.AsyncClient(base_url=provider) as http:
        await http.post("/reset")

        async def change(op, who="alice", **other):
            response = await http.post(
                "/fixture/change", data={"op": op, "who": who, "number": 17} | other
            )
            assert response.status_code == 303

        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            login(api)
            key = api.post(
                "/api/mcp/servers",
                json={"name": "GH", "url": provider + "/bearer", "auth": "bearer", "github": True},
            ).json()["id"]
            mcp.set_credential(store, key, "owner", {"access_token": "alice-read"})
            api.post("/api/mcp/servers/" + key + "/refresh").raise_for_status()
            write = next(t for t in mcp.catalog(store, "workspace") if t["name"] == "post_comment")
            agent = store.save_agent(
                owner,
                {
                    "name": "Review",
                    "instructions": "Review PRs",
                    "tools": [write["id"]],
                    "model": "",
                },
            )
        threads = []
        save_sync_token(store, owner, "alice-sync")
        for n in (17, 18):
            thread = store.enqueue(owner, "Track a PR", str(n), agent=agent["id"])["thread_id"]
            threads.append(thread)
            work = store.claim()
            track(store, work, f"https://github.com/demo/billing/pull/{n}", 10 if n == 18 else None)
            store.finish(work, "completed", "Tracking")
        poll = GitHubPoller(store, http)
        assert await poll.once() and await poll.once() and not await poll.once()
        for peer in peers:
            store.invite(owner, threads[0], peer["username"])
            save_sync_token(store, peer, peer["username"] + "-sync")
            mcp.set_credential(
                store, key, peer["id"], {"access_token": peer["username"] + "-write"}
            )
        await change("advance", seconds=59)
        assert not await poll.once()
        await change("deny")
        await change("advance", seconds=1)
        assert await poll.once()
        (paused,) = store.thread(owner, threads[0])["pr_tracking"]
        assert paused["pause"] == "sync_access_required"
        await change("comment", text="@Agent post a review", who="sam")
        with pytest.raises(Problem, match="sync_access_required"):
            await takeover(store, peers[0], paused["id"], http)
        for peer in peers:
            await change("allow", who=peer["username"])
            await change("write", who=peer["username"])
        outcomes = await asyncio.gather(
            *(takeover(store, p, paused["id"], http) for p in peers), return_exceptions=True
        )
        assert sum(isinstance(value, dict) for value in outcomes) == 1
        assert await GitHubPoller(store, http).once() and not await poll.once()
        actions = store.thread(owner, threads[0])["pr_actions"]
        assert len(actions) == 1 and actions[0]["state"] == "pending"
        assert store.thread(owner, threads[1])["pr_tracking"][0]["sync_owner"] == "owner"
        decisions = await asyncio.gather(
            *(
                asyncio.to_thread(decide, store, p, actions[0]["message"], "approve", "pr")
                for p in peers
            ),
            return_exceptions=True,
        )
        assert sum(isinstance(value, dict) for value in decisions) == 1
        run = store.claim()
        args = {"repo": "demo/billing", "number": 17, "body": "Review published"}
        await mcp.invoke(store, run, write, args)
        with pytest.raises(Problem, match="action_already_handled"):
            await mcp.invoke(store, run, write, args)
        assert [x["body"].split("\n\n<!--")[0] for x in mcp_fixture.comments[17]].count("Review published") == 1
        assert mcp_fixture.comments[17][-1]["user"]["login"] == next(
            p["username"] for p in peers if p["id"] == run["author"]
        )
        store.finish(run, "completed", "Published")
        await change("comment", text="@Agent post another review", who="sam")
        await change("advance", seconds=60)
        assert await poll.once()
        activity = store.thread(owner, threads[0])["pr_actions"]
        ordinary = next(a for a in activity if a["state"] == "available")
        decide(store, owner, ordinary["message"], "refer", "thread")
        decide(store, owner, ordinary["message"], "ignore", "thread")
        denied = next(a for a in activity if a["state"] == "pending")
        decide(store, owner, denied["message"], "approve", "pr")
        with pytest.raises(Problem, match="mcp_access_denied"):
            await mcp.invoke(store, store.claim(), write, args)
        assert [x["body"].split("\n\n<!--")[0] for x in mcp_fixture.comments[17]].count("Review published") == 1
        await http.post("/reset")


async def test_selected_remote_guidance_and_merge_receipts(provider, tmp_path, monkeypatch):
    import json

    import httpx
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(tmp_path / "scoped.db", password="testing-secret"))
    store.initialize()
    owner = {"ws": "workspace", "id": "owner"}
    async with httpx.AsyncClient(base_url=provider) as http:
        await http.post("/reset")
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            login(api)
            for endpoint in ("east", "west", "bearer"):
                github = endpoint == "bearer"
                server = api.post("/api/mcp/servers", json={
                    "name": endpoint, "url": provider + "/" + endpoint,
                    "auth": "bearer" if github else "anonymous", "github": github,
                }).raise_for_status().json()["id"]
                if github:
                    mcp.set_credential(store, server, "owner", {"access_token": "alice-read"})
                api.post(f"/api/mcp/servers/{server}/refresh").raise_for_status()
        catalog = mcp.catalog(store, "workspace")
        tools = {r["name"]: r["id"] for r in catalog if r["server"] == server}
        east = next(r for r in catalog if r["server_name"] == "east")
        cfg = {"name": "Operator", "instructions": "Handle the requested operation.",
               "model": "", "tools": [east["id"], tools["read_diff"], tools["merge_pull_request"]]}
        agent = store.save_agent(owner, cfg)
        target = {"repo": "demo/billing", "number": 17}
        run_id = 0

        async def turn(text, model_responses):
            nonlocal run_id
            run_id += 1
            thread = store.enqueue(owner, text, str(run_id), agent=agent["id"])["thread_id"]
            responses = iter(model_responses)
            requests = []
            def respond(request):
                requests.append(json.loads(request.content))
                return reply(next(responses))
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                assert await Worker(store, ChatModel(client), None).once()
            return requests[0], store.thread(owner, thread)

        payload, review = await turn("Review in thread", [
            instruction(tools["read_diff"], target, "read"), {"content": "Reviewed in thread."}])
        assert [call["remote_name"] for call in review["calls"]] == ["read_diff"]
        definitions = {t["function"]["name"]: t["function"]["description"] for t in payload["tools"]}
        assert "prefix E-" in definitions[east["id"]]
        assert "prefix W-" not in str(payload)
        _, denied = await turn("Merge PR 17", [instruction(tools["merge_pull_request"], target, "denied")])
        assert denied["calls"][0]["status"] == "failed"
        assert denied["messages"][-1]["text"] == "mcp_access_denied"
        await http.post("/fixture/change", data={"op": "write", "who": "alice", "number": 17})
        mcp.set_credential(store, server, "owner", {"access_token": "alice-write"})
        _, done = await turn("Merge PR 17", [
            instruction(tools["merge_pull_request"], target, "merged"), {"content": "Merged PR 17."}])
        assert done["calls"][0]["status"] == "completed" and "Merged" in str(done["calls"][0]["result"])
        state = await http.get("/repos/demo/billing/pulls/17", headers={"Authorization": "Bearer alice-read"})
        assert state.json()["merged"]
        store.save_agent(owner, cfg | {"tools": [tools["read_diff"]]}, agent["id"])
        payload, unavailable = await turn("Merge PR 17", [{"content": "Merge tool unavailable."}])
        assert tools["merge_pull_request"] not in str(payload["tools"]) and not unavailable["calls"]
        # An old version can retain a selection that has disappeared from discovery.
        # Its server should no longer contribute tool definitions on a subsequent run.
        store.save_agent(owner, cfg, agent["id"])
        mcp.replace_catalog(store, east["server"], [], "No longer selected")
        payload, _ = await turn("List available tools", [{"content": "Ready."}])
        assert east["id"] not in str(payload["tools"])
        assert "No longer selected" not in str(payload)
        await http.post("/reset")


async def test_provider_schema_arguments_and_result_pass_through(tmp_path, monkeypatch):
    import json
    from contextlib import asynccontextmanager

    from mcp.types import CallToolResult, TextContent

    from agentos import mcp_connections as mcp

    store = Store(Settings(tmp_path / "scope.db", password="testing-secret"))
    store.initialize()
    with store.connection(True) as db:
        db.execute("INSERT INTO mcp_servers(id,ws,name,url,auth,github) VALUES "
                   "('gh','workspace','GitHub','http://localhost/mcp','anonymous',1)")
    mcp.replace_catalog(store, "gh", [
        {"name": "pull_request_read", "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object", "properties": {}}}
    ])
    entry, = mcp.catalog(store, "workspace")
    assert "review_directories" not in entry["parameters"]["properties"]
    called = []
    files = [{"filename": "src2/x.py", "patch": "OUTSIDE"},
             {"filename": "src/x.py", "patch": "first\nsecond"},
             {"filename": "tests/x.py", "patch": "TEST_PATCH"},
             {"filename": "src/img.bin"}]

    class Client:
        async def call_tool(self, name, args):
            called.append((name, args))
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(files))])

    @asynccontextmanager
    async def session(url, token):
        yield Client(), None

    monkeypatch.setattr(mcp, "session", session)
    run = {"tools": [entry["id"]], "ws": "workspace", "author": "owner"}
    args = {"method": "get_diff", "review_directories": ["src/"], "perPage": 4}
    result = await mcp.invoke(store, run, entry, args)
    assert called == [("pull_request_read", args)]
    assert json.loads(result[0]["text"]) == files
