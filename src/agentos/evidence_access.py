"""Recheck access before replaying retained observations on the native path."""

import asyncio
import json
import sqlite3
import time

import httpx

from .mcp_connections import execution_grant, server, stored_grant
from .store import Problem, Row, Store, mcp_execution_member


def current_grant(store: Store, server: str, member: str) -> str | None:
    """Check the stored grant without refreshing it or requesting new privileges."""
    try:
        grant, revision = stored_grant(store, server, member)
        if grant.get("access_token") and grant.get("expires_at", float("inf")) > time.time():
            return revision
    except (Problem, TypeError, ValueError):
        pass
    return None


def _sources(store: Store, run: Row) -> list[sqlite3.Row]:
    """Fail closed if an old observation in this checkpoint is no longer visible.

    History can also contain derived notes or a child deliverable. Filtering the
    corresponding ToolMessage alone cannot make that history safe to replay.
    """
    member = mcp_execution_member(run)
    with store.connection() as db:
        sources: list[sqlite3.Row] = db.execute(
            """WITH origins(id) AS (
                 SELECT id FROM runs WHERE task=? AND ws=?
                 UNION SELECT value FROM json_each(?)
                 UNION SELECT j.value FROM runs r JOIN run_harness_policy p ON p.run=r.id
                   JOIN json_each(p.sources) j WHERE r.task=? AND r.ws=?
               )
               SELECT DISTINCT t.active AND (g.receipt IS NULL OR
                       (g.member=? AND ro.tool IS NOT NULL)) AS active,
                       t.server, s.auth, g.revision
                 FROM origins o JOIN tool_calls c ON c.run=o.id
                 LEFT JOIN mcp_read_scopes g ON g.receipt=c.seq
                 LEFT JOIN mcp_tools t ON t.id=c.name
                 LEFT JOIN mcp_readonly_tools ro ON ro.tool=t.id
                 LEFT JOIN mcp_servers s ON s.id=t.server AND s.ws=?
                WHERE NOT c.framework AND c.status='completed' AND c.name GLOB 'mcp_*'
                UNION ALL
               SELECT DISTINCT t.active AND ro.tool IS NOT NULL AND g.member=?
                       AND g.revision IS NOT NULL AND x.status='completed' AND NOT x.framework
                       AND x.name IN (SELECT value FROM json_each(?)), t.server, s.auth, g.revision
                 FROM origins o JOIN tool_calls c ON c.run=o.id
                 LEFT JOIN tool_calls x ON x.seq=json_extract(c.args,'$.source_receipt')
                 LEFT JOIN mcp_read_scopes g ON g.receipt=x.seq
                 LEFT JOIN mcp_tools t ON t.id=x.name
                 LEFT JOIN mcp_readonly_tools ro ON ro.tool=t.id
                 LEFT JOIN mcp_servers s ON s.id=t.server AND s.ws=?
                WHERE c.framework AND c.name='read_shared_evidence' AND c.status='completed'
                  AND json_extract(c.args,'$.source_receipt') IS NOT NULL
                UNION ALL
               SELECT 0, NULL, NULL, NULL
                 FROM origins o JOIN tool_calls c ON c.run=o.id
                 JOIN runs r ON r.id=o.id JOIN tasks t ON t.id=r.task
                WHERE c.framework AND c.status='completed' AND c.name='read_file'
                  AND json_extract(c.args,'$.skill') IS NOT NULL
                  AND NOT EXISTS(
                    SELECT 1 FROM version_skills v JOIN skill_releases s ON v.release=s.id
                     WHERE v.agent=t.agent_id AND v.version=t.version AND s.ws=t.ws
                       AND s.name=json_extract(c.args,'$.skill')
                       AND s.version=json_extract(c.args,'$.skill_version')
                  )""",
            (
                run["task"],
                run["ws"],
                json.dumps(run.get("evidence_runs", [])),
                run["task"],
                run["ws"],
                member,
                run["ws"],
                member,
                json.dumps(run.get("tools", [])),
                run["ws"],
            ),
        ).fetchall()
    return sources


def _due(store: Store, run: Row) -> set[str]:
    member = mcp_execution_member(run)
    due: set[str] = set()
    for row in _sources(store, run):
        if not row["active"] or not row["auth"]:
            return set()
        if row["auth"] != "oauth":
            continue
        grant, revision = stored_grant(store, row["server"], member)
        if row["revision"] and revision != row["revision"]:
            return set()
        if grant.get("refresh_token") and grant.get("expires_at", float("inf")) <= time.time() + 15:
            due.add(row["server"])
    return due


async def renew_evidence(store: Store, run: Row) -> bool:
    """Renew outside transactions. The caller still checks current access under its lock."""
    try:
        due = await asyncio.to_thread(_due, store, run)
        for sid in due:
            srv = await asyncio.to_thread(server, store, run["ws"], sid)
            await execution_grant(store, srv, mcp_execution_member(run))
        return bool(due)
    except (Problem, httpx.HTTPError, KeyError, TypeError, ValueError):
        # An expired grant remains unusable even if the issuer is temporarily offline.
        return False


async def ensure_evidence(store: Store, run: Row) -> bool:
    await renew_evidence(store, run)
    return await asyncio.to_thread(evidence_available, store, run)


def evidence_available(store: Store, run: Row) -> bool:
    member = mcp_execution_member(run)
    for row in _sources(store, run):
        if not row["active"] or not row["auth"]:
            return False
        grant = (
            "anonymous"
            if row["auth"] == "anonymous"
            else current_grant(store, row["server"], member)
        )
        if not grant or (row["revision"] is not None and grant != row["revision"]):
            return False
    return True
