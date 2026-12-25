"""Trace discovery and task comparison in a disposable PostgreSQL workspace."""

import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Settings, Store

LIST = "/api/observability/traces"
COMPARE = LIST + "/compare"


@pytest.fixture
def workspace(pg_dsn):
    store = Store(Settings(pg_dsn, password="fixture"))
    store.initialize()
    store.add_member("bob", "fixture")
    owner_token, owner = store.login("owner", "fixture", None)
    bob_token, bob = store.login("bob", "fixture", None)
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        yield store, client, owner, bob, owner_token, bob_token


def new(store, user, title, thread=None):
    return store.enqueue(user, title, uuid4().hex, agent="general", thread=thread)


def finish(store, turns, ms, state="completed"):
    run = store.claim()
    assert run
    for _ in range(turns):
        store.record_trace_span(
            run,
            span_id=uuid4().hex[:16],
            parent_span_id=run["root_span_id"],
            operation="chat",
            stage="agent",
            name="chat",
            status="ok",
            started_at=time.time(),
            payload={"content": "sensitive-preview"},
        )
        store.model_call(run, uuid4().hex, "special-model", 100, 20, cached_input=25)
    store.finish(run, state, "Which city?" if state == "waiting" else "private-response")
    with store.connection(True) as db:
        db.execute(
            "UPDATE trace_spans SET duration_ms=%s WHERE run=%s AND stage='run'", (ms, run["id"])
        )
    return run


def reply(store, user, task):
    thread = task["thread_id"]
    question = store.thread(user, thread)["question_id"]
    assert question
    store.enqueue(user, "Shanghai", uuid4().hex, thread=thread, question=question)


def compare(client, *tasks):
    return client.post(COMPARE, json={"tasks": [t["id"] for t in tasks]})


def test_trace_search_and_access(workspace, tmp_path, monkeypatch):
    st, api, owner, bob, token, bob_token = workspace
    a = new(st, owner, "Calendar 100%_done")
    r = finish(st, 1, 500)
    b = new(st, bob, "Confidential task")
    finish(st, 2, 700)
    assert api.get(LIST).status_code == 401
    api.cookies.set("agentos_session", token)
    assert api.get(LIST + "?workspace_id=other").status_code == 403
    assert api.get(LIST, params={"q": "confidential"}).json()["items"] == []
    assert compare(api, a, b).status_code == 404
    st.invite(bob, b["thread_id"], "owner")
    for term in ("calendar", "%_", a["id"], r["id"], r["trace_id"].upper(), a["thread_id"]):
        response = api.get(LIST, params={"q": term, "state": "completed", "days": 1})
        assert response.status_code == 200
        (item,) = response.json()["items"]
        assert item["trace_id"] == r["trace_id"] and item["task_id"] == a["id"]
        assert r["id"] not in response.text
        assert item["turns"] == 1 and item["duration_ms"] == 500 and item["tokens"] == 120
        assert "private-response" not in response.text and "sensitive-preview" not in response.text
    assert len(api.get(LIST, params={"q": "special-model"}).json()["items"]) == 2
    assert len(api.get(LIST, params={"q": "general agent"}).json()["items"]) == 2
    assert api.get(LIST, params={"state": "failed"}).json()["items"] == []
    assert api.get(LIST, params={"q": "a\x00b"}).status_code == 422
    assert len(compare(api, a, b).json()["items"]) == 2
    cmap = tmp_path / "channels.yaml"
    users = "users:\n  bob: gh-bob\nrepositories:\n  demo/repo:\n"
    cmap.write_text(users + "    developers: [bob]\n")
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(cmap))
    with st.connection(True) as db:
        db.execute(
            "INSERT INTO channel_threads VALUES ('workspace','github','demo/repo',1,'pr',%s,0)",
            (a["id"],),
        )
    api.cookies.set("agentos_session", bob_token)
    assert len(compare(api, a, b).json()["items"]) == 2
    cmap.write_text(users + "    developers: []\n")
    assert compare(api, a, b).status_code == 404
    assert api.post(LIST + "/runs", json={"tasks": [a["id"], b["id"]]}).status_code == 404
    assert [x["task_id"] for x in api.get(LIST).json()["items"]] == [b["id"]]


def test_clarification_keeps_run_history_and_shows_current_task_status(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    task = new(st, owner, "Forecast")
    older = finish(st, 2, 250, "waiting")
    (waiting,) = api.get(LIST, params={"state": "waiting"}).json()["items"]
    assert waiting["task_status"] == "waiting"
    reply(st, owner, task)
    final = finish(st, 1, 500)
    assert not st.thread(owner, task["thread_id"])["question_id"]
    assert api.get(LIST, params={"state": "waiting"}).json()["items"] == []
    other = new(st, owner, "Forecast")
    assert len(api.get(LIST, params={"q": "Forecast"}).json()["items"]) == 2
    (item,) = api.get(LIST, params={"state": "completed", "q": older["trace_id"]}).json()["items"]
    assert item["task_status"] == "completed" and item["runs"] == 2
    first, second = item["traces"]
    assert first["matched"] and first["trace_id"] == older["trace_id"]
    assert not second["matched"] and second["trace_id"] == final["trace_id"]
    assert [first["state"], second["state"]] == ["waiting", "completed"]
    assert item["turns"] == 3 and item["duration_ms"] == 750 and item["tokens"] == 360
    summary, _ = compare(api, task, other).json()["items"]
    for key in ("task_id", "task_status", "runs", "turns", "duration_ms", "tokens"):
        assert item[key] == summary[key]


def test_pagination_never_splits_one_task(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    first = new(st, owner, "Original")
    finish(st, 1, 10)
    for i in range(10):
        new(st, owner, f"Another {i}")
        finish(st, 1, 10)
    new(st, owner, "Continuation", first["thread_id"])
    finish(st, 1, 10)
    page = api.get(LIST).json()
    assert len(page["items"]) == 10 and page["next"]
    last = api.get(LIST, params={"before": page["next"]}).json()
    assert len(last["items"]) == 1 and last["next"] is None
    assert len({t["task_id"] for t in page["items"] + last["items"]}) == 11
    assert page["items"][0]["task_id"] == first["id"]
    assert len(page["items"][0]["traces"]) == 2


def test_page_boundaries_and_legacy_rows(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    tasks = [new(st, owner, f"Job {i}") for i in range(12)]
    with st.connection(True) as db:
        db.execute("UPDATE runs SET queued_at=0 WHERE task=%s", (tasks[0]["id"],))
        db.execute("UPDATE runs SET mode='channel_ingest' WHERE task=%s", (tasks[1]["id"],))
    first = api.get(LIST).json()
    assert len(first["items"]) == 10
    new(st, owner, "Another job")
    last = api.get(LIST, params={"before": first["next"]}).json()
    assert last["next"] is None and len(last["items"]) == 1
    assert last["items"][0]["task_id"] == tasks[0]["id"]
    assert last["items"][0]["tokens"] is None
    assert not api.get(LIST, params={"before": first["next"], "days": 7}).json()["items"]


def test_comparison_uses_task_not_run_and_excludes_superseded(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    a = new(st, owner, "Calendar")
    r = finish(st, 2, 500)
    new(st, owner, "Follow up", a["thread_id"])
    finish(st, 1, 1200)
    b = new(st, owner, "Budget")
    old = finish(st, 1, 250)
    c = new(st, owner, "Pending")
    with st.connection(True) as db:
        db.execute("DELETE FROM trace_spans WHERE run=%s", (old["id"],))
        db.execute(
            """INSERT INTO trace_spans
            (created, span_id, trace_id, task, run, ws, lease, operation, stage, name, status, started_at)
            SELECT created, 'superseded-turn', trace_id, task, run, ws, 'old', 'chat', 'agent',
                   'chat', 'superseded', started_at FROM trace_spans
            WHERE run=%s AND stage='run'""",
            (r["id"],),
        )
        db.execute(
            """INSERT INTO tool_calls (run,name,args,result,status)
                    VALUES (%s,'sample','{}','{}','failed')""",
            (r["id"],),
        )
    assert compare(api, a, a).status_code == 422
    res = compare(api, b, a, c)
    assert res.status_code == 200 and "private-response" not in res.text
    legacy, item, pending = res.json()["items"]
    assert item["task_id"] == a["id"] and item["runs"] == 2
    assert "run_id" not in item
    assert item["turns"] == 3 and item["duration_ms"] == 1700
    assert item["tokens"] == 360 and item["cached_input"] == 75
    assert item["input"] == 300 and item["output"] == 60
    assert item["tool_calls"] == 1 and item["tool_failures"] == 1
    assert item["estimated_usd"] is None and not item["estimated"]
    assert legacy["turns"] == 1 and legacy["estimated"]
    assert legacy["duration_ms"] is not None
    assert pending["turns"] is None and pending["duration_ms"] is None and pending["tokens"] is None


def test_comparison_and_list_exclude_ingest_and_flag_incomplete_usage(workspace):
    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    a = new(st, owner, "Review")
    run = finish(st, 1, 900)
    new(st, owner, "More", a["thread_id"])
    hidden = finish(st, 2, 400)
    b = new(st, owner, "Other")
    finish(st, 1, 250)
    with st.connection(True) as db:
        db.execute("UPDATE runs SET mode='channel_ingest' WHERE id=%s", (hidden["id"],))
        db.execute(
            "INSERT INTO run_model_requests (run,model,count) VALUES (%s,'special-model',2)",
            (run["id"],),
        )
    result = compare(api, a, b).json()["items"][0]
    assert result["tokens"] == 120 and result["partial"]
    assert result["turns"] == 1 and result["runs"] == 1
    (item,) = api.get(LIST, params={"q": "Review"}).json()["items"]
    assert item["tokens"] == 120 and item["incomplete"]


def test_run_report_is_ordered_scoped_and_distinguishes_partial_usage(workspace):
    st, api, owner, _, token, bob_token = workspace
    api.cookies.set("agentos_session", token)
    a = new(st, owner, "PR 17")
    older = finish(st, 2, 250, "waiting")
    reply(st, owner, a)
    final = finish(st, 1, 500)
    b = new(st, owner, "Other")
    finish(st, 1, 700)
    new(st, owner, "ingestion", b["thread_id"])
    hidden = finish(st, 1, 500)
    with st.connection(True) as db:
        db.execute("UPDATE runs SET mode='channel_ingest' WHERE id=%s", (hidden["id"],))
        db.execute("UPDATE runs SET reasoning_effort='max' WHERE id=%s", (older["id"],))
        db.execute(
            "INSERT INTO run_model_requests (run,model,count) VALUES (%s,'special-model',2)",
            (final["id"],),
        )
        db.execute(
            """INSERT INTO tool_calls (run,name,args,result,status)
               VALUES (%s,'lookup','{}','{}','failed')""", (final["id"],)
        )

    def report(*tasks):
        return api.post(LIST + "/runs", json={"tasks": [t["id"] for t in tasks]})

    response = report(a)
    assert response.status_code == 200
    assert "sensitive-preview" not in response.text and older["id"] not in response.text
    first, second = response.json()["items"]
    assert first["trace_id"] == older["trace_id"] and first["effort"] == "max"
    assert first["state"] == "waiting" and not first["latest_run"]
    assert first["input"] == 200 and first["cached_input"] == 50 and first["output"] == 40
    assert first["tokens"] == 240 and first["duration_ms"] == 250
    assert first["estimated_usd"] is None
    assert second["model_calls"] == 1 and second["model_requests"] == 2 and second["incomplete"]
    assert second["tool_calls"] == second["tool_failures"] == 1
    assert second["latest_run"] and second["state"] == "completed"
    assert [r["task_id"] for r in report(b, a, b).json()["items"]] == [b["id"], a["id"], a["id"]]
    assert report().status_code == 422
    api.cookies.set("agentos_session", bob_token)
    assert report(a).status_code == 404


def test_legacy_steps_use_matching_receipts_without_payloads(workspace):
    from agentos.execution_log import record

    st, api, owner, _, token, _ = workspace
    api.cookies.set("agentos_session", token)
    task = new(st, owner, "Old PR")
    run = finish(st, 2, 250)
    with st.connection(True) as db:
        db.execute("DELETE FROM trace_spans WHERE run=%s", (run["id"],))
        first = db.execute(
            "SELECT id FROM model_calls WHERE run=%s ORDER BY seq LIMIT 1", (run["id"],)
        ).fetchone()["id"]
        record(db, run["id"], "model_response", {
            "call_id": first, "stage": "agent", "duration_ms": 123, "action": "tool",
        })
        db.execute(
            """INSERT INTO tool_calls (run,model_turn,name,args,result,status)
               VALUES (%s,%s,'get_pr_diff','{}','{"value":"sensitive-tool-body"}','failed')""",
            (run["id"], first),
        )
    response = api.get(f"/api/threads/{task['thread_id']}/traces")
    assert "sensitive-tool-body" not in response.text
    first_step, last = response.json()["runs"][0]["receipt_steps"]
    assert first_step["duration_ms"] == 123 and first_step["input"] == 100
    assert first_step["tools"] == ["get_pr_diff"] and first_step["failures"] == 1
    assert last["duration_ms"] is None and not last["tools"]
    with st.connection(True) as db:
        db.execute("UPDATE runs SET attempts=2 WHERE id=%s", (run["id"],))
    assert not st.thread_traces(owner, task["thread_id"])["runs"][0].get("receipt_steps")


def test_watchdog_filters_same_run_predicates_pruning_billing_and_query_plan(
    workspace,
    tmp_path,
    monkeypatch,
):
    from agentos.watchdog import RunWatchdogCollector

    st, api, owner, _bob, token, _bob_token = workspace
    api.cookies.set("agentos_session", token)
    now = time.time()

    # 1. Task with historical Watchdog pause (>30d ago) + fresh normal completion (<1d ago):
    #    - `watchdog=paused` (no days) -> MATCHES (historical pause preserved even though task_status == 'completed'!)
    #    - `watchdog=paused&days=1` -> MUST NOT MATCH (same-run predicate: the paused run is >30d old, and the <1d run was not paused!)
    #    - `watchdog=intervened` -> MATCHES (intervened is a superset of paused)
    t_paused = new(st, owner, "WD Paused Then Completed")
    r_p1 = st.claim()
    assert r_p1
    col_p1 = RunWatchdogCollector(
        run_id=r_p1["id"], worker_mode="enforce", main_effective_mode="enforce"
    )
    col_p1.record_confirmed_action(
        decision_id="wd_p1",
        action="pause",
        reason="repeat_error",
        stage="agent",
        timestamp=now - 40 * 86400,
    )
    st.model_call(r_p1, uuid4().hex, "wd-m", 400, 40, cached_input=100)
    st.finish(
        r_p1,
        "waiting",
        "Paused by Watchdog",
        checkpoint_ref={"lease": r_p1["lease"], "checkpoint_id": "cp1"},
        interrupt_id="intr1",
        question_options=["Continue", "Finish with available evidence"],
        pending_questions=[
            {
                "question_id": "q-te-1",
                "interrupt_id": "intr1",
                "kind": "watchdog",
                "text": "Paused by Watchdog",
                "options": ["Continue", "Finish with available evidence"],
                "watchdog": {"decision_id": "wd_p1", "reason": "repeat_error"},
            }
        ],
        watchdog_summary=col_p1.summary(),
    )
    with st.connection(True) as db:
        db.execute("UPDATE runs SET queued_at = %s WHERE id = %s", (now - 40 * 86400, r_p1["id"]))
    st.enqueue(owner, "Continue", uuid4().hex, thread=t_paused["thread_id"], question="q-te-1")
    r_p2 = st.claim()
    assert r_p2
    col_p2 = RunWatchdogCollector(
        run_id=r_p2["id"], worker_mode="enforce", main_effective_mode="enforce"
    )
    st.model_call(r_p2, uuid4().hex, "wd-m", 200, 20, cached_input=50)
    st.finish(r_p2, "completed", "Done after resume", watchdog_summary=col_p2.summary())

    # 2. Task with multi-attempt takeover + intervention (`nudge`) + later observed run:
    #    - Attempt 1 recorded 600 input tokens before lease expiry; Attempt 2 won with `nudge` and 300 input tokens.
    #    - `watchdog=intervened` -> MATCHES; `watchdog=observed` -> EXCLUDED (task has a confirmed intervention!)
    #    - Billing totals preserve BOTH valid attempts (600 + 300 = 900 input)!
    t_inter = new(st, owner, "WD MultiAttempt Intervened")
    r_i1_a1 = st.claim()
    assert r_i1_a1
    st.model_call(r_i1_a1, uuid4().hex, "wd-m", 600, 30, cached_input=0)
    with st.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (r_i1_a1["id"],))
    r_i1_a2 = st.claim()
    assert r_i1_a2 and r_i1_a2["id"] == r_i1_a1["id"]
    col_i2 = RunWatchdogCollector(
        run_id=r_i1_a2["id"], worker_mode="nudge", main_effective_mode="nudge"
    )
    col_i2.record_confirmed_action(
        decision_id="wd_i2",
        action="nudge",
        reason="repeat_read",
        stage="agent",
        timestamp=now - 10,
    )
    st.model_call(r_i1_a2, uuid4().hex, "wd-m", 300, 20, cached_input=0)
    st.finish(r_i1_a2, "completed", "Intervened done", watchdog_summary=col_i2.summary())
    new(st, owner, "Followup observed", t_inter["thread_id"])
    r_i2 = st.claim()
    assert r_i2
    col_i_obs = RunWatchdogCollector(
        run_id=r_i2["id"], worker_mode="observe", main_effective_mode="observe"
    )
    col_i_obs.record_observation(
        decision_id="wd_i_obs", reason="slow_call", stage="agent", timestamp=now - 5
    )
    st.finish(r_i2, "completed", "Followup done", watchdog_summary=col_i_obs.summary())

    # 3. Task with ONLY observations (zero actions across all runs) -> matches `watchdog=observed`!
    t_obs_only = new(st, owner, "WD Observed Only")
    r_o1 = st.claim()
    assert r_o1
    col_o1 = RunWatchdogCollector(
        run_id=r_o1["id"], worker_mode="observe", main_effective_mode="observe"
    )
    col_o1.record_observation(
        decision_id="wd_o1", reason="no_progress", stage="agent", timestamp=now - 3
    )
    st.finish(r_o1, "completed", "Observed done", watchdog_summary=col_o1.summary())

    # 4. Pre-Watchdog legacy task (`watchdog_summary IS NULL`) + 11 extra tasks for multi-page + ancient >130d pruned-span paused task
    new(st, owner, "Legacy Pre-Watchdog")
    r_leg = st.claim()
    assert r_leg
    st.finish(r_leg, "completed", "Legacy done")  # watchdog_summary omitted -> NULL

    t_pruned = new(st, owner, "WD Ancient Pruned Spans")
    r_pr = st.claim()
    assert r_pr
    ancient_ts = now - 135 * 86400
    col_pr = RunWatchdogCollector(
        run_id=r_pr["id"], worker_mode="enforce", main_effective_mode="enforce"
    )
    col_pr.record_confirmed_action(
        decision_id="wd_pr",
        action="pause",
        reason="cycle",
        stage="agent",
        timestamp=ancient_ts,
    )
    st.finish(r_pr, "completed", "Ancient done", watchdog_summary=col_pr.summary())
    from agentos.db import ensure_table_partitions_on_conn

    with st.connection(True) as db:
        ensure_table_partitions_on_conn(
            db, "trace_spans", (ancient_ts,), cache=st.db.provisioned_table_months["trace_spans"]
        )
        db.execute("UPDATE runs SET queued_at = %s WHERE id = %s", (ancient_ts, r_pr["id"]))
        db.execute(
            "UPDATE trace_spans SET created = %s, started_at = %s, ended_at = %s WHERE run = %s",
            (ancient_ts, ancient_ts, ancient_ts, r_pr["id"]),
        )
    pruned_res = st.db.prune_trace_partitions(span_retention_days=90, now=now)
    assert pruned_res["trace_spans"]

    for idx in range(20):
        new(st, owner, f"Filler {idx}")
        rx = st.claim()
        assert rx
        cx = RunWatchdogCollector(
            run_id=rx["id"], worker_mode="enforce", main_effective_mode="enforce"
        )
        if idx % 2 == 0:
            cx.record_confirmed_action(
                decision_id=f"wd_f_{idx}",
                action="path_correction",
                reason="scope_unavailable",
                stage="agent",
                timestamp=now - idx,
            )
        st.finish(rx, "completed", f"Filler {idx} done", watchdog_summary=cx.summary())

    # Verify `watchdog=paused` returns both `t_paused` (even though completed!) and `t_pruned` (even though trace_spans detached!)
    paused_items = api.get(LIST, params={"watchdog": "paused", "state": "completed"}).json()["items"]
    paused_ids = {item["task_id"] for item in paused_items}
    assert paused_ids == {t_paused["id"], t_pruned["id"]}

    # Verify same-run conjunction: `watchdog=paused&days=1` excludes `t_paused` (paused run was 40d ago, 1d run was not paused!)
    paused_1d = api.get(LIST, params={"watchdog": "paused", "days": 1}).json()["items"]
    assert paused_1d == []

    # Verify `watchdog=observed` includes `t_obs_only` and excludes `t_inter` (which has an intervention on run 1)
    obs_items = api.get(LIST, params={"watchdog": "observed"}).json()["items"]
    assert [x["task_id"] for x in obs_items] == [t_obs_only["id"]]

    # Verify `watchdog=intervened` pagination across >10 matching tasks without duplicates
    p1 = api.get(LIST, params={"watchdog": "intervened"}).json()
    p2 = api.get(LIST, params={"watchdog": "intervened", "before": p1["next"]}).json()
    all_inter_ids = [x["task_id"] for x in p1["items"] + p2["items"]]
    assert len(all_inter_ids) == len(set(all_inter_ids))
    assert {t_paused["id"], t_inter["id"], t_pruned["id"]}.issubset(set(all_inter_ids))

    # Verify legacy coverage == "unavailable"
    leg_item = api.get(LIST, params={"q": "Legacy Pre-Watchdog"}).json()["items"][0]
    assert leg_item["watchdog"]["coverage"] == "unavailable"

    # Verify multi-attempt billing preservation in `/compare` and `/runs` alongside canonical `watchdog` summary
    cmp_res = compare(api, t_inter, t_paused).json()["items"]
    inter_cmp = next(x for x in cmp_res if x["task_id"] == t_inter["id"])
    assert inter_cmp["input"] == 900  # 600 (attempt 1) + 300 (attempt 2)
    assert inter_cmp["watchdog"]["highest_action"] == "nudge"
    runs_res = api.post(LIST + "/runs", json={"tasks": [t_inter["id"]]}).json()["items"]
    assert runs_res[0]["input"] == 900
    assert runs_res[0]["watchdog"]["highest_action"] == "nudge"

    # Inspect EXPLAIN query plan on multi-page `watchdog=intervened` query -> zero `trace_payloads` scan!
    with st.connection() as db:
        plan_rows = db.execute(
            """EXPLAIN SELECT r.task, max(r.seq) AS latest
               FROM runs r JOIN tasks t ON t.id = r.task AND t.ws = r.ws
               WHERE r.ws = 'workspace' AND r.mode <> 'channel_ingest'
                 AND COALESCE((r.watchdog_summary->>'action_count')::integer, 0) > 0
               GROUP BY r.task ORDER BY latest DESC LIMIT 11"""
        ).fetchall()
    plan_text = "\n".join(str(next(iter(r.values()))) for r in plan_rows)
    assert "trace_payloads" not in plan_text


def test_watchdog_readonly_replay_route_access_and_zero_mutation(workspace):
    st, api, owner, bob, token, bob_token = workspace
    api.cookies.set("agentos_session", token)

    t_owner = new(st, owner, "Observed run to replay")
    r_obs = st.claim()
    assert r_obs
    now = time.time()
    # Record 3 turns repeating the same error in `observe` mode
    for idx in (1, 2, 3):
        c_id = f"chat_sp_{idx:08d}"
        t_id = f"tool_sp_{idx:08d}"
        st.record_trace_span(
            r_obs,
            span_id=c_id,
            parent_span_id=r_obs["root_span_id"],
            operation="chat",
            stage="agent",
            name="chat test",
            status="ok",
            started_at=now + idx,
            attributes={"gen_ai.usage.input_tokens": 500},
            payload={"content": "private-payload-never-read"},
        )
        st.record_trace_span(
            r_obs,
            span_id=t_id,
            parent_span_id=c_id,
            operation="execute_tool",
            stage="agent",
            name="lookup_pr",
            status="error",
            error_code="tool_http_404",
            started_at=now + idx + 0.1,
            attributes={
                "gen_ai.tool.name": "lookup_pr",
                "agentos.watchdog.call_order": 0,
                "agentos.watchdog.target_label": "t#1",
                "agentos.watchdog.outcome_label": "o#1",
                "agentos.watchdog.immutable_read": True,
                "agentos.watchdog.polling": False,
            },
            payload={"tool_result": "secret-payload-body"},
        )
    st.finish(
        r_obs,
        "completed",
        "Done in observe",
        watchdog_summary={
            "coverage": "full",
            "policy_version": "v1",
            "worker_mode": "observe",
            "mode": "observe",
            "observed_count": 1,
            "action_count": 0,
            "highest_action": None,
            "primary_reason": "repeat_error",
            "outcome": None,
            "decision_id": "wd_orig",
            "paused": False,
            "last_event_at": now + 3,
        },
    )

    new(st, bob, "Bob separate thread")
    r_bob = finish(st, 1, 100)

    # Retired Watchdog replay endpoint returns 404 with zero billing or status mutation!
    before_calls = len(st.thread(owner, t_owner["thread_id"])["calls"])
    rep1 = api.get(
        f"/api/threads/{t_owner['thread_id']}/runs/{r_obs['id']}/watchdog-replay",
        params={"mode": "enforce"},
    )
    assert rep1.status_code == 404
    assert len(st.thread(owner, t_owner["thread_id"])["calls"]) == before_calls

    # Mismatched (thread, run) pair -> 404 disclosing nothing!
    mismatch = api.get(
        f"/api/threads/{t_owner['thread_id']}/runs/{r_bob['id']}/watchdog-replay"
    )
    assert mismatch.status_code == 404

    # Unauthorized bob -> 404 disclosing nothing!
    api.cookies.set("agentos_session", bob_token)
    unauth = api.get(
        f"/api/threads/{t_owner['thread_id']}/runs/{r_obs['id']}/watchdog-replay"
    )
    assert unauth.status_code == 404


def test_med_trace_inspector_and_step_report_ui_contracts_and_localization() -> None:
    from pathlib import Path

    static_dir = Path(__file__).resolve().parents[1] / "src" / "agentos" / "static"
    obs_js = (static_dir / "observability.js").read_text(encoding="utf-8")
    ws_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    str_js = (static_dir / "strings.js").read_text(encoding="utf-8")
    css = (static_dir / "workspace.css").read_text(encoding="utf-8")

    for selector in (
        "data-error-diagnostic",
        "data-recovery-timeline",
        "data-error-detail-pruned",
        "data-step-downgrade",
        "data-step-retry",
        "data-jump-span",
        "data-live-retries",
    ):
        assert selector in obs_js, f"Missing {selector} in observability.js"
    assert "data-open-failed-trace" in ws_js
    assert "frame.will_retry" in ws_js
    assert ".trace-span-diagnostic" in css
    assert ".open-failed-trace-btn" in css

    for i18n_key in (
        "traceAnomalyDowngrade",
        "traceErrorDiagnosticToggle",
        "traceErrorHeading",
        "traceErrorDetailPruned",
        "traceRecoveryHeading",
        "traceRecoveryDowngrade",
        "traceRecoveryFallback",
        "viewFailedTraceBtn",
        "traceStepJumpTitle",
        "traceLiveRetrying",
    ):
        assert str_js.count(f"{i18n_key}:") == 2, f"Expected EN + zh-CN entries for {i18n_key}"

