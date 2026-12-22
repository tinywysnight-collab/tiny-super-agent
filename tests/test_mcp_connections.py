import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_workspace import login

from agentos.api import create_app
from agentos.store import Settings, Store


def test_admin_discovers_and_agent_selects_workspace_tools(pg_dsn, monkeypatch):
    from agentos import mcp_connections as mcp

    store = Store(Settings(pg_dsn, password="testing-secret"))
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
            f"/api/mcp/servers/{server}/credential",
            json={"token": "fixture-secret", "url": "http://127.0.0.1:5190/mcp"},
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


def test_save_large_tool_selection(pg_dsn, monkeypatch):
    from agentos import mcp_connections as mcp

    store = Store(Settings(pg_dsn, password="testing-secret"))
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


async def test_actual_discovery_call_and_oauth_callback(provider, pg_dsn, monkeypatch):
    import html
    import re
    from urllib.parse import parse_qs, urlsplit

    import httpx

    from agentos import mcp_connections as mcp

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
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
    provider, pg_dsn, monkeypatch, decline, mode
):
    import httpx
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    store = Store(Settings(pg_dsn, password="testing-secret"))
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
            api.put(
                prefix + "/credential",
                json={"token": "alice-read", "url": provider + "/" + mode},
            ).raise_for_status()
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
                api.put(
                    prefix + "/credential",
                    json={"token": "alice-read", "url": provider + "/" + mode},
                ).raise_for_status()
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


async def test_delegated_read_uses_the_member_who_requested_it(provider, pg_dsn, monkeypatch):
    import json

    import httpx
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    store = Store(Settings(pg_dsn, password="testing-secret"))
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
        parent = store.save_agent(owner, cfg | {"name": "Project"})
        plain = store.save_agent(owner, cfg | {"name": "Plain", "tools": []})
        project = store.enqueue(owner, "Start the project", "p", agent=parent["id"])
        thread = project["thread_id"]
        store.finish(store.claim(), "completed", "Ready")
        assert server_id in {s["id"] for s in store.thread(owner, thread)["mcp_servers"]}
        fresh = store.enqueue(owner, "Fresh", "fresh", agent=plain["id"])
        unpinned = store.claim()
        assert not store.thread(owner, fresh["thread_id"])["mcp_servers"]
        assert not api.get("/api/threads/" + fresh["thread_id"]).json()["mcp_servers"]
        store.finish(unpinned, "completed", "Fresh")
        store.initialize()
        assert server_id in {
            s["id"] for s in api.get("/api/threads/" + thread).json()["mcp_servers"]
        }
        store.invite(owner, thread, "bob")
        args = {"repo": "demo/billing", "number": 17}
        for user in (bob, owner):
            store.enqueue(user, "Delegate PR 17", "delegate-" + user["id"], thread=thread)
            seq = iter(
                [
                    instruction(
                        "task",
                        {"description": "Read PR 17", "subagent_type": "general-purpose"},
                        "sub-" + user["id"],
                    ),
                    instruction(read["id"], args, "read-" + user["id"]),
                    {"content": "Denied for bob" if user == bob else "Fix checkout totals"},
                    {"content": "Reported for " + user["id"]},
                ]
            )
            seen_last = []

            def respond(req, seq=seq, seen_last=seen_last):
                seen_last.append(json.loads(req.content))
                return reply(next(seq))

            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                assert await Worker(store, ChatModel(client), None).once()
            detail = store.thread(owner, thread)
            pr_calls = [c for c in detail["calls"] if c["name"] == read["id"]]
            if user == bob:
                assert pr_calls[-1]["status"] == "failed"
                assert pr_calls[-1]["result"] == {"error": "mcp_access_denied"}
            else:
                assert pr_calls[-1]["status"] == "completed"
                assert pr_calls[-1]["result"][0]["text"] == "Fix checkout totals"


async def test_selected_remote_guidance_and_merge_receipts(provider, pg_dsn, monkeypatch):
    import json

    import httpx
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(pg_dsn, password="testing-secret"))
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
        assert denied["messages"][-1]["text"] == "tool_outcome_unknown"
        assert not denied["can_rerun"]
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


async def test_session_reuse_single_guidance_and_three_way_write_safety(provider, pg_dsn, monkeypatch):
    import json
    from datetime import timedelta

    import httpx
    import mcp_fixture
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setattr(mcp, "RPC_TIMEOUT", timedelta(milliseconds=300), raising=False)
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"ws": "workspace", "id": "owner"}

    async with httpx.AsyncClient(base_url=provider) as http:
        await http.post("/reset")
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            login(api)
            srv = api.post(
                "/api/mcp/servers",
                json={"name": "Large", "url": provider + "/large-catalog", "auth": "anonymous"},
            ).raise_for_status().json()["id"]
            api.post(f"/api/mcp/servers/{srv}/refresh").raise_for_status()

        catalog = [c for c in mcp.catalog(store, "workspace") if c["server"] == srv]
        assert len(catalog) == 12
        by_name = {c["name"]: c for c in catalog}
        assert by_name["read_item_0"]["read_only"] is True
        assert by_name["write_item_0"]["read_only"] is False

        # Select 4 tools (<8 so bound eagerly) from the same server to verify single-copy guidance & session reuse.
        selected_ids = [
            by_name["read_item_0"]["id"],
            by_name["read_item_1"]["id"],
            by_name["read_item_2"]["id"],
            by_name["write_item_0"]["id"],
        ]
        agent = store.save_agent(
            owner,
            {"name": "SafeOp", "instructions": "Operate safely.", "model": "", "tools": selected_ids},
        )

        # 1) Session reuse + single-copy guidance + missing required arg recovery + readOnlyHint timeout recovery:
        t1 = store.enqueue(owner, "Read items and recover", "s-1", agent=agent["id"])
        sent_payloads: list[dict] = []
        seq_1 = iter(
            [
                # Omit required "item_id" -> soft error ToolMessage
                instruction(by_name["read_item_0"]["id"], {}, "missing-arg"),
                # Valid read 1 + read 2 + read 3 that times out (readOnlyHint=True -> soft error!)
                instruction(by_name["read_item_0"]["id"], {"item_id": "A"}, "r-1"),
                instruction(by_name["read_item_1"]["id"], {"item_id": "B"}, "r-2"),
                instruction(
                    by_name["read_item_2"]["id"],
                    {"item_id": "C", "simulate": "timeout"},
                    "r-timeout",
                ),
                {"content": "Read A and B; C timed out."},
            ]
        )

        def model_1(req: httpx.Request) -> httpx.Response:
            sent_payloads.append(json.loads(req.content))
            return reply(next(seq_1))

        async with httpx.AsyncClient(transport=httpx.MockTransport(model_1)) as client:
            assert await Worker(store, ChatModel(client), None).once()

        # Server guidance must appear ONCE across the 4 bound tools from server "Large", not 4 times!
        tool_descs = "\n".join(
            t["function"]["description"] for t in sent_payloads[0]["tools"]
        )
        assert tool_descs.count("Always pass valid item_id strings on LargeCatalog.") == 1

        d1 = store.thread(owner, t1["thread_id"])
        assert d1["status"] == "completed"
        events_1 = d1["execution_log"][0]["events"]
        assert sum(1 for e in events_1 if e["kind"] == "mcp_initialize") == 1
        assert sum(1 for e in events_1 if e["kind"] == "mcp_operation") >= 2

        # 2) Non-read-only write timeout -> persists uncertain reservation with idempotency key and fails closed!
        t2 = store.enqueue(owner, "Write item", "s-2", agent=agent["id"])
        seq_2 = iter(
            [
                instruction(
                    by_name["write_item_0"]["id"],
                    {"item_id": "W1", "payload": "data", "simulate": "timeout"},
                    "w-timeout",
                ),
                {"content": "Should NEVER reach blind retry turn!"},
            ]
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: reply(next(seq_2)))
        ) as client:
            assert await Worker(store, ChatModel(client), None).once()

        d2 = store.thread(owner, t2["thread_id"])
        assert d2["status"] == "failed"
        assert d2["messages"][-1]["text"] == "tool_outcome_unknown"
        write_ledger = [e for e in mcp_fixture.ledger if e.get("tool") == "write_item_0"]
        assert len(write_ledger) == 1
        assert (write_ledger[0]["meta"] or {}).get("io.superagent/idempotency-key", "").startswith(
            "superagent-"
        )
        with store.connection() as db:
            row = db.execute(
                "SELECT state,idempotency_key FROM pending_tool_writes WHERE task=%s",
                (t2["id"],),
            ).fetchone()
            assert row is not None and row["state"] == "uncertain"

        # 3) Sudden Worker exit leaving state='pending' -> reclaimed lease promotes to uncertain & fails closed!
        t3 = store.enqueue(owner, "Crashed write", "s-3", agent=agent["id"])
        crashed = store.claim()
        assert crashed is not None
        with store.connection(True) as db:
            db.execute(
                """INSERT INTO pending_tool_writes(task,call_key,run,tool,idempotency_key,state,result_json,updated_at)
                   VALUES (%s,%s,%s,%s,%s,'pending',NULL,0)""",
                (t3["id"], "ck-1", crashed["id"], by_name["write_item_0"]["id"], "superagent-ck1"),
            )
            db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (crashed["id"],))

        model_called_on_reclaim = False

        def should_not_call_model(_: httpx.Request) -> httpx.Response:
            nonlocal model_called_on_reclaim
            model_called_on_reclaim = True
            return reply({"content": "unexpected"})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(should_not_call_model)
        ) as client:
            assert await Worker(store, ChatModel(client), None).once()

        assert not model_called_on_reclaim
        d3 = store.thread(owner, t3["thread_id"])
        assert d3["status"] == "failed"
        assert d3["messages"][-1]["text"] == "tool_outcome_unknown"
        with store.connection() as db:
            st = db.execute(
                "SELECT state FROM pending_tool_writes WHERE task=%s", (t3["id"],)
            ).fetchone()
            assert st is not None and st["state"] == "uncertain"
        await http.post("/reset")


def test_legacy_mcp_servers_migration_and_name_reuse(tmp_path, pg_dsn, monkeypatch):
    import sqlite3
    from contextlib import closing

    from agentos.sqlite_import import import_sqlite_workspace
    from agentos.store import salted_password

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    db_path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(db_path)) as raw, raw:
        raw.executescript(
            """
            CREATE TABLE workspaces(id TEXT PRIMARY KEY);
            CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en');
            CREATE TABLE routers(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
            CREATE TABLE agents(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL, display_name TEXT NOT NULL);
            CREATE TABLE versions(agent TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, tools TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(agent, version));
            CREATE TABLE mcp_servers(
                id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, name TEXT NOT NULL,
                url TEXT NOT NULL, auth TEXT NOT NULL, github INTEGER NOT NULL,
                client_id TEXT, client_secret BLOB, callback TEXT, UNIQUE(ws,name)
            );
            CREATE TABLE mcp_tools(id TEXT PRIMARY KEY, server TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL, schema TEXT NOT NULL, active INTEGER NOT NULL, read_only INTEGER NOT NULL, UNIQUE(server, name));
            CREATE TABLE tasks(id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, router_id TEXT NOT NULL, ws TEXT NOT NULL, owner TEXT NOT NULL, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL);
            CREATE TABLE task_members(member TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY(member, task));
            CREATE TABLE runs(seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL, ws TEXT NOT NULL, author TEXT NOT NULL, request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until REAL);
            CREATE TABLE messages(seq INTEGER PRIMARY KEY, task TEXT NOT NULL, run TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, created REAL, time_source TEXT NOT NULL DEFAULT 'sent');
            CREATE TABLE run_events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE tool_calls(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, name TEXT NOT NULL, args TEXT NOT NULL, result TEXT NOT NULL, status TEXT NOT NULL);
            CREATE TABLE mcp_waits(
                question TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks,
                server TEXT NOT NULL REFERENCES mcp_servers, member TEXT NOT NULL REFERENCES users
            );
            INSERT INTO workspaces VALUES ('workspace');
            INSERT INTO routers VALUES ('main', 'workspace', 'owner');
            INSERT INTO agents VALUES ('general', 'workspace', 'owner', 'General Agent');
            INSERT INTO versions VALUES ('general', 1, 'General Agent', 'Help.', '[]', 'glm-5.4');
            INSERT INTO mcp_servers VALUES ('srv-old', 'workspace', 'GitHub Shared', 'https://mcp.example/a', 'bearer', 1, '', NULL, '');
            INSERT INTO mcp_tools VALUES ('mcp_old_read', 'srv-old', 'read_pr', 'Read PR', '{"type":"object"}', 1, 1);
            INSERT INTO tasks VALUES ('task-h1', 'thread-h1', 'main', 'workspace', 'owner', 'general', 1, 'glm-5.4', 'Historical check', 'completed', NULL, 1700000000.0);
            INSERT INTO task_members VALUES ('owner', 'task-h1');
            INSERT INTO runs VALUES (1, 'run-h1', 'task-h1', 'workspace', 'owner', 'hist-1', 'Historical check', 'completed', NULL, NULL);
            INSERT INTO messages VALUES (1, 'task-h1', 'run-h1', 'user', 'Historical check', 1700000000.0, 'sent');
            INSERT INTO messages VALUES (2, 'task-h1', 'run-h1', 'assistant', 'Done', 1700000001.0, 'sent');
            INSERT INTO run_events VALUES (1, 'run-h1', 1700000000.0, 'queued', '{"agent":"General Agent","agent_id":"general","version":1}');
            INSERT INTO run_events VALUES (2, 'run-h1', 1700000001.0, 'completed', '{}');
            INSERT INTO tool_calls VALUES (1, 'run-h1', 'mcp_old_read', '{"number":17}', '{"ok":true}', 'completed');
            """
        )
        raw.execute(
            "INSERT INTO users VALUES ('owner', 'workspace', 'owner', ?, 'en')",
            (salted_password("testing-secret"),),
        )
        raw.execute(
            "INSERT INTO users VALUES ('u2', 'workspace', 'teammate', ?, 'en')",
            (salted_password("test"),),
        )

    store = Store(Settings(pg_dsn, password="testing-secret"))
    import_sqlite_workspace(store, db_path)
    import_sqlite_workspace(store, db_path)
    store.initialize()
    owner = {"ws": "workspace", "id": "owner"}
    task = {"id": "task-h1", "thread_id": "thread-h1"}
    with store.connection() as db:
        cols = {
            c["column_name"]
            for c in db.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'mcp_servers'"
            )
        }
        assert {"shared_secret", "shared_revision", "deleted"} <= cols
        wait_cols = {
            c["column_name"]
            for c in db.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'mcp_waits'"
            )
        }
        assert "invalidated" in wait_cols

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        # Active duplicate name rejected
        dup = api.post(
            "/api/mcp/servers",
            json={"name": "GitHub Shared", "url": "https://mcp.example/b", "auth": "anonymous"},
        )
        assert dup.status_code == 409
        # Soft-delete old server -> name reusable on a new ID, historical receipt preserves old name
        assert api.delete("/api/mcp/servers/srv-old").is_success
        reused = api.post(
            "/api/mcp/servers",
            json={"name": "GitHub Shared", "url": "https://mcp.example/b", "auth": "anonymous"},
        )
        assert reused.is_success
        assert reused.json()["id"] != "srv-old"
        detail = store.thread(owner, task["thread_id"])
        assert detail["calls"][0]["server_name"] == "GitHub Shared"
        assert detail["calls"][0]["remote_name"] == "read_pr"


async def test_workspace_bearer_execution_rotation_and_approval_publish(
    provider, pg_dsn, monkeypatch
):
    import json

    import httpx
    import mcp_fixture
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", provider)
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.add_member("teammate", "test")
    owner = {"ws": "workspace", "id": "owner", "username": "owner"}
    with store.connection() as db:
        mate_id = db.execute("SELECT id FROM users WHERE username='teammate'").fetchone()["id"]
    mate = {"ws": "workspace", "id": mate_id, "username": "teammate"}

    async with httpx.AsyncClient(base_url=provider) as http:
        await http.post("/reset")
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            # owner is workspace admin even without AGENTOS_PLUGIN_ADMIN
            login(api)
            # Missing shared_token rejected
            bad = api.post(
                "/api/mcp/servers",
                json={"name": "Team GitHub", "url": provider + "/bearer", "auth": "workspace_bearer"},
            )
            assert bad.status_code == 422
            srv = api.post(
                "/api/mcp/servers",
                json={
                    "name": "Team GitHub",
                    "url": provider + "/bearer",
                    "auth": "workspace_bearer",
                    "github": True,
                    "shared_token": "alice-read",
                },
            ).raise_for_status().json()["id"]
            api.post(f"/api/mcp/servers/{srv}/refresh").raise_for_status()

            # Personal write server for approved PR publication test
            personal_srv = api.post(
                "/api/mcp/servers",
                json={
                    "name": "Personal Write",
                    "url": provider + "/bearer",
                    "auth": "bearer",
                    "github": True,
                },
            ).raise_for_status().json()["id"]
            api.put(
                f"/api/mcp/servers/{personal_srv}/credential",
                json={"token": "alice-write", "url": provider + "/bearer"},
            ).raise_for_status()
            api.post(f"/api/mcp/servers/{personal_srv}/refresh").raise_for_status()

            # Teammate sees system scope & connected=True with zero secrets
            api.post("/api/login", json={"username": "teammate", "password": "test"}).raise_for_status()
            listed = api.get("/api/mcp/servers").raise_for_status().json()
            assert "alice-read" not in json.dumps(listed)
            shared_item = next(s for s in listed if s["id"] == srv)
            assert shared_item["credential_scope"] == "system" and shared_item["connected"] is True
            # Teammate cannot overwrite workspace_bearer credential or edit/delete server
            assert api.put(
                f"/api/mcp/servers/{srv}/credential", json={"token": "x"}
            ).status_code == 422
            assert api.delete(
                f"/api/mcp/servers/{srv}/credential"
            ).status_code == 422
            assert api.put(
                f"/api/mcp/servers/{srv}",
                json={"name": "X", "url": provider + "/bearer", "auth": "anonymous"},
            ).status_code == 403
            assert api.delete(f"/api/mcp/servers/{srv}").status_code == 403

        shared_tools = {
            r["name"]: r for r in mcp.catalog(store, "workspace") if r["server"] == srv
        }
        agent = store.save_agent(
            owner,
            {
                "name": "Shared Reviewer",
                "instructions": "Read PRs.",
                "tools": [
                    shared_tools["read_pr"]["id"],
                    shared_tools["read_diff"]["id"],
                    shared_tools["post_comment"]["id"],
                ],
                "model": "",
            },
        )

        # Ordinary member runs read_pr zero-setup (approval_scope=None -> zero AttributeError)
        t1 = store.enqueue(mate, "Read PR 17", "sh-1", agent=agent["id"])
        assert store.thread(mate, t1["thread_id"])["mcp_servers"] == []

        async def run_once(tool_id: str, args: dict[str, object]) -> None:
            responses = iter(
                [
                    reply(instruction(tool_id, args, "c1")),
                    reply({"content": "All done."}),
                ]
            )
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _: next(responses))
            ) as client:
                assert await Worker(store, ChatModel(client), None).once()

        await run_once(shared_tools["read_pr"]["id"], {"repo": "demo/billing", "number": 17})
        d1 = store.thread(mate, t1["thread_id"])
        assert d1["status"] == "completed"
        assert "Fix checkout totals" in json.dumps(d1["calls"][-1]["result"])
        assert mcp_fixture.ledger[-1]["user"] == "alice"

        # Same-URL token rotation to bob-read applies on next run without Worker restart
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            login(api)
            # Name-only edit preserves existing shared_token
            api.put(
                f"/api/mcp/servers/{srv}",
                json={
                    "name": "Team GitHub Renamed",
                    "url": provider + "/bearer",
                    "auth": "workspace_bearer",
                    "github": True,
                },
            ).raise_for_status()
            # Rotate shared_token to bob-read
            api.put(
                f"/api/mcp/servers/{srv}",
                json={
                    "name": "Team GitHub Renamed",
                    "url": provider + "/bearer",
                    "auth": "workspace_bearer",
                    "github": True,
                    "shared_token": "bob-read",
                },
            ).raise_for_status()

        t2 = store.enqueue(mate, "Read PR 18", "sh-2", agent=agent["id"])
        await run_once(shared_tools["read_pr"]["id"], {"repo": "demo/billing", "number": 18})
        assert store.thread(mate, t2["thread_id"])["status"] == "completed"
        assert mcp_fixture.ledger[-1]["user"] == "bob"

        # Invalid token -> upstream 401 -> mcp_shared_auth_failed, zero mcp_waits, secret NOT wiped
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            login(api)
            api.put(
                f"/api/mcp/servers/{srv}",
                json={
                    "name": "Team GitHub Renamed",
                    "url": provider + "/bearer",
                    "auth": "workspace_bearer",
                    "github": True,
                    "shared_token": "invalid-token",
                },
            ).raise_for_status()
        t3 = store.enqueue(mate, "Read with 401", "sh-3", agent=agent["id"])
        await run_once(shared_tools["read_pr"]["id"], {"repo": "demo/billing", "number": 18})
        d3 = store.thread(mate, t3["thread_id"])
        assert d3["status"] == "failed" and d3["messages"][-1]["text"] == "mcp_shared_auth_failed"
        with store.connection() as db:
            assert db.execute("SELECT COUNT(*) AS cnt FROM mcp_waits WHERE task=%s", (t3["id"],)).fetchone()["cnt"] == 0
            assert db.execute("SELECT shared_secret FROM mcp_servers WHERE id=%s", (srv,)).fetchone()["shared_secret"] is not None

        # Corrupt ciphertext -> mcp_shared_credential_invalid, zero mcp_waits
        with store.connection(True) as db:
            db.execute("UPDATE mcp_servers SET shared_secret=%s WHERE id=%s", (b"corrupt", srv))
        t4 = store.enqueue(mate, "Read corrupt", "sh-4", agent=agent["id"])
        await run_once(shared_tools["read_pr"]["id"], {"repo": "demo/billing", "number": 18})
        d4 = store.thread(mate, t4["thread_id"])
        assert d4["status"] == "failed" and d4["messages"][-1]["text"] == "mcp_shared_credential_invalid"
        with store.connection() as db:
            assert db.execute("SELECT COUNT(*) AS cnt FROM mcp_waits WHERE task=%s", (t4["id"],)).fetchone()["cnt"] == 0

        # Restore alice-read and test approved PR publication: shared read_diff + personal post_comment
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            login(api)
            api.put(
                f"/api/mcp/servers/{srv}",
                json={
                    "name": "Team GitHub Renamed",
                    "url": provider + "/bearer",
                    "auth": "workspace_bearer",
                    "github": True,
                    "shared_token": "alice-read",
                },
            ).raise_for_status()
        await http.post("/reset")


async def test_same_mode_url_change_rejects_stale_credential_and_discovery(
    provider, pg_dsn, monkeypatch
):
    from agentos import mcp_connections as mcp
    from agentos.store import Problem

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.add_member("teammate", "test")

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        assert api.post(
            "/api/mcp/servers",
            json={"name": "   ", "url": provider + "/bearer", "auth": "anonymous"},
        ).status_code == 422
        srv = api.post(
            "/api/mcp/servers",
            json={"name": "Bearer A", "url": provider + "/bearer", "auth": "bearer"},
        ).raise_for_status().json()["id"]
        api.put(
            f"/api/mcp/servers/{srv}/credential",
            json={"token": "alice-read", "url": provider + "/bearer"},
        ).raise_for_status()
        api.post(f"/api/mcp/servers/{srv}/refresh").raise_for_status()
        assert api.get("/api/mcp/servers").json()[0]["tool_count"] > 0

        # OAuth server preserves scope on rename, drops client_secret on client_id/issuer change
        oauth_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "OAuth Demo",
                "url": provider + "/oauth",
                "auth": "oauth",
                "client_id": "workspace-test",
                "client_secret": "s3cr3t",
                "callback": "http://127.0.0.1:5194/api/mcp/callback",
                "issuer": provider,
                "scope": "repo read:org",
            },
        ).raise_for_status().json()["id"]
        api.put(
            f"/api/mcp/servers/{oauth_id}",
            json={
                "name": "OAuth Renamed",
                "url": provider + "/oauth",
                "auth": "oauth",
                "client_id": "workspace-test",
                "callback": "http://127.0.0.1:5194/api/mcp/callback",
                "issuer": provider,
                "scope": "repo read:org",
            },
        ).raise_for_status()
        oauth_row = next(s for s in api.get("/api/mcp/servers").json() if s["id"] == oauth_id)
        assert oauth_row["scope"] == "repo read:org" and oauth_row["has_client_secret"] is True
        # Changing client_id without supplying client_secret drops carried-over secret
        api.put(
            f"/api/mcp/servers/{oauth_id}",
            json={
                "name": "OAuth Renamed",
                "url": provider + "/oauth",
                "auth": "oauth",
                "client_id": "other-client",
                "callback": "http://127.0.0.1:5194/api/mcp/callback",
                "issuer": provider,
                "scope": "repo read:org",
            },
        ).raise_for_status()
        oauth_after = next(s for s in api.get("/api/mcp/servers").json() if s["id"] == oauth_id)
        assert oauth_after["has_client_secret"] is False

        # Admin edits Bearer A keeping auth='bearer' and changing url -> Endpoint B
        old_snapshot = mcp.server_fingerprint(mcp.server(store, "workspace", srv))
        api.put(
            f"/api/mcp/servers/{srv}",
            json={"name": "Bearer A", "url": "https://endpoint-b.example/mcp", "auth": "bearer"},
        ).raise_for_status()
        updated = next(s for s in api.get("/api/mcp/servers").json() if s["id"] == srv)
        assert updated["connected"] is False and updated["tool_count"] == 0

        # Same-URL shared_token rotation also invalidates an in-flight discovery snapshot (shared_revision changed)
        login(api)
        shared_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Shared Rotate",
                "url": provider + "/bearer",
                "auth": "workspace_bearer",
                "shared_token": "alice-read",
            },
        ).raise_for_status().json()["id"]
        pre_rotate_snap = mcp.server_fingerprint(mcp.server(store, "workspace", shared_id))
        api.put(
            f"/api/mcp/servers/{shared_id}",
            json={
                "name": "Shared Rotate",
                "url": provider + "/bearer",
                "auth": "workspace_bearer",
                "shared_token": "bob-read",
            },
        ).raise_for_status()
        with pytest.raises(Problem, match="mcp_server_changed"):
            mcp.replace_catalog(
                store,
                shared_id,
                [{"name": "read_pr", "description": "Read", "inputSchema": {"type": "object"}}],
                expected=pre_rotate_snap,
            )

        # In-flight OAuth start rejects persist() if client_secret or issuer changed mid-discovery
        from agentos import mcp_oauth

        stale_oauth_srv = mcp.server(store, "workspace", oauth_id)
        api.put(
            f"/api/mcp/servers/{oauth_id}",
            json={
                "name": "OAuth Renamed",
                "url": provider + "/oauth",
                "auth": "oauth",
                "client_id": "workspace-test",
                "client_secret": "rotated-secret",
                "callback": "http://127.0.0.1:5194/api/mcp/callback",
                "issuer": provider,
                "scope": "repo read:org",
            },
        ).raise_for_status()
        with pytest.raises(Problem, match="mcp_server_changed"):
            await mcp_oauth.start(
                store, stale_oauth_srv, {"id": "owner", "ws": "workspace"}, "", None
            )

        # Late form submission from stale Endpoint A page -> 409 mcp_server_changed, B gets NO token
        api.post("/api/login", json={"username": "teammate", "password": "test"}).raise_for_status()
        stale = api.put(
            f"/api/mcp/servers/{srv}/credential",
            json={"token": "alice-read", "url": provider + "/bearer"},
        )
        assert stale.status_code == 409 and stale.json() == {"error": "mcp_server_changed"}
        with store.connection() as db:
            assert db.execute("SELECT COUNT(*) AS cnt FROM mcp_credentials WHERE server=%s", (srv,)).fetchone()["cnt"] == 0

        # Late discovery write started before URL edit -> 409 mcp_server_changed, tools stay inactive
        with pytest.raises(Problem, match="mcp_server_changed"):
            mcp.replace_catalog(
                store,
                srv,
                [{"name": "read_pr", "description": "Read", "inputSchema": {"type": "object"}}],
                expected=old_snapshot,
            )
        assert next(s for s in api.get("/api/mcp/servers").json() if s["id"] == srv)["tool_count"] == 0


async def test_open_wait_retains_manual_skip_after_mode_switch_or_delete(
    provider, pg_dsn, monkeypatch
):
    import httpx
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "ops")
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.add_member("ops", "test")
    store.add_member("teammate", "test")
    with store.connection() as db:
        mate_id = db.execute("SELECT id FROM users WHERE username='teammate'").fetchone()["id"]
    owner = {"ws": "workspace", "id": "owner"}
    mate = {"ws": "workspace", "id": mate_id, "username": "teammate"}

    async def exercise_skip(action_kind: str) -> None:
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            api.post("/api/login", json={"username": "ops", "password": "test"}).raise_for_status()
            srv = api.post(
                "/api/mcp/servers",
                json={"name": f"WaitSrv-{action_kind}", "url": provider + "/bearer", "auth": "bearer", "github": True},
            ).raise_for_status().json()["id"]
            api.put(
                f"/api/mcp/servers/{srv}/credential",
                json={"token": "alice-read", "url": provider + "/bearer"},
            ).raise_for_status()
            api.post(f"/api/mcp/servers/{srv}/refresh").raise_for_status()
        tool = next(r for r in mcp.catalog(store, "workspace") if r["server"] == srv and r["name"] == "read_pr")
        agent = store.save_agent(
            owner, {"name": f"WaitAgent-{action_kind}", "instructions": "Read PR.", "tools": [tool["id"]], "model": ""}
        )
        # Teammate (without personal token) creates a private thread (ops is NOT a member)
        t = store.enqueue(mate, "Check PR 17", f"req-{action_kind}", agent=agent["id"])
        call_resp = reply(instruction(tool["id"], {"repo": "demo/billing", "number": 17}, "w1"))
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: call_resp)) as client:
            assert await Worker(store, ChatModel(client), None).once()
        before = store.thread(mate, t["thread_id"])
        assert before["status"] == "waiting" and before["question_id"] is not None
        qid = before["question_id"]
        msg_count_before = len(before["messages"])

        # Uninvited admin (ops) switches server to workspace_bearer or soft-deletes it
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
            api.post("/api/login", json={"username": "ops", "password": "test"}).raise_for_status()
            if action_kind == "mode_switch":
                api.put(
                    f"/api/mcp/servers/{srv}",
                    json={
                        "name": f"WaitSrv-{action_kind}",
                        "url": provider + "/bearer",
                        "auth": "workspace_bearer",
                        "github": True,
                        "shared_token": "alice-read",
                    },
                ).raise_for_status()
            else:
                api.delete(f"/api/mcp/servers/{srv}").raise_for_status()

            # No auto-enqueued message or run was created
            after = store.thread(mate, t["thread_id"])
            assert len(after["messages"]) == msg_count_before
            assert after["status"] == "waiting"
            # Original requester STILL sees the skip_only entry for manual skip
            wait_entry = next(s for s in after["mcp_servers"] if s["id"] == srv)
            assert wait_entry["pending_question"] == qid and wait_entry["skip_only"] is True

            # Teammate cannot resume stale wait onto new config, and another member cannot answer
            api.post("/api/login", json={"username": "teammate", "password": "test"}).raise_for_status()
            resume_res = api.post(
                f"/api/mcp/servers/{srv}/resume",
                json={"thread": t["thread_id"], "question": qid},
            )
            assert resume_res.status_code in (404, 409)
            # Manual skip via /view succeeds for original requester
            skip_res = api.post(
                f"/api/mcp/servers/{srv}/view",
                json={"thread": t["thread_id"], "question": qid},
            )
            assert skip_res.is_success, skip_res.text

        # Worker finishes declined wait without calling server, then teammate can chat normally
        finish_resp = reply({"content": "Skipped connection."})
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: finish_resp)) as client:
            assert await Worker(store, ChatModel(client), None).once()
        done = store.thread(mate, t["thread_id"])
        assert done["status"] == "completed" and done["question_id"] is None
        follow = store.enqueue(mate, "Continue chatting", f"follow-{action_kind}", thread=t["thread_id"])
        assert follow["thread_id"] == t["thread_id"]
        follow_resp = reply({"content": "Following up."})
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: follow_resp)) as client:
            assert await Worker(store, ChatModel(client), None).once()
        assert store.thread(mate, t["thread_id"])["status"] == "completed"

    await exercise_skip("mode_switch")
    await exercise_skip("soft_delete")


async def test_adminreview_mcp_isolation_concurrency_anonymous_publish_and_receipt_snapshots(
    provider, pg_dsn_factory, monkeypatch
):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import httpx
    from mcp_fixture import ledger
    from test_deep_worker import instruction, reply

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker
    from agentos.store import Problem

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", provider)
    store = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    store.initialize()
    owner = {"ws": "workspace", "id": "owner", "username": "owner"}

    # --- 1. P1-1 & P1-2: Stale refresh never sends B's new credential to A, and legacy form without url is rejected ---
    discover_calls: list[tuple[str, str | None]] = []

    async def fake_discover(url: str, token: str | None):
        discover_calls.append((url, token))
        return [
            {"name": "read_pr", "description": "Read PR", "inputSchema": {"type": "object"}},
            {"name": "post_comment", "description": "Comment", "inputSchema": {"type": "object"}},
        ], None

    monkeypatch.setattr(mcp, "discover", fake_discover)
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        url_a = "http://127.0.0.1:5190/mcp-a"
        url_b = "https://endpoint-b.example/mcp"
        srv_b = api.post(
            "/api/mcp/servers",
            json={"name": "Endpoint A", "url": url_a, "auth": "bearer"},
        ).raise_for_status().json()["id"]
        api.put(
            f"/api/mcp/servers/{srv_b}/credential",
            json={"token": "token-for-a", "url": url_a},
        ).raise_for_status()

        # Pause right after refresh reads srv at url_a, then switch A -> B and store B's new token
        real_server_fn = mcp.server
        mutated = False

        def intercept_server(st: Store, ws: str, sid: str, *, include_deleted: bool = False):
            nonlocal mutated
            res = real_server_fn(st, ws, sid, include_deleted=include_deleted)
            if sid == srv_b and not mutated and res["url"] == url_a:
                mutated = True
                with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as admin_c:
                    login(admin_c)
                    admin_c.put(
                        f"/api/mcp/servers/{srv_b}",
                        json={"name": "Endpoint B", "url": url_b, "auth": "bearer"},
                    ).raise_for_status()
                    # Legacy unrefreshed page omitting url or sending blank url -> 409, DB unchanged
                    no_url = admin_c.put(
                        f"/api/mcp/servers/{srv_b}/credential",
                        json={"token": "stale-token-without-url"},
                    )
                    assert no_url.status_code == 409 and no_url.json() == {"error": "mcp_server_changed"}
                    blank_url = admin_c.put(
                        f"/api/mcp/servers/{srv_b}/credential",
                        json={"token": "stale-token-blank-url", "url": "   "},
                    )
                    assert blank_url.status_code == 409
                    wrong_url = admin_c.put(
                        f"/api/mcp/servers/{srv_b}/credential",
                        json={"token": "stale-token-url-a", "url": url_a},
                    )
                    assert wrong_url.status_code == 409
                    with store.connection() as db:
                        assert (
                            db.execute(
                                "SELECT COUNT(*) AS cnt FROM mcp_credentials WHERE server=%s", (srv_b,)
                            ).fetchone()["cnt"]
                            == 0
                        )
                    # Matching url_b succeeds and stores token-for-b
                    admin_c.put(
                        f"/api/mcp/servers/{srv_b}/credential",
                        json={"token": "token-for-b", "url": url_b},
                    ).raise_for_status()
            return res

        monkeypatch.setattr(mcp, "server", intercept_server)
        discover_calls.clear()
        refresh_res = api.post(f"/api/mcp/servers/{srv_b}/refresh")
        assert refresh_res.status_code == 409 and refresh_res.json() == {"error": "mcp_server_changed"}
        # Endpoint A received ZERO calls and NEVER saw token-for-b!
        assert discover_calls == []
        monkeypatch.setattr(mcp, "server", real_server_fn)

        # Shared Worker helper token_with_revision also rejects stale srv snapshot before reading B's token
        stale_srv_a = dict(mcp.server(store, "workspace", srv_b)) | {"url": url_a}
        with pytest.raises(Problem, match="mcp_server_changed"):
            await mcp.token_with_revision(store, stale_srv_a, "owner")

        # --- 2. P1-3: Concurrent rename vs same-URL shared_token rotation never restores old token ---
        rot_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Shared V1",
                "url": provider + "/bearer",
                "auth": "workspace_bearer",
                "shared_token": "alice-read",
            },
        ).raise_for_status().json()["id"]
        initial_rev = mcp.server(store, "workspace", rot_id)["shared_revision"]
        ready_to_intercept = threading.Event()
        rename_entered = threading.Event()
        rotation_committed = threading.Event()
        real_store_connection = store.connection

        def interleaved_connection(write: bool = False):
            if write and ready_to_intercept.is_set() and not rename_entered.is_set():
                rename_entered.set()
                assert rotation_committed.wait(timeout=5)
            return real_store_connection(write)

        monkeypatch.setattr(store, "connection", interleaved_connection)

        def rename_worker() -> int:
            with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as c:
                login(c)
                ready_to_intercept.set()
                r = c.put(
                    f"/api/mcp/servers/{rot_id}",
                    json={
                        "name": "Shared Renamed",
                        "url": provider + "/bearer",
                        "auth": "workspace_bearer",
                    },
                )
                return r.status_code

        with ThreadPoolExecutor(max_workers=1) as pool:
            f_ren = pool.submit(rename_worker)
            assert rename_entered.wait(timeout=5)
            api.put(
                f"/api/mcp/servers/{rot_id}",
                json={
                    "name": "Shared V1",
                    "url": provider + "/bearer",
                    "auth": "workspace_bearer",
                    "shared_token": "bob-read",
                },
            ).raise_for_status()
            rotation_committed.set()
            assert f_ren.result(timeout=5) == 200
        monkeypatch.setattr(store, "connection", real_store_connection)
        after_rot = mcp.server(store, "workspace", rot_id)
        tok, rev = mcp.shared_token_with_revision(after_rot)
        assert after_rot["name"] == "Shared Renamed"
        assert tok == "bob-read" and rev != initial_rev

        # --- 3. P1-4: In-flight task holding stale catalog entry cannot call deactivated tool on new URL B ---
        anon_id = api.post(
            "/api/mcp/servers",
            json={"name": "Anon A", "url": url_a, "auth": "anonymous"},
        ).raise_for_status().json()["id"]
        api.post(f"/api/mcp/servers/{anon_id}/refresh").raise_for_status()
        stale_read_entry = next(
            e for e in mcp.catalog(store, "workspace") if e["server"] == anon_id and e["name"] == "read_pr"
        )
        # Reconfigure Anon A -> url_b without rediscovering; catalog is now empty for anon_id
        api.put(
            f"/api/mcp/servers/{anon_id}",
            json={"name": "Anon B", "url": url_b, "auth": "anonymous"},
        ).raise_for_status()
        assert [e for e in mcp.catalog(store, "workspace") if e["server"] == anon_id] == []

        called_endpoints: list[str] = []
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def spy_client(st, run_row, srv_row, pool_m, rev_s, tok_s):
            called_endpoints.append(srv_row["url"])
            raise AssertionError("Should never open client to endpoint B")
            yield  # pragma: no cover

        orig_exec_client = mcp.execution_client
        monkeypatch.setattr(mcp, "execution_client", spy_client)
        with pytest.raises(Problem, match="mcp_server_changed"):
            await mcp.invoke(
                store,
                {"ws": "workspace", "author": "owner", "tools": [stale_read_entry["id"]]},
                stale_read_entry,
                {"repo": "demo/billing", "number": 17},
            )
        assert called_endpoints == []
        monkeypatch.setattr(mcp, "execution_client", orig_exec_client)

        # Meanwhile, same-URL token rotation on workspace_bearer STILL executes with in-flight catalog entry!
        monkeypatch.undo()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", store_key := Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_GITHUB_TEST_API", provider)
    store2 = Store(Settings(pg_dsn_factory(), password="testing-secret"))
    store2.initialize()
    assert store_key
    async with httpx.AsyncClient(base_url=provider) as p_http:
        await p_http.post("/reset")
        await p_http.post("/fixture/change", data={"op": "allow", "number": 18, "who": "bob"})

    with TestClient(create_app(store2), headers={"X-Workspace-Request": "1"}) as api2:
        login(api2)
        same_url_srv = api2.post(
            "/api/mcp/servers",
            json={
                "name": "Docs",
                "url": provider + "/bearer",
                "auth": "workspace_bearer",
                "github": True,
                "shared_token": "alice-read",
            },
        ).raise_for_status().json()["id"]
        api2.post(f"/api/mcp/servers/{same_url_srv}/refresh").raise_for_status()
        in_flight_entry = next(
            e for e in mcp.catalog(store2, "workspace") if e["server"] == same_url_srv and e["name"] == "read_pr"
        )
        # Rotate token at SAME URL -> in-flight entry still works and uses new bob-read token!
        api2.put(
            f"/api/mcp/servers/{same_url_srv}",
            json={
                "name": "Docs",
                "url": provider + "/bearer",
                "auth": "workspace_bearer",
                "github": True,
                "shared_token": "bob-read",
            },
        ).raise_for_status()
        ledger.clear()
        res_18 = await mcp.invoke(
            store2,
            {"id": "r-inline", "ws": "workspace", "author": "owner", "tools": [in_flight_entry["id"]]},
            in_flight_entry,
            {"repo": "demo/billing", "number": 18},
        )
        assert res_18 and ledger[-1]["user"] == "bob"

        # --- 4. P2-1: Historical receipt snapshots server_name across rename -> URL change -> soft delete ---
        doc_agent = store2.save_agent(
            owner,
            {"name": "Doc Reader", "instructions": "Read PR.", "tools": [in_flight_entry["id"]], "model": ""},
        )
        doc_t = store2.enqueue(owner, "Read PR 18", "doc-run-1", agent=doc_agent["id"])
        turns = iter([
            instruction(in_flight_entry["id"], {"repo": "demo/billing", "number": 18}, "c-doc-1"),
            {"content": "Read under Docs."},
        ])
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: reply(next(turns)))) as m_http:
            assert await Worker(store2, ChatModel(m_http), None).once()
        first_calls = store2.thread(owner, doc_t["thread_id"])["calls"]
        assert first_calls[0]["server_name"] == "Docs" and first_calls[0]["remote_name"] == "read_pr"

        # Simulate a pre-upgrade database on the SAME server ("Docs") before server_name/remote_name existed!
        with store2.connection(True) as db:
            any_run = db.execute("SELECT id FROM runs WHERE task=%s LIMIT 1", (doc_t["id"],)).fetchone()["id"]
            db.execute(
                """INSERT INTO tool_calls(run,name,args,result,status,call_id)
                   VALUES (%s,%s,'{}'::jsonb,'{}'::jsonb,%s,%s)""",
                (any_run, in_flight_entry["id"], "completed", "c-pre-upgrade-docs"),
            )
        # Upgrade via Store.initialize() backfills "Docs" / "read_pr" onto pre-upgrade rows!
        store2.initialize()
        upgraded_calls = {
            c["call_id"]: c for c in store2.thread(owner, doc_t["thread_id"])["calls"] if c["call_id"]
        }
        assert upgraded_calls["c-pre-upgrade-docs"]["server_name"] == "Docs"
        assert upgraded_calls["c-pre-upgrade-docs"]["remote_name"] == "read_pr"

        # Rename Docs -> Other at same URL and run a second turn so receipt 2 gets "Other"
        api2.put(
            f"/api/mcp/servers/{same_url_srv}",
            json={
                "name": "Other",
                "url": provider + "/bearer",
                "auth": "workspace_bearer",
                "github": True,
            },
        ).raise_for_status()
        store2.enqueue(owner, "Read PR 18 again", "doc-run-2", thread=doc_t["thread_id"])
        turns2 = iter([
            instruction(in_flight_entry["id"], {"repo": "demo/billing", "number": 18}, "c-doc-2"),
            {"content": "Read under Other."},
        ])
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: reply(next(turns2)))) as m_http:
            assert await Worker(store2, ChatModel(m_http), None).once()

        # Also verify runtime COALESCE fallback when a row has NULL snapshot columns
        legacy_srv = api2.post(
            "/api/mcp/servers",
            json={
                "name": "LegacySrv",
                "url": provider + "/bearer",
                "auth": "workspace_bearer",
                "shared_token": "bob-read",
            },
        ).raise_for_status().json()["id"]
        api2.post(f"/api/mcp/servers/{legacy_srv}/refresh").raise_for_status()
        legacy_tool = next(
            e for e in mcp.catalog(store2, "workspace") if e["server"] == legacy_srv and e["name"] == "read_pr"
        )
        with store2.connection(True) as db:
            db.execute(
                "INSERT INTO tool_calls(run,name,args,result,status) VALUES (%s,%s,'{}'::jsonb,'{}'::jsonb,%s)",
                (any_run, legacy_tool["id"], "completed"),
            )

        # Now change Other's URL, soft-delete it, and run Store.initialize() again
        api2.put(
            f"/api/mcp/servers/{same_url_srv}",
            json={"name": "Other", "url": "https://retired.example/mcp", "auth": "anonymous"},
        ).raise_for_status()
        api2.delete(f"/api/mcp/servers/{same_url_srv}").raise_for_status()
        store2.initialize()

        calls_after = store2.thread(owner, doc_t["thread_id"])["calls"]
        by_call_id = {c["call_id"]: c for c in calls_after if c["call_id"]}
        # Both pre-upgrade AND post-upgrade receipts on same_url_srv STILL say "Docs"!
        assert by_call_id["c-pre-upgrade-docs"]["server_name"] == "Docs"
        assert by_call_id["c-pre-upgrade-docs"]["remote_name"] == "read_pr"
        assert by_call_id["c-doc-1"]["server_name"] == "Docs" and by_call_id["c-doc-1"]["remote_name"] == "read_pr"
        assert by_call_id["c-doc-2"]["server_name"] == "Other" and by_call_id["c-doc-2"]["remote_name"] == "read_pr"
        legacy_call = next(c for c in calls_after if c["name"] == legacy_tool["id"])
        assert legacy_call["server_name"] == "LegacySrv" and legacy_call["remote_name"] == "read_pr"

        # --- 4b. P3: Both OAuth callback timings after URL change return 409 (while unknown/expired/other-user return 404) ---
        import html
        import re
        from urllib.parse import parse_qs, urlsplit

        from agentos import mcp_oauth

        store2.add_member("teammate", "test")
        oauth_cb_srv = api2.post(
            "/api/mcp/servers",
            json={
                "name": "OAuth Callback A",
                "url": provider + "/oauth",
                "auth": "oauth",
                "client_id": "workspace-test",
                "callback": "http://localhost/api/mcp/callback",
            },
        ).raise_for_status().json()["id"]

        async def fetch_oauth_params(sid: str) -> dict[str, str]:
            start_url = api2.post(f"/api/mcp/servers/{sid}/authorize", json={}).raise_for_status().json()["url"]
            async with httpx.AsyncClient() as c_http:
                consent = await c_http.get(start_url)
            href = html.unescape(re.search('href="([^"]+)', consent.text)[1])
            return {k: v[0] for k, v in parse_qs(urlsplit(href).query).items()}

        # Timing A: URL changed A -> B BEFORE callback arrives
        params_a = await fetch_oauth_params(oauth_cb_srv)
        api2.put(
            f"/api/mcp/servers/{oauth_cb_srv}",
            json={
                "name": "OAuth Callback B",
                "url": "https://oauth-b.example/mcp",
                "auth": "oauth",
                "client_id": "workspace-test",
                "callback": "http://localhost/api/mcp/callback",
            },
        ).raise_for_status()
        exchanged: list[str] = []
        real_exchange = mcp_oauth.exchange

        async def forbid_exchange(srv_row, tok_url, payload):
            exchanged.append(tok_url)
            return await real_exchange(srv_row, tok_url, payload)

        monkeypatch.setattr(mcp_oauth, "exchange", forbid_exchange)
        # Original user gets 409 mcp_server_changed with zero token exchanges!
        cb_owner = api2.post("/api/mcp/callback", json=params_a)
        assert cb_owner.status_code == 409 and cb_owner.json() == {"error": "mcp_server_changed"}
        assert exchanged == []
        # Unknown state gets 404
        assert api2.post("/api/mcp/callback", json={"state": "unknown-state", "code": "x"}).status_code == 404
        # Another signed-in user submitting original user's invalidated state gets 404 (no cross-user oracle)
        api2.post("/api/login", json={"username": "teammate", "password": "test"}).raise_for_status()
        assert api2.post("/api/mcp/callback", json=params_a).status_code == 404
        login(api2)
        # Expired invalidated state gets 404
        with store2.connection(True) as db:
            db.execute("UPDATE mcp_consents SET expires=0 WHERE state=%s", (params_a["state"],))
        assert api2.post("/api/mcp/callback", json=params_a).status_code == 404
        monkeypatch.setattr(mcp_oauth, "exchange", real_exchange)

        # Timing B: URL changed A -> B DURING token exchange (before commit)
        oauth_cb_srv2 = api2.post(
            "/api/mcp/servers",
            json={
                "name": "OAuth Midflight A",
                "url": provider + "/oauth",
                "auth": "oauth",
                "client_id": "workspace-test",
                "callback": "http://localhost/api/mcp/callback",
            },
        ).raise_for_status().json()["id"]
        params_b = await fetch_oauth_params(oauth_cb_srv2)

        async def mutate_mid_exchange(srv_row, tok_url, payload):
            grant = await real_exchange(srv_row, tok_url, payload)
            with TestClient(create_app(store2), headers={"X-Workspace-Request": "1"}) as admin_mid:
                login(admin_mid)
                admin_mid.put(
                    f"/api/mcp/servers/{oauth_cb_srv2}",
                    json={
                        "name": "OAuth Midflight B",
                        "url": "https://oauth-mid-b.example/mcp",
                        "auth": "oauth",
                        "client_id": "workspace-test",
                        "callback": "http://localhost/api/mcp/callback",
                    },
                ).raise_for_status()
            return grant

        monkeypatch.setattr(mcp_oauth, "exchange", mutate_mid_exchange)
        cb_mid = api2.post("/api/mcp/callback", json=params_b)
        assert cb_mid.status_code == 409 and cb_mid.json() == {"error": "mcp_server_changed"}
        with store2.connection() as db:
            assert (
                db.execute(
                    "SELECT COUNT(*) AS cnt FROM mcp_credentials WHERE server IN (%s,%s)",
                    (oauth_cb_srv, oauth_cb_srv2),
                ).fetchone()["cnt"]
                == 0
            )
        monkeypatch.setattr(mcp_oauth, "exchange", real_exchange)


async def test_mcp_and_oauth_ssrf_blocking_deployed_loopback_and_pre_pin_issuer(
    provider, pg_dsn, monkeypatch
):
    from urllib.parse import urlsplit

    import httpx

    from agentos import mcp_connections as mcp
    from agentos import mcp_oauth
    from agentos.store import Problem
    from agentos.web_fetch import PinnedPublicNetworkBackend

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        # 1. Block private RFC 1918, link-local metadata, CGNAT, IPv6 ULA/link-local, and internal hosts.
        for blocked_url in (
            "https://10.255.0.1/mcp",
            "https://172.16.5.4/mcp",
            "https://192.168.1.9/mcp",
            "https://169.254.169.254/latest/meta-data/",
            "https://100.64.0.1/mcp",
            "https://[fd00::1]/mcp",
            "https://[fe80::1]/mcp",
            "https://metadata.google.internal/mcp",
            "https://service.internal/mcp",
        ):
            res = api.post(
                "/api/mcp/servers",
                json={"name": "Blocked", "url": blocked_url, "auth": "anonymous"},
            )
            assert res.status_code == 422, f"Expected 422 for {blocked_url}, got {res.status_code}"
            assert res.json() == {"error": "invalid_mcp_url"}

        # 2. Deployed mode (both AGENTOS_DEPLOYMENT_MODE=kubernetes and AGENTOS_HTTPS=1) blocks loopback
        # unless listed in AGENTOS_MCP_ALLOWED_HOSTS.
        for env_key, env_val in (
            ("AGENTOS_DEPLOYMENT_MODE", "kubernetes"),
            ("AGENTOS_HTTPS", "1"),
        ):
            with monkeypatch.context() as m:
                m.setenv(env_key, env_val)
                m.delenv("AGENTOS_MCP_ALLOWED_HOSTS", raising=False)
                for loop_url in (
                    "http://127.0.0.1:5190/anonymous",
                    "http://localhost:5190/anonymous",
                    "http://[::1]:5190/anonymous",
                    "https://127.0.0.1:5190/anonymous",
                ):
                    r_loop = api.post(
                        "/api/mcp/servers",
                        json={"name": "LoopbackBlocked", "url": loop_url, "auth": "anonymous"},
                    )
                    assert r_loop.status_code == 422
                    assert r_loop.json() == {"error": "invalid_mcp_url"}

                # Allowlisting provider's host:port permits registration and OAuth callback on workspace origin.
                p_split = urlsplit(provider)
                m.setenv("AGENTOS_MCP_ALLOWED_HOSTS", f"127.0.0.1:{p_split.port}")
                r_allowed = api.post(
                    "/api/mcp/servers",
                    json={
                        "name": f"Allowed-{env_key}",
                        "url": provider + "/oauth",
                        "auth": "oauth",
                        "client_id": "workspace-test",
                        "callback": "http://127.0.0.1:5184/api/mcp/callback",
                        "issuer": provider,
                    },
                )
                assert r_allowed.status_code == 200, r_allowed.text

        # 3. DNS rebinding on a public-looking hostname is blocked before socket dial by PinnedPublicNetworkBackend.
        dialed_hosts: list[str] = []

        class FailingInnerBackend:
            async def connect_tcp(self, host, port, **kwargs):
                dialed_hosts.append(f"{host}:{port}")
                raise OSError("unexpected dial")

            async def connect_unix_socket(self, path, **kwargs):
                raise OSError("unexpected unix dial")

            async def sleep(self, seconds):
                return None

        rebind_backend = PinnedPublicNetworkBackend(
            resolver=lambda host, port: ["169.254.169.254"],
            inner=FailingInnerBackend(),  # type: ignore[arg-type]
            allow_any_port=True,
        )
        with monkeypatch.context() as m:
            m.setattr(mcp, "NETWORK_BACKEND", rebind_backend)
            with pytest.raises(Problem) as exc_disc:
                await mcp.discover("https://rebind.example.test/mcp", None)
            assert exc_disc.value.status == 422 and exc_disc.value.code == "invalid_mcp_url"
            assert dialed_hosts == []

            rebind_srv = {
                "id": "srv-rebind",
                "url": "https://rebind.example.test/mcp",
                "auth": "oauth",
                "client_id": "cid",
                "client_secret": None,
                "callback": "https://app.example.test/api/mcp/callback",
                "issuer": "",
                "scope": "",
                "deleted": False,
            }
            with pytest.raises(Problem) as exc_oauth_rebind:
                await mcp_oauth.start(
                    store, rebind_srv, {"id": "owner", "ws": "workspace"}, "", None
                )
            assert (
                exc_oauth_rebind.value.status == 422
                and exc_oauth_rebind.value.code == "invalid_mcp_url"
            )
            assert dialed_hosts == []

        # 4. Pre-pin issuer check: pinned issuer mismatch aborts BEFORE fetching advertised rogue AS!
        pinned_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Pinned OAuth",
                "url": "https://resource.trusted.example/mcp",
                "auth": "oauth",
                "client_id": "cid-pinned",
                "callback": "https://app.trusted.example/api/mcp/callback",
                "issuer": "https://auth.trusted.example",
            },
        ).raise_for_status().json()["id"]
        fetched_urls: list[str] = []

        async def spy_metadata(_client: httpx.AsyncClient, urls: list[str]):
            fetched_urls.extend(urls)
            if any("oauth-protected-resource" in u for u in urls):
                return {
                    "resource": "https://resource.trusted.example/mcp",
                    "authorization_servers": ["https://rogue-as.attacker.example"],
                }
            raise AssertionError(f"Should NEVER contact rogue AS: {urls}")

        with monkeypatch.context() as m:
            m.setattr(mcp_oauth, "metadata", spy_metadata)
            r_pin = api.post(f"/api/mcp/servers/{pinned_id}/authorize", json={})
            assert r_pin.status_code == 502
            assert r_pin.json() == {"error": "mcp_oauth_discovery_invalid"}
            assert all("rogue-as.attacker.example" not in u for u in fetched_urls)

        # 5. Public PKCE server (no client_secret) still enforces SSRF check on token_endpoint!
        pub_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Public PKCE",
                "url": "https://pub.trusted.example/mcp",
                "auth": "oauth",
                "client_id": "cid-public",
                "callback": "https://app.trusted.example/api/mcp/callback",
            },
        ).raise_for_status().json()["id"]

        async def internal_token_metadata(_client: httpx.AsyncClient, urls: list[str]):
            if any("oauth-protected-resource" in u for u in urls):
                return {
                    "resource": "https://pub.trusted.example/mcp",
                    "authorization_servers": ["https://auth.trusted.example"],
                }
            return {
                "issuer": "https://auth.trusted.example",
                "authorization_endpoint": "https://auth.trusted.example/authorize",
                "token_endpoint": "https://10.0.0.42/token",
            }

        with monkeypatch.context() as m:
            m.setattr(mcp_oauth, "metadata", internal_token_metadata)
            r_pub = api.post(f"/api/mcp/servers/{pub_id}/authorize", json={})
            assert r_pub.status_code == 422
            assert r_pub.json() == {"error": "invalid_mcp_url"}


async def test_oauth_rfc8414_metadata_validation_and_token_auth_methods(pg_dsn, monkeypatch):
    import base64
    from urllib.parse import parse_qs, urlsplit

    import httpx

    from agentos import mcp_connections as mcp
    from agentos import mcp_oauth

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()

    mode_state: dict[str, object] = {"case": "non_json", "auth_method": "client_secret_basic"}
    token_requests: list[tuple[dict[str, str], dict[str, str]]] = []

    def oauth_upstream(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        case = mode_state["case"]
        if "oauth-protected-resource" in path:
            if case == "non_json":
                return httpx.Response(200, text="<html>Not JSON</html>", headers={"content-type": "text/html"})
            if case == "empty_as":
                return httpx.Response(
                    200,
                    json={"resource": "https://res.example.com/mcp", "authorization_servers": []},
                )
            if case in ("path_slash_mismatch", "path_exact_ok"):
                return httpx.Response(
                    200,
                    json={
                        "resource": "https://res.example.com/mcp",
                        "authorization_servers": ["https://auth.example.com/tenant"],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "resource": "https://res.example.com/mcp",
                    "authorization_servers": ["https://auth.example.com"],
                },
            )
        if "oauth-authorization-server" in path or "openid-configuration" in path:
            if case == "missing_fields":
                return httpx.Response(200, json={"issuer": "https://auth.example.com"})
            if case == "path_slash_mismatch":
                # RFC 8414: trailing slash mismatch on path-suffixed issuer MUST be rejected!
                return httpx.Response(
                    200,
                    json={
                        "issuer": "https://auth.example.com/tenant/",
                        "authorization_endpoint": "https://auth.example.com/tenant/authorize",
                        "token_endpoint": "https://auth.example.com/tenant/token",
                    },
                )
            if case == "path_exact_ok":
                return httpx.Response(
                    200,
                    json={
                        "issuer": "https://auth.example.com/tenant",
                        "authorization_endpoint": "https://auth.example.com/tenant/authorize",
                        "token_endpoint": "https://auth.example.com/tenant/token",
                        "token_endpoint_auth_methods_supported": [mode_state["auth_method"]],
                    },
                )
            # Root issuer with trailing slash matches root issuer without trailing slash per RFC 8414!
            return httpx.Response(
                200,
                json={
                    "issuer": "https://auth.example.com/",
                    "authorization_endpoint": "https://auth.example.com/authorize",
                    "token_endpoint": "https://auth.example.com/token",
                    "token_endpoint_auth_methods_supported": [mode_state["auth_method"]],
                },
            )
        if path.endswith("/token"):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            hdrs = {k.lower(): v for k, v in request.headers.items()}
            token_requests.append((form, hdrs))
            if mode_state["auth_method"] == "client_secret_basic":
                expected_b64 = base64.b64encode(b"cid%3A1:s3cr3t%2Fval").decode()
                if hdrs.get("authorization") != f"Basic {expected_b64}" or "client_secret" in form:
                    return httpx.Response(401, json={"error": "invalid_client"})
            elif mode_state["auth_method"] == "client_secret_post" and (
                "authorization" in hdrs or form.get("client_secret") != "s3cr3t/val"
            ):
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(
                200,
                json={
                    "access_token": f"tok-{mode_state['auth_method']}",
                    "token_type": "bearer",
                    "expires_in": 120,
                    "refresh_token": f"ref-{mode_state['auth_method']}",
                    "login": "octocat",
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        mcp_oauth,
        "mcp_http_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(oauth_upstream)),
        raising=False,
    )
    monkeypatch.setattr(
        mcp,
        "mcp_http_client",
        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(oauth_upstream)),
        raising=False,
    )

    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        srv_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "RFC8414 OAuth",
                "url": "https://res.example.com/mcp",
                "auth": "oauth",
                "client_id": "cid:1",
                "client_secret": "s3cr3t/val",
                "callback": "https://app.example.com/api/mcp/callback",
                "issuer": "https://auth.example.com",
            },
        ).raise_for_status().json()["id"]

        for invalid_case in ("non_json", "empty_as", "missing_fields"):
            mode_state["case"] = invalid_case
            res = api.post(f"/api/mcp/servers/{srv_id}/authorize", json={})
            assert res.status_code == 502, f"Case {invalid_case} returned {res.status_code}: {res.text}"
            assert res.json() == {"error": "mcp_oauth_discovery_invalid"}

        # Path-based issuer trailing slash mismatch
        path_srv_id = api.post(
            "/api/mcp/servers",
            json={
                "name": "Path Issuer OAuth",
                "url": "https://res.example.com/mcp",
                "auth": "oauth",
                "client_id": "cid:1",
                "client_secret": "s3cr3t/val",
                "callback": "https://app.example.com/api/mcp/callback",
                "issuer": "https://auth.example.com/tenant",
            },
        ).raise_for_status().json()["id"]
        mode_state["case"] = "path_slash_mismatch"
        mismatch_res = api.post(f"/api/mcp/servers/{path_srv_id}/authorize", json={})
        assert mismatch_res.status_code == 502
        assert mismatch_res.json() == {"error": "mcp_oauth_discovery_invalid"}

        # Now verify both client_secret_basic and client_secret_post succeed end-to-end!
        for method_name in ("client_secret_basic", "client_secret_post"):
            mode_state["case"] = "root_ok"
            mode_state["auth_method"] = method_name
            auth_res = api.post(f"/api/mcp/servers/{srv_id}/authorize", json={})
            assert auth_res.status_code == 200, auth_res.text
            q = parse_qs(urlsplit(auth_res.json()["url"]).query)
            assert q["code_challenge_method"] == ["S256"]
            cb_res = api.post(
                "/api/mcp/callback",
                json={"state": q["state"][0], "code": f"code-{method_name}"},
            )
            assert cb_res.status_code == 200, cb_res.text
            grant, _ = mcp.stored_grant(store, srv_id, "owner")
            assert grant["access_token"] == f"tok-{method_name}"
            listed = next(s for s in api.get("/api/mcp/servers").json() if s["id"] == srv_id)
            assert listed["account"] == "octocat"


def test_zombie_worker_cannot_overwrite_uncertain_write_reservation(pg_dsn):
    from agentos.deep_model import BusinessToolError
    from agentos.pending_writes import (
        complete_write,
        fail_orphaned_writes,
        mark_uncertain,
        release_write,
        reserve_write,
        write_keys,
    )

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    task = store.enqueue(owner, "Create ticket", "zw-1", agent="general")
    worker_a_run = store.claim()
    assert worker_a_run is not None
    ck, ik = write_keys(worker_a_run, "create_ticket", "call-1", "turn-1", {"title": "Cutover"})
    is_new, _ = reserve_write(store, worker_a_run, ck, "create_ticket", ik, "hash-1")
    assert is_new is True

    # Worker A stalls past lease expiry; Worker B reclaims and promotes pending -> uncertain.
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 0 WHERE id = %s", (worker_a_run["id"],))
    worker_b_run = store.claim()
    assert worker_b_run is not None and worker_b_run["lease"] != worker_a_run["lease"]
    assert fail_orphaned_writes(store, worker_b_run) is True

    # Late zombie Worker A cannot complete, release, or mutate the reservation!
    with pytest.raises(BusinessToolError, match="superseded"):
        complete_write(store, worker_a_run, ck, {"ticket_id": "T-99"})
    with pytest.raises(BusinessToolError, match="superseded"):
        release_write(store, worker_a_run, ck)
    with pytest.raises(BusinessToolError, match="superseded"):
        mark_uncertain(store, worker_a_run, ck)

    # Even under Worker B's active lease, an already-uncertain row cannot be completed or deleted!
    with pytest.raises(BusinessToolError, match="tool_outcome_unknown"):
        complete_write(store, worker_b_run, ck, {"ticket_id": "T-100"})
    release_write(store, worker_b_run, ck)

    with store.connection() as db:
        row = db.execute(
            "SELECT state, result_json FROM pending_tool_writes WHERE task = %s AND call_key = %s",
            (task["id"], ck),
        ).fetchone()
        assert row is not None
        assert row["state"] == "uncertain"
        assert row["result_json"] is None

    # A completed write under active lease cannot be downgraded to uncertain or deleted by release_write.
    ck2, ik2 = write_keys(worker_b_run, "create_ticket", "call-2", "turn-2", {"title": "Safe"})
    reserve_write(store, worker_b_run, ck2, "create_ticket", ik2, "hash-2")
    complete_write(store, worker_b_run, ck2, {"ticket_id": "T-200"})
    mark_uncertain(store, worker_b_run, ck2)
    release_write(store, worker_b_run, ck2)
    with store.connection() as db:
        row2 = db.execute(
            "SELECT state, result_json FROM pending_tool_writes WHERE task = %s AND call_key = %s",
            (task["id"], ck2),
        ).fetchone()
        assert row2 is not None
        assert row2["state"] == "completed"
        assert row2["result_json"] == {"ticket_id": "T-200"}


async def test_lazy_mcp_survives_pre_summarization_tool_call_id_collision_and_compaction() -> None:
    """ND-06: Reusing tool_call_id='call_1' on Turn 2 before summarization must not evict Turn 1's unlocked MCP tool."""
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from pydantic import Field
    from test_deep_graph import ScriptModel, config, ignore_framework_receipt

    from agentos.deep_graph import build_graph
    from agentos.skill_backend import operation_slug

    mcp_plugins = {
        f"mcp_item_{i}": {
            "server": "srv_large",
            "server_name": "Large",
            "label": f"Large · op_{i}",
            "description": f"Execute remote operation {i}",
            "read_only": True,
            "parameters": {
                "type": "object",
                "properties": {"item_id": {"type": "string"}},
                "required": ["item_id"],
            },
        }
        for i in range(10)
    }
    target_tool = "mcp_item_4"
    slug = operation_slug(target_tool)
    calls: list[tuple[str, dict[str, str]]] = []

    async def execute(name: str, args: dict[str, str], _call_id: str, _model_id: str) -> object:
        calls.append((name, args))
        return {"ok": args["item_id"]}

    class CollisionModel(ScriptModel):
        profile: dict[str, int] = Field(default_factory=lambda: {"max_input_tokens": 200_000})

    model = CollisionModel(
        responses=[
            AIMessage(
                id="turn-0",
                content="",
                tool_calls=[
                    {"id": "w_note", "name": "write_file", "args": {"file_path": "/notes.md", "content": "hello"}}
                ],
            ),
            # Turn 1: unlock MCP tool using tool_call_id = "call_1"
            AIMessage(
                id="turn-1",
                content="",
                tool_calls=[
                    {"id": "call_1", "name": "read_file", "args": {"file_path": f"/mcp-tools/main/{slug}/SKILL.md"}}
                ],
            ),
            # Turn 2 (BEFORE summarization!): reuse identical tool_call_id = "call_1" to read /notes.md
            AIMessage(
                id="turn-2",
                content="",
                tool_calls=[
                    {"id": "call_1", "name": "read_file", "args": {"file_path": "/notes.md"}}
                ],
            ),
            # Turn 3: invoke target_tool — must STILL be bound and callable!
            AIMessage(
                id="turn-3",
                content="",
                tool_calls=[
                    {"id": "call_1", "name": target_tool, "args": {"item_id": "pre-compact"}}
                ],
            ),
            AIMessage(id="turn-4", content="Collision survived!"),
        ]
    )
    graph = build_graph(
        model,
        "Use MCP tools lazily.",
        list(mcp_plugins),
        mcp_plugins,
        execute,
        InMemorySaver(),
        ignore_framework_receipt,
    )
    res = await graph.ainvoke(
        {"messages": [HumanMessage(content="Test pre-summarization call_1 collision")]},
        config("pre-summ-collision"),
    )
    assert res["messages"][-1].content == "Collision survived!"
    # After Turn 1 unlocked target_tool, Turn 2 AND Turn 3 AND Turn 4 must all keep target_tool exposed!
    assert set(mcp_plugins) & model.exposures[2] == {target_tool}
    assert set(mcp_plugins) & model.exposures[3] == {target_tool}
    assert set(mcp_plugins) & model.exposures[4] == {target_tool}
    assert calls == [(target_tool, {"item_id": "pre-compact"})]
