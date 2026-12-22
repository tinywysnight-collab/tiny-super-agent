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
