import pytest
from conductor_workflow_fixture import Lab


@pytest.fixture
def lab(tmp_path, monkeypatch, request):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "fixture")
    return Lab(tmp_path, getattr(request, "param", "standard"))


async def send(api, text, key="test", plan=None):
    path = "/api/tasks" if plan is None else "/api/workflows/review"
    result = await api.post(path, json={"request_id": key, "text": text, **(plan or {})})
    return result.raise_for_status().json()["thread_id"]


@pytest.mark.parametrize("lab", ["standard", "inventory-only"], indirect=True)
async def test_inventory_profiles_and_replay(lab):
    async with lab.client("member") as api:
        names = [x["name"] for x in (await api.get("/api/workflows/definitions")).json()]
        assert ("Release Check" in names) == (lab.profile == "standard")
        payload = {"text": "/workflow Inventory Total red many", "request_id": "first"}
        assert (await api.post("/api/tasks", json=payload)).status_code == 422
        payload["text"] = "/workflow Inventory Total red 3, blue 4"
        await lab.control("Drop next response after commit")
        assert (await api.post("/api/tasks", json=payload)).status_code == 503
        await lab.control("Replay twice concurrently")
        assert lab.replays == [200, 200]
        await lab.drain()
        root = (await api.get("/api/tasks")).json()[0]
        detail = (await api.get("/api/threads/" + root["thread_id"])).json()
        assert detail["messages"][-1]["text"] == "7"
        ledger = lab.ledger()
        assert len(ledger["launches"]) == len(ledger["receipts"]) == 1
        assert ledger["routing"] == ledger["external"] == 0
        assert lab.password not in str(ledger) and "red 3" not in str(ledger)
        await lab.control("Revoke thread access")
        assert (await api.post("/api/tasks", json=payload)).status_code == 404


@pytest.mark.parametrize(
    "fault", ["Controlled reports", "Fail second assignment", "Empty second report"]
)
async def test_manual_and_named_parity(lab, fault):
    from conductor_workflow_fixture import OWNER

    lab.store.save_agent(
        OWNER,
        {
            "name": "Reader",
            "instructions": "Check totals",
            "tools": lab.tools,
            "model": "fixture-updated",
        },
        lab.reader,
    )
    async with lab.client("member") as api:
        await lab.control("Fail before commit")
        result = await api.post(
            "/api/tasks", json={"text": "/workflow Release Check test", "request_id": "0"}
        )
        assert result.status_code == 409 and (await api.get("/api/tasks")).json() == []
        await lab.control(fault)
        for i, plan in enumerate((None, lab.plan)):
            task = "Check addition\n/verify Cite the failing input"
            thread = await send(
                api, ("" if plan else "/workflow Release Check ") + task, str(i), plan
            )
            await lab.drain()
            detail = (await api.get("/api/threads/" + thread)).json()
            assert detail["verification_criteria"] == "Cite the failing input"
            assert len(detail["children"]) == 2
            assert detail["children"][0]["status"] == "completed"
            expected = "completed" if fault == "Controlled reports" else "skipped"
            assert detail["workflow"]["verify"]["status"] == expected
            if expected == "completed":
                assert "Addition uses subtraction" in detail["messages"][-1]["text"]
                assert detail["usage"]["model_calls"] == 3
        claims = lab.ledger()["assignments"]
        assert len(claims) == 6
        assert all(
            c["version"] == 2 and c["model"] == "fixture-updated"
            for c in claims
            if c["agent"] == lab.reader
        )
        assert all(c["tools"] == [lab.lookup] for c in claims if not c["skipped"])
        for key in ("agent", "version", "model", "tools"):
            assert [c[key] for c in claims[:3]] == [c[key] for c in claims[3:]]


async def test_resume_accepted_revision(lab):
    await lab.control("Ask once in second assignment")
    async with (
        lab.client("member") as api,
        lab.client("guest") as guest,
        lab.client("owner") as admin,
    ):
        thread = await send(api, "/workflow Release Check Check addition\n/verify Cite inputs")
        await lab.drain()
        path = "/api/threads/" + thread
        root = (await api.get(path)).json()
        child = next(c for c in root["children"] if c["status"] == "waiting")
        child_path = "/api/threads/" + child["thread_id"]
        for url in [path, child_path]:
            assert (await guest.get(url)).status_code == 404
        definition = "/api/workflows/definitions/" + root["workflow_launch"]["id"]
        config = (await admin.get(definition)).json()
        config["configuration"]["parallel"].pop()
        (
            await admin.put(
                definition,
                json={k: config[k] for k in ("name", "type", "configuration", "revision")}
                | {"description": "Edited"},
            )
        ).raise_for_status()
        with lab.store.connection(True) as db:
            db.execute("UPDATE mcp_tools SET active=0 WHERE id=?", (lab.lookup,))
        await lab.control("Replace Worker")
        question = (await api.get(child_path)).json()["question_id"]
        (
            await api.post(
                child_path + "/messages",
                json={"text": "5", "request_id": "answer", "question_id": question},
            )
        ).raise_for_status()
        await lab.drain()
        root = (await api.get(path)).json()
        assert root["status"] == "completed" and root["workflow_launch"]["revision"] == 1
        assert root["verification_criteria"] == "Cite inputs"
        assert len(root["children"]) == 2
        assert root["usage"]["model_calls"] == len(lab.ledger()["receipts"]) == 4
        claims = lab.ledger()["assignments"]
        assert [c["worker"] for c in claims] == [1, 1, 2, 2]
        assert [c["tools"] for c in claims] == [[lab.lookup], [lab.lookup], [], []]
        fresh = await send(api, "/workflow Release Check Check again", "fresh")
        detail = (await api.get("/api/threads/" + fresh)).json()
        assert len(detail["children"]) == 1 and detail["workflow_launch"]["revision"] == 2


async def test_upgrade(lab):
    upgrade = Lab(lab.directory, "upgrade")
    for _ in range(2):
        upgrade.store.initialize()
        async with upgrade.client("owner") as admin:
            assert (await admin.get("/api/workflows/definitions")).json() == []
            assert len((await admin.get("/api/tasks")).json()) == 1


@pytest.mark.parametrize(
    "condition",
    ["Withdraw required grant", "Make referenced Agent unavailable", "Unregister handler"],
)
async def test_stale_choice(lab, condition):
    async with lab.client("member") as api:
        catalog = "/api/workflows/definitions"
        choice = next(c for c in (await api.get(catalog)).json() if c["type"] == "review")
        await lab.control(condition)
        assert all(c["id"] != choice["id"] for c in (await api.get(catalog)).json())
        result = await api.post(
            "/api/tasks",
            json={
                "workflow": {k: choice[k] for k in ("id", "revision")},
                "text": "Check addition",
                "request_id": "stale",
            },
        )
        assert result.status_code == 409 and lab.store.claim() is None
        await lab.control("Restore availability")
        assert any(c["id"] == choice["id"] for c in (await api.get(catalog)).json())


async def test_data_cannot_invoke_or_influence_selection(lab):
    await lab.control("Seed tracked source")
    await lab.drain()
    await lab.control("Emit external message")
    await lab.control("Emit tool result")
    await lab.control("Agent name collision")
    await lab.control("Ambiguous mention")
    async with lab.client("member") as api:
        link = "https://github.com/example/demo/pull/2"
        original = (await api.get("/api/tasks")).json()[0]["thread_id"]
        assert await send(api, link) == original
        await lab.drain()
        assert not lab.ledger()["launches"]
        assert await send(api, "/workflow Release Check " + link, "new") != original
        await lab.drain()
        assert len(lab.ledger()["launches"]) == 1
        assert lab.ledger()["routing"] == 0
        await lab.control("Ask on next ordinary turn")
        task = (
            (
                await api.post(
                    "/api/tasks",
                    json={
                        "agent_id": lab.reader,
                        "text": "/workflow Inventory Total red 3",
                        "request_id": "explicit",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        await lab.drain()
        path = "/api/threads/" + task["thread_id"]
        root = (await api.get(path)).json()
        assert root["status"] == "waiting" and root["agent_id"] == lab.reader
        (
            await api.post(
                path + "/messages",
                json={
                    "text": "/workflow Inventory Total red 3",
                    "request_id": "literal",
                    "question_id": root["question_id"],
                },
            )
        ).raise_for_status()
        await lab.drain()
        assert len(lab.ledger()["launches"]) == 1


async def test_route_recovery_and_catalog_isolation(lab):
    from conductor_workflow_fixture import CATALOG, HEADER, INVENTORY
    from fastapi.testclient import TestClient

    from agentos.api import create_app

    with TestClient(create_app(lab.store), headers=HEADER) as production:
        production.post("/api/login", json=lab.login("owner")).raise_for_status()
        assert production.post(CATALOG, json=INVENTORY).status_code == 422
        assert [x["type"] for x in production.get(CATALOG).json()] == ["review"]
    await lab.control("Restrict Inventory Total")
    async with lab.client("guest") as guest:
        assert [x["type"] for x in (await guest.get(CATALOG)).json()] == ["review"]
    await lab.control("Add overlapping name")
    async with lab.client("member") as api:
        assert (
            await api.post(
                "/api/tasks",
                json={"text": "/workflow Inventory Total red 3", "request_id": "overlap"},
            )
        ).status_code == 422
        await lab.control("Fail next Agent selection")
        path = "/api/threads/" + await send(api, "Summarize the inventory policy")
        await lab.drain()
        assert (await api.get(path)).json()["routing_failed"]
        (
            await api.post(path + "/messages", json={"text": "Retry", "request_id": "retry"})
        ).raise_for_status()
        await lab.drain()
        detail = (await api.get(path)).json()
        assert detail["status"] == "completed" and detail["agent_id"] == lab.reader
        assert lab.ledger()["routing"] == 2 and not lab.ledger()["launches"]
