"""Trusted execution policy. Only accepted continuations inherit a prior decision."""

import json
import sqlite3

from .execution_log import record
from .store import Row, Settings, Store


def designate(db: sqlite3.Connection, cfg: Settings, run: Row) -> None:
    if (run["native_harness"] and not run["verification_trigger"]
            and f"{run['agent_id']}@{run['version']}" in cfg.high_risk_agents):
        db.execute("UPDATE run_harness_policy SET trigger='designated' WHERE run=?", (run["id"],))
        run["verification_trigger"] = "designated"


def pin(db: sqlite3.Connection, cfg: Settings, run: Row) -> None:
    prior = db.execute("SELECT * FROM run_harness_policy WHERE run=?", (run["id"],)).fetchone()
    if prior:
        run.update(native_harness=bool(prior["enabled"]), verification_trigger=prior["trigger"],
                   evidence_runs=json.loads(prior["sources"]),
                   frozen_candidate=json.loads(prior["candidate"]) if prior["candidate"] else None)
        return

    # A queued supplement is a new request. Follow explicit links, never the most recent
    # message in the thread, which could already belong to a different member.
    links = db.execute(
        """SELECT dispatch_run, 'continuation' FROM delegation_batches WHERE synthesis_run=?
           UNION ALL SELECT d.outcome_run, 'child' FROM delegated_tasks d
           JOIN delegation_batches b ON b.dispatch_run=d.batch WHERE b.synthesis_run=?
           UNION ALL SELECT w.run, 'continuation' FROM run_events q
           JOIN run_events w ON w.kind='waiting' AND
              json_extract(q.data,'$.question_id')=json_extract(w.data,'$.question_id')
           JOIN runs r ON r.id=w.run AND r.task=?
           WHERE q.run=? AND q.kind='queued'""",
        (run["id"], run["id"], run["task"], run["id"]),
    )
    enabled = cfg.native_harness or bool(run.get("budget_batch"))
    trigger = "approval" if run.get("approval_scope") else None
    sources: list[str] = []
    for source, relation in links:
        if not source:
            continue
        sources.append(source)
        parent = db.execute("SELECT * FROM run_harness_policy WHERE run=?", (source,)).fetchone()
        if parent:
            sources.extend(json.loads(parent["sources"]))
            if parent["enabled"]:
                enabled = True
                if parent["trigger"]:
                    trigger = trigger or relation
    sources = list(dict.fromkeys(sources))
    db.execute(
        "INSERT INTO run_harness_policy(run,enabled,trigger,sources) VALUES (?,?,?,?)",
        (run["id"], enabled, trigger, json.dumps(sources)),
    )
    run.update(native_harness=enabled, verification_trigger=trigger, evidence_runs=sources)
    if not run["candidates"]:
        designate(db, cfg, run)


def tool_started(store: Store, run: Row, name: str, turn: str | None,
                 call: str, effect: bool = False) -> bool:
    with store.connection(True) as db:
        if not store._holds_lease(db, run):
            return False
        if effect and run["native_harness"]:
            db.execute(
                "UPDATE run_harness_policy SET trigger=coalesce(trigger,'external_effect') WHERE run=?",
                (run["id"],),
            )
            run["verification_trigger"] = run.get("verification_trigger") or "external_effect"
        data: Row = {"name": name, "id": call, "model_turn": turn}
        if effect:
            data["effect"] = True
        if turn and db.execute(
            """SELECT 1 FROM run_events WHERE run=? AND kind='tool_request'
               AND json_extract(data,'$.model_turn')=? AND json_extract(data,'$.id')=?""",
            (run["id"], turn, call),
        ).fetchone():
            return True
        record(db, run["id"], "tool_request", data)
        return True
