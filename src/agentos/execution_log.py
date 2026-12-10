"""Durable run events and the evidence available for older runs."""

import json
import sqlite3
import time
from typing import Any

Data = dict[str, Any]


def record(db: sqlite3.Connection, run: str, kind: str, data: Data) -> None:
    db.execute(
        "INSERT INTO run_events(run,created,kind,data) VALUES (?,?,?,?)",
        (run, time.time(), kind, json.dumps(data, ensure_ascii=False)),
    )


def execution_log(db: sqlite3.Connection, task: str) -> list[Data]:
    runs = []
    for run in db.execute("SELECT id,state FROM runs WHERE task=? ORDER BY seq", (task,)):
        key = (run["id"],)
        events = [
            dict(e) | {"data": json.loads(e["data"])}
            for e in db.execute(
                "SELECT created,kind,data FROM run_events WHERE run=? ORDER BY seq", key
            )
        ]
        legacy = not events or events[0]["kind"] != "queued"
        receipts = []
        if legacy:
            receipts = [
                dict(r)
                for r in db.execute(
                    "SELECT id,model,input,output FROM model_calls WHERE run=? ORDER BY rowid", key
                )
            ]
        terminal = db.execute(
            "SELECT text FROM messages WHERE run=? AND role='assistant' ORDER BY seq DESC LIMIT 1",
            key,
        ).fetchone()
        runs.append(
            {
                "run": run["id"],
                "state": run["state"],
                "legacy": legacy,
                "events": events,
                "model_receipts": receipts,
                "error": terminal["text"] if terminal and run["state"] == "failed" else None,
            }
        )
    return runs
