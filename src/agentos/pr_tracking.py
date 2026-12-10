"""Persist PR subscriptions separately from model runs and poll under the member's identity."""

import asyncio
import json
import os
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken

from .execution_log import record
from .store import Problem, Row, Store, one

_PR = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9][0-9]{0,9})/?", re.ASCII)


def github_api() -> str:
    local = os.getenv("AGENTOS_GITHUB_TEST_API")
    if local:
        parsed = urlsplit(local)
        if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise Problem(422, "invalid_fixture_url")
        return local.rstrip("/")
    return "https://api.github.com"


def poll_clock() -> float:
    clock = os.getenv("AGENTOS_GITHUB_TEST_CLOCK")
    if clock and os.getenv("AGENTOS_GITHUB_TEST_API"):
        return float(Path(clock).read_text())
    return time.time()


def _cipher() -> Fernet:
    key = os.getenv("AGENTOS_CREDENTIAL_KEY")
    if not key:
        raise Problem(503, "credential_key_missing")
    try:
        return Fernet(key)
    except ValueError as exc:
        raise Problem(503, "credential_key_invalid") from exc


def save_sync_token(store: Store, user: Row, token: str, refresh_token: str | None = None) -> None:
    secret = _cipher().encrypt(
        json.dumps({"access_token": token, "refresh_token": refresh_token}).encode()
    )
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO github_sync_connections VALUES (?,?,?)
            ON CONFLICT(ws,member) DO UPDATE SET credential=excluded.credential""",
            (user["ws"], user["id"], secret),
        )
        db.execute(
            """UPDATE pr_tracks SET pause=NULL, next_due=0,lease=NULL,lease_until=NULL
                      WHERE ws=? AND sync_owner=?""",
            (user["ws"], user["id"]),
        )


def sync_grant(encrypted: bytes) -> Row:
    raw = _cipher().decrypt(encrypted).decode()
    return json.loads(raw) if raw.startswith("{") else {"access_token": raw}


async def renew_sync(
    store: Store, client: httpx.AsyncClient, ws: str, member: str, encrypted: bytes
) -> tuple[str, bytes]:
    grant = sync_grant(encrypted)
    client_id = os.getenv("AGENTOS_GITHUB_SYNC_CLIENT_ID")
    client_secret = os.getenv("AGENTOS_GITHUB_SYNC_CLIENT_SECRET")
    if not grant.get("refresh_token") or not client_id or not client_secret:
        raise Problem(409, "sync_connection_required")
    base = github_api() if os.getenv("AGENTOS_GITHUB_TEST_API") else "https://github.com"
    reply = await client.post(
        base + "/login/oauth/access_token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": grant["refresh_token"],
        },
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    reply.raise_for_status()
    updated = reply.json()
    if not updated.get("access_token"):
        raise Problem(409, "sync_connection_required")
    new_secret = _cipher().encrypt(
        json.dumps(
            {
                "access_token": updated["access_token"],
                "refresh_token": updated.get("refresh_token", grant["refresh_token"]),
            }
        ).encode()
    )

    def persist() -> tuple[str, bytes]:
        with store.connection(True) as db:
            if db.execute(
                "UPDATE github_sync_connections SET credential=? WHERE ws=? AND member=? AND credential=?",
                (new_secret, ws, member, encrypted),
            ).rowcount:
                return updated["access_token"], new_secret
            row = one(
                db,
                "SELECT credential FROM github_sync_connections WHERE ws=? AND member=?",
                (ws, member),
            )
            return sync_grant(row["credential"])["access_token"], row["credential"]

    return await asyncio.to_thread(persist)


def track(
    store: Store, run: Row, pr_url: str | None = None, interval_minutes: int | None = None
) -> Row:
    if interval_minutes is not None and (
        type(interval_minutes) is not int or not 1 <= interval_minutes <= 2**31 - 1
    ):
        raise Problem(422, "invalid_interval")
    match = _PR.fullmatch(pr_url) if pr_url else None
    if pr_url and (not match or any(s in {".", ".."} for s in match[1].split("/"))):
        raise Problem(422, "invalid_pull_request")
    with store.connection(True) as db:
        if not store._holds_lease(db, run):
            raise Problem(409, "superseded")
        member = run["author"]
        task = db.execute(
            """SELECT t.* FROM tasks t JOIN effective_task_members m ON m.task=t.id
                             WHERE t.id=? AND t.ws=? AND m.member=?""",
            (run["task"], run["ws"], member),
        ).fetchone()
        if task is None:
            raise Problem(403, "access_denied")
        if match:
            repo, number = match[1].lower(), int(match[2])
            existing = db.execute(
                """SELECT * FROM pr_tracks
                WHERE ws=? AND router=? AND repo=? AND number=?""",
                (run["ws"], task["router_id"], repo, number),
            ).fetchone()
        else:
            rows = db.execute(
                "SELECT * FROM pr_tracks WHERE task=? LIMIT 2", (task["id"],)
            ).fetchall()
            if len(rows) != 1:
                raise Problem(422, "specify_pull_request_url")
            existing = rows[0]
            repo, number = existing["repo"], existing["number"]
        if existing is None:
            connected = db.execute(
                "SELECT 1 FROM github_sync_connections WHERE ws=? AND member=?", (run["ws"], member)
            ).fetchone()
            track_id = db.execute(
                """INSERT INTO pr_tracks
                (ws,router,task,source_run,publisher,sync_owner,repo,number,interval_minutes,next_due,pause)
                VALUES (?,?,?,?,?,?,?,?,?,0,?)""",
                (
                    run["ws"],
                    task["router_id"],
                    task["id"],
                    run["id"],
                    member,
                    member,
                    repo,
                    number,
                    interval_minutes or 1,
                    None if connected else "sync_connection_required",
                ),
            ).lastrowid
        else:
            track_id = existing["id"]
            if not db.execute(
                "SELECT 1 FROM effective_task_members WHERE task=? AND member=?",
                (existing["task"], member),
            ).fetchone():
                raise Problem(403, "access_denied")
            if interval_minutes is not None and interval_minutes != existing["interval_minutes"]:
                if member not in (existing["publisher"], existing["sync_owner"]):
                    raise Problem(403, "access_denied")
                db.execute(
                    """UPDATE pr_tracks SET interval_minutes=?,next_due=CASE
                    WHEN last_sync IS NULL THEN next_due ELSE last_sync + 60 * ? END WHERE id=?""",
                    (interval_minutes, interval_minutes, track_id),
                )
        row = db.execute(
            """SELECT t.thread_id,p.interval_minutes,p.pause FROM pr_tracks p
            JOIN tasks t ON t.id=p.task WHERE p.id=?""",
            (track_id,),
        ).fetchone()
        return {"pr_url": f"https://github.com/{repo}/pull/{number}", **dict(row)}


@dataclass
class PollBatch:
    events: list[tuple[str, str]]
    cursors: dict[str, float]


class GitHubPoller:
    def __init__(self, store: Store, http: httpx.AsyncClient):
        self.store = store
        self.http = http

    def claim(self) -> Row | None:
        now = time.time()
        with self.store.connection(True) as db:
            row = db.execute(
                """SELECT p.*,c.credential FROM pr_tracks p
                JOIN github_sync_connections c ON c.ws=p.ws AND c.member=p.sync_owner
                WHERE p.pause IS NULL AND p.next_due<=? AND (p.lease IS NULL OR p.lease_until<?)
                ORDER BY p.next_due,p.id LIMIT 1""",
                (poll_clock(), now),
            ).fetchone()
            if row is None:
                return None
            lease = uuid4().hex
            db.execute(
                "UPDATE pr_tracks SET lease=?,lease_until=? WHERE id=?",
                (lease, now + 120, row["id"]),
            )
            cursors = dict(db.execute(
                "SELECT feed,updated_at FROM pr_comment_cursors WHERE track=?", (row["id"],)
            ))
            return dict(row) | {"lease": lease, "poll_started": poll_clock(), "cursors": cursors}

    async def read(self, row: Row) -> PollBatch:
        grant = sync_grant(row["credential"])
        try:
            return await self.read_events(row, grant["access_token"])
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401 or not grant.get("refresh_token"):
                raise
        # GitHub App user tokens are renewed with the Sync application's client.
        token, _ = await renew_sync(
            self.store, self.http, row["ws"], row["sync_owner"], row["credential"]
        )
        return await self.read_events(row, token)

    async def read_events(self, row: Row, token: str) -> PollBatch:
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        repo, number = row["repo"], row["number"]
        root = f"{github_api()}/repos/{repo}"
        url = f"https://github.com/{repo}/pull/{number}"
        response = await self.http.get(
            f"{root}/pulls/{number}", headers=headers, follow_redirects=False
        )
        response.raise_for_status()
        pr = response.json()
        sha = pr["head"]["sha"]
        events = [(f"head:{sha}", f"{pr['title']} · {sha}\n{url}")]

        def seen_head() -> bool:
            with self.store.connection() as db:
                return (
                    db.execute(
                        "SELECT 1 FROM pr_seen WHERE track=? AND identity=?",
                        (row["id"], f"head:{sha}"),
                    ).fetchone()
                    is not None
                )

        if not await asyncio.to_thread(seen_head):
            async for commit in self.pages(f"{root}/pulls/{number}/commits", headers):
                rev = commit["sha"]
                events.append(
                    (f"head:{rev}", f"{commit['commit']['message']}\n{url}/commits/{rev}")
                )
        cursors: dict[str, float] = {}
        for feed in ("issues", "pulls"):
            cursor = row["cursors"].get(feed, row["last_sync"])
            since = datetime.fromtimestamp(cursor - 1, UTC).isoformat() if cursor is not None else None
            async for comment in self.pages(f"{root}/{feed}/{number}/comments", headers, since):
                updated = datetime.fromisoformat(comment["updated_at"])
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=UTC)
                stamp = updated.timestamp()
                cursor = max(cursor, stamp) if cursor is not None else stamp
                identity = f"{feed}:{comment['id']}:{comment['updated_at']}"
                events.append(
                    (
                        identity,
                        f"{comment['user']['login']}: {comment['body']}\n{comment['html_url']}",
                    )
                )
            cursors[feed] = cursor if cursor is not None else row["poll_started"]
        return PollBatch(events, cursors)

    async def pages(
        self, url: str, headers: dict[str, str], since: str | None = None
    ) -> AsyncIterator[Row]:
        endpoint = httpx.URL(url)
        params = {"per_page": "100"}
        if since:
            params["since"] = since
        page: httpx.URL | None = endpoint.copy_merge_params(params)
        while page:
            response = await self.http.get(page, headers=headers, follow_redirects=False)
            response.raise_for_status()
            for item in response.json():
                yield item
            link = response.links.get("next")
            page = httpx.URL(link["url"]) if link else None
            if page and page.copy_with(query=None) != endpoint:
                raise ValueError("unexpected pagination target")

    def finish(
        self,
        row: Row,
        events: list[tuple[str, str]],
        pause: str | None,
        delay: float,
        success: bool,
        cursors: dict[str, float] | None = None,
    ) -> None:
        now = time.time()
        with self.store.connection(True) as db:
            current = db.execute(
                "SELECT * FROM pr_tracks WHERE id=? AND lease=?", (row["id"], row["lease"])
            ).fetchone()
            if current is None:
                return
            for identity, message in events:
                if db.execute(
                    "INSERT OR IGNORE INTO pr_seen VALUES (?,?)", (row["id"], identity)
                ).rowcount:
                    message_id = db.execute(
                        "INSERT INTO messages(task,run,role,text,created) VALUES (?,?,'external',?,?)",
                        (row["task"], row["source_run"], message, now),
                    ).lastrowid
                    if not identity.startswith("head:"):
                        body = message.partition(": ")[2].rsplit("\n", 1)[0]
                        state = (
                            "pending"
                            if re.search(r"(?<!\w)@agent\b", body, re.IGNORECASE)
                            else "available"
                        )
                        db.execute(
                            "INSERT INTO pr_actions(message,track,state) VALUES(?,?,?)",
                            (message_id, row["id"], state),
                        )
                    record(db, row["source_run"], "pr_update", {"source": identity})
            if success and cursors:
                db.executemany(
                    """INSERT INTO pr_comment_cursors(track,feed,updated_at) VALUES(?,?,?)
                       ON CONFLICT(track,feed) DO UPDATE SET updated_at=excluded.updated_at""",
                    [(row["id"], feed, cursor) for feed, cursor in cursors.items()],
                )
            if pause:
                record(db, row["source_run"], "pr_sync_paused", {"reason": pause})
            db.execute(
                """UPDATE pr_tracks SET pause=?,lease=NULL,lease_until=NULL,next_due=?,
                last_sync=CASE WHEN ? THEN ? ELSE last_sync END WHERE id=?""",
                (
                    pause,
                    poll_clock() + max(current["interval_minutes"] * 60, delay),
                    success,
                    row["poll_started"],
                    row["id"],
                ),
            )

    async def once(self) -> bool:
        row = await asyncio.to_thread(self.claim)
        if row is None:
            return False
        batch = PollBatch([], {})
        pause = None
        delay = 0.0
        success = False
        try:
            batch = await self.read(row)
            success = True
        except httpx.HTTPStatusError as exc:
            headers = exc.response.headers
            if headers.get("retry-after", "").isdigit():
                delay = float(headers["retry-after"])
            elif (
                headers.get("x-ratelimit-remaining") == "0"
                and headers.get("x-ratelimit-reset", "").isdigit()
            ):
                delay = float(headers["x-ratelimit-reset"]) - time.time()
            elif exc.response.status_code in (401, 403, 404):
                pause = "sync_access_required"
        except (InvalidToken, Problem):
            pause = "sync_connection_required"
        except (httpx.RequestError, ValueError, KeyError):
            pass
        await asyncio.to_thread(self.finish, row, batch.events, pause, delay, success, batch.cursors)
        return True

    async def serve(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            if await self.once():
                continue
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except TimeoutError:
                pass
