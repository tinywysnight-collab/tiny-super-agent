"""Authenticated workspace endpoints for inbound event Channels."""

import json
from collections.abc import Callable
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from .channels import (
    authorized_repos_for_user,
    is_valid_ascii_token,
    load_channel_map,
    normalize_repo,
    normalize_trigger,
    poll_clock,
)
from .crypto import encrypt_secret
from .db import TxConn, jsonb
from .store import Problem, Row, Store, uid

ChannelName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Id = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
ChannelEventType = Literal["pr_mention", "issue_mention"]
CHANNEL_FEEDS = ("items", "issue_comments", "pull_comments")


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _default_events() -> list[ChannelEventType]:
    return ["pr_mention", "issue_mention"]


class ChannelCreate(_Payload):
    provider: Literal["github"] = "github"
    name: ChannelName
    agent_id: Id
    trigger_handle: str = Field(min_length=1, max_length=65)
    events: list[ChannelEventType] = Field(default_factory=_default_events)
    repositories: list[str] = Field(min_length=1, max_length=100)
    token: SecretStr = Field(min_length=1, max_length=4096)
    interval_seconds: int = Field(default=60, ge=1, le=86400)
    enabled: bool = True


class ChannelUpdate(_Payload):
    provider: Literal["github"] = "github"
    name: ChannelName
    agent_id: Id
    trigger_handle: str = Field(min_length=1, max_length=65)
    events: list[ChannelEventType] = Field(default_factory=_default_events)
    repositories: list[str] = Field(min_length=1, max_length=100)
    token: SecretStr | None = Field(default=None, max_length=4096)
    interval_seconds: int = Field(default=60, ge=1, le=86400)
    enabled: bool = True


def _dedupe_repos(repos: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in repos:
        norm = normalize_repo(raw)
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
    if not result:
        raise Problem(422, "invalid_channel_repository")
    return result


def _dedupe_events(events: list[ChannelEventType]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for ev in events:
        if ev not in seen:
            seen.add(ev)
            result.append(ev)
    return result


def _as_str_list(val: object) -> list[str]:
    if isinstance(val, list):
        return [str(x) for x in val]
    return [str(x) for x in json.loads(str(val))]


def _format_channel(row: Row, repos: list[str] | None = None) -> Row:
    raw_repos = repos if repos is not None else _as_str_list(row["repositories"])
    return {
        "id": str(row["id"]),
        "provider": str(row["provider"]),
        "name": str(row["name"]),
        "agent_id": str(row["agent_id"]),
        "agent_name": str(row["agent_name"]),
        "trigger_handle": str(row["trigger_handle"]),
        "events": _as_str_list(row["events"]),
        "repositories": list(raw_repos),
        "interval_seconds": int(row["interval_seconds"]),
        "enabled": bool(row["enabled"]),
        "error": row["error"],
        "last_sync": row["last_sync"],
        "created": float(row["created"]),
        "has_secret": True,
    }


def _assert_repos_unique(
    db: TxConn, ws: str, repos: list[str], exclude_id: str | None = None
) -> None:
    db.execute("SELECT id FROM workspaces WHERE id = %s FOR UPDATE", (ws,))
    wanted = set(repos)
    rows = db.execute(
        "SELECT id, repositories FROM event_channels WHERE ws = %s",
        (ws,),
    ).fetchall()
    for row in rows:
        if exclude_id is not None and row["id"] == exclude_id:
            continue
        existing = set(_as_str_list(row["repositories"]))
        if wanted & existing:
            raise Problem(409, "channel_repo_in_use")


def mount_channel_routes(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["admin"]:
            raise Problem(403, "access_denied")
        return user

    @app.get("/api/channels")
    def list_channels(user: Annotated[Row, Depends(auth)]) -> Row:
        snap = load_channel_map()
        is_admin = bool(user["admin"])
        allowed_repos = (
            set() if is_admin else authorized_repos_for_user(snap, str(user["username"]))
        )
        with store.connection() as db:
            rows = db.execute(
                """SELECT c.*, a.display_name AS agent_name
                   FROM event_channels c
                   JOIN agents a ON a.id = c.agent_id
                   WHERE c.ws = %s
                   ORDER BY c.created ASC, c.id ASC""",
                (user["ws"],),
            ).fetchall()
        channels: list[Row] = []
        for row in rows:
            repos = _as_str_list(row["repositories"])
            if not is_admin:
                repos = [r for r in repos if r in allowed_repos]
                if not repos:
                    continue
            channels.append(_format_channel(row, repos=repos))
        payload: Row = {"channels": channels}
        if is_admin:
            payload.update(
                map_status=snap.status,
                map_error=snap.error,
                map_path=snap.path,
                mapped_users=len(snap.user_to_github),
                mapped_repositories=len(snap.repo_members),
            )
        return payload

    @app.post("/api/channels", status_code=201)
    def create_channel(body: ChannelCreate, user: Annotated[Row, Depends(admin)]) -> Row:
        trigger = normalize_trigger(body.trigger_handle)
        repos = _dedupe_repos(body.repositories)
        events = _dedupe_events(body.events)
        raw_token = body.token.get_secret_value().strip()
        if not is_valid_ascii_token(raw_token):
            raise Problem(422, "invalid_channel_secret")
        encrypted = encrypt_secret(raw_token, context="event_channels")
        channel_id = uid()
        secret_rev = uid()
        now = poll_clock()
        try:
            with store.connection(True) as db:
                _assert_repos_unique(db, str(user["ws"]), repos)
                agent = db.execute(
                    "SELECT id, display_name FROM agents WHERE ws = %s AND id = %s",
                    (user["ws"], body.agent_id),
                ).fetchone()
                if agent is None:
                    raise Problem(422, "invalid_agent")
                db.execute(
                    """INSERT INTO event_channels (
                           id, ws, provider, name, agent_id, trigger_handle, events, repositories,
                           secret, secret_revision, interval_seconds, enabled, error, next_due,
                           last_sync, lease, lease_until, created
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, NULL, NULL, NULL, %s)""",
                    (
                        channel_id,
                        user["ws"],
                        body.provider,
                        body.name,
                        body.agent_id,
                        trigger,
                        jsonb(events),
                        jsonb(repos),
                        encrypted,
                        secret_rev,
                        body.interval_seconds,
                        bool(body.enabled),
                        now,
                        now,
                    ),
                )
                db.executemany(
                    """INSERT INTO channel_cursors (channel, repo, feed, baseline_ts, cursor_ts)
                       VALUES (%s, %s, %s, %s, %s)""",
                    [
                        (channel_id, repo, feed, now, now)
                        for repo in sorted(repos)
                        for feed in sorted(CHANNEL_FEEDS)
                    ],
                )
                created_row = db.execute(
                    """SELECT c.*, a.display_name AS agent_name
                       FROM event_channels c
                       JOIN agents a ON a.id = c.agent_id
                       WHERE c.id = %s""",
                    (channel_id,),
                ).fetchone()
        except psycopg.IntegrityError as exc:
            raise Problem(409, "channel_name_in_use") from exc
        assert created_row is not None
        return _format_channel(created_row)

    @app.put("/api/channels/{channel_id}")
    def update_channel(
        channel_id: str, body: ChannelUpdate, user: Annotated[Row, Depends(admin)]
    ) -> Row:
        trigger = normalize_trigger(body.trigger_handle)
        repos = _dedupe_repos(body.repositories)
        events = _dedupe_events(body.events)
        raw_token = body.token.get_secret_value().strip() if body.token is not None else ""
        if body.token is not None and raw_token and not is_valid_ascii_token(raw_token):
            raise Problem(422, "invalid_channel_secret")
        rotated_secret = (
            encrypt_secret(raw_token, context="event_channels") if raw_token else None
        )
        rotated_rev = uid() if raw_token else None
        now = poll_clock()
        try:
            with store.connection(True) as db:
                _assert_repos_unique(db, str(user["ws"]), repos, exclude_id=channel_id)
                current = db.execute(
                    "SELECT * FROM event_channels WHERE ws = %s AND id = %s FOR UPDATE",
                    (user["ws"], channel_id),
                ).fetchone()
                if current is None:
                    raise Problem(404, "not_found")
                agent = db.execute(
                    "SELECT id FROM agents WHERE ws = %s AND id = %s",
                    (user["ws"], body.agent_id),
                ).fetchone()
                if agent is None:
                    raise Problem(422, "invalid_agent")
                old_repos = set(_as_str_list(current["repositories"]))
                new_repo_set = set(repos)
                added_repos = sorted(r for r in repos if r not in old_repos)
                removed_repos = sorted(old_repos - new_repo_set)

                secret = rotated_secret if rotated_secret is not None else bytes(current["secret"])
                secret_rev = (
                    rotated_rev if rotated_rev is not None else str(current["secret_revision"])
                )
                new_enabled = bool(body.enabled)
                if rotated_secret is not None or new_enabled:
                    new_error = None
                else:
                    new_error = current["error"]
                if rotated_secret is not None or (
                    new_enabled and (not current["enabled"] or current["error"] is not None)
                ):
                    next_due = now
                else:
                    next_due = float(current["next_due"])

                db.execute(
                    """UPDATE event_channels
                       SET provider = %s, name = %s, agent_id = %s, trigger_handle = %s,
                           events = %s, repositories = %s, secret = %s, secret_revision = %s,
                           interval_seconds = %s, enabled = %s, error = %s, next_due = %s,
                           lease = NULL, lease_until = NULL
                       WHERE ws = %s AND id = %s""",
                    (
                        body.provider,
                        body.name,
                        body.agent_id,
                        trigger,
                        jsonb(events),
                        jsonb(repos),
                        secret,
                        secret_rev,
                        body.interval_seconds,
                        new_enabled,
                        new_error,
                        next_due,
                        user["ws"],
                        channel_id,
                    ),
                )
                for repo in removed_repos:
                    db.execute(
                        "DELETE FROM channel_cursors WHERE channel = %s AND repo = %s",
                        (channel_id, repo),
                    )
                    db.execute(
                        """DELETE FROM channel_events
                           WHERE ws = %s AND provider = 'github' AND repo = %s
                             AND event_key LIKE 'retry_parent:%%' AND deferred_task IS NULL""",
                        (user["ws"], repo),
                    )
                if added_repos:
                    db.executemany(
                        """INSERT INTO channel_cursors (channel, repo, feed, baseline_ts, cursor_ts)
                           VALUES (%s, %s, %s, %s, %s)""",
                        [
                            (channel_id, repo, feed, now, now)
                            for repo in added_repos
                            for feed in sorted(CHANNEL_FEEDS)
                        ],
                    )
                updated_row = db.execute(
                    """SELECT c.*, a.display_name AS agent_name
                       FROM event_channels c
                       JOIN agents a ON a.id = c.agent_id
                       WHERE c.id = %s""",
                    (channel_id,),
                ).fetchone()
        except psycopg.IntegrityError as exc:
            raise Problem(409, "channel_name_in_use") from exc
        assert updated_row is not None
        return _format_channel(updated_row)

    @app.delete("/api/channels/{channel_id}")
    def delete_channel(channel_id: str, user: Annotated[Row, Depends(admin)]) -> Row:
        with store.connection(True) as db:
            db.execute("SELECT id FROM workspaces WHERE id = %s FOR UPDATE", (user["ws"],))
            current = db.execute(
                "SELECT repositories FROM event_channels WHERE ws = %s AND id = %s FOR UPDATE",
                (user["ws"], channel_id),
            ).fetchone()
            if current is None:
                raise Problem(404, "not_found")
            db.execute(
                "UPDATE event_channels SET lease = NULL, lease_until = NULL WHERE ws = %s AND id = %s",
                (user["ws"], channel_id),
            )
            db.execute(
                "DELETE FROM event_channels WHERE ws = %s AND id = %s",
                (user["ws"], channel_id),
            )
            for repo in sorted(_as_str_list(current["repositories"])):
                db.execute(
                    """DELETE FROM channel_events
                       WHERE ws = %s AND provider = 'github' AND repo = %s
                         AND event_key LIKE 'retry_parent:%%' AND deferred_task IS NULL""",
                    (user["ws"], repo),
                )
        return {"ok": True}
