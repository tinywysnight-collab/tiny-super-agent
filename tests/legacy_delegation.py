"""Recreate explicit pre-upgrade rows only in the named disposable task (schema preservation checks)."""

from __future__ import annotations

import re


def _historical_subagent_names(children: list[dict[str, object]]) -> dict[str, str]:
    used: set[str] = {"general-purpose"}
    out: dict[str, str] = {}
    for child in children:
        cid = str(child["id"])
        raw = re.sub(r"[^a-z0-9]+", "-", str(child.get("name") or cid).lower()).strip("-") or "sub"
        slug = raw
        idx = 2
        while slug in used:
            slug = f"{raw}-{idx}"
            idx += 1
        used.add(slug)
        out[cid] = slug
    return out


def historical_definition(store, parent, children):
    with store.connection(True) as db:
        db.executemany(
            """INSERT INTO version_delegates(agent, version, delegate)
               VALUES (%s, %s, %s) ON CONFLICT DO NOTHING""",
            [(parent["id"], parent["version"], child["id"]) for child in children],
        )


def historical_task(store, task, parent, children):
    historical_definition(store, parent, children)
    names = _historical_subagent_names(children)
    with store.connection(True) as db:
        db.executemany(
            """INSERT INTO task_delegate_versions(task, parent_agent, delegate, version, subagent_name)
               VALUES (%s,%s,%s,%s,%s)""",
            [(task["id"], parent["id"], c["id"], c["version"], names[c["id"]]) for c in children],
        )


def import_historical_pins(store, task, parent, children, path):
    """Exercise SQLite pin import on an existing synthetic workspace and task."""
    import sqlite3
    from contextlib import closing

    from agentos.db import assert_test_database_dsn
    from agentos.sqlite_import import import_sqlite_workspace

    assert_test_database_dsn(store.cfg.database)
    names = _historical_subagent_names(children)
    with closing(sqlite3.connect(path)) as src, src, store.connection() as db:
        src.executescript("""
            CREATE TABLE workspaces(id TEXT PRIMARY KEY);
            CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT, username TEXT, password TEXT, locale TEXT);
            CREATE TABLE version_delegates(agent TEXT, version INTEGER, delegate TEXT);
            CREATE TABLE task_delegate_versions(task TEXT, parent_agent TEXT, delegate TEXT,
                                                version INTEGER, subagent_name TEXT);
            INSERT INTO workspaces VALUES ('workspace');
        """)
        src.executemany(
            "INSERT INTO users VALUES (?,?,?,?,?)",
            [
                tuple(row.values())
                for row in db.execute(
                    "SELECT id,ws,username,password,locale FROM users ORDER BY seq"
                )
            ],
        )
        for child in children:
            src.execute(
                "INSERT INTO version_delegates VALUES (?,?,?)",
                (parent["id"], parent["version"], child["id"]),
            )
            src.execute(
                "INSERT INTO task_delegate_versions VALUES (?,?,?,?,?)",
                (task["id"], parent["id"], child["id"], child["version"], names[child["id"]]),
            )
    for _ in range(2):
        import_sqlite_workspace(store, path)
