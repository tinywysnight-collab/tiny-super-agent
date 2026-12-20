"""Browser consent is durable across API requests and Worker leases."""

import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
)

from .crypto import cipher as _cipher
from .mcp_connections import assert_server_unchanged, endpoint, server_fingerprint, session
from .store import Problem, Row, Store, one, uid


async def metadata(client: httpx.AsyncClient, urls: list[str]) -> Row:
    for url in urls:
        response = await client.get(endpoint(url))
        if response.is_success:
            body: Row = response.json()
            return body
    raise Problem(422, "mcp_discovery_failed")


async def start(store: Store, srv: Row, user: Row, thread: str, question: str | None) -> str:
    if srv["auth"] != "oauth":
        raise Problem(422, "invalid_auth_mode")
    snapshot = server_fingerprint(srv)
    if thread:
        def _validate_thread_wait() -> None:
            with store.connection() as db:
                t_row = one(
                    db,
                    "SELECT id, ws, owner, agent_id, question_id FROM tasks WHERE thread_id = %s AND ws = %s",
                    (thread, user["ws"]),
                )
                if not store._can_access_task_row(
                    db, user, str(t_row["id"]), str(t_row["ws"]), str(t_row["owner"])
                ):
                    raise Problem(404, "not_found")
                if not question:
                    return
                wait_row = db.execute(
                    """SELECT w.question, w.task, COALESCE(w.agent_id, t.agent_id) AS eff_agent
                       FROM mcp_waits w
                       JOIN tasks t ON t.id = w.task
                       WHERE w.member = %s AND w.server = %s AND t.id = %s
                         AND w.question = %s AND NOT w.invalidated""",
                    (user["id"], srv["id"], t_row["id"], question),
                ).fetchone()
                if wait_row is None:
                    raise Problem(409, "stale_question")
                active_qs = {
                    str(q["question_id"])
                    for q in store._active_pending_questions(
                        db, str(wait_row["task"]), agent_id=str(wait_row["eff_agent"])
                    )
                    if q.get("question_id")
                }
                if t_row.get("question_id"):
                    active_qs.add(str(t_row["question_id"]))
                if question not in active_qs:
                    raise Problem(409, "stale_question")

        await asyncio.to_thread(_validate_thread_wait)
    root = srv["url"]
    origin = urlsplit(root)
    async with httpx.AsyncClient(timeout=15) as client:
        resource = await metadata(
            client, build_protected_resource_metadata_discovery_urls(None, root)
        )
        issuer = endpoint(resource["authorization_servers"][0])
        discovery = await metadata(
            client, build_oauth_authorization_server_metadata_discovery_urls(issuer, root)
        )
    if discovery["issuer"].rstrip("/") != issuer.rstrip("/"):
        raise Problem(422, "mcp_discovery_failed")
    if str(resource.get("resource", root)).rstrip("/") != root.rstrip("/"):
        raise Problem(422, "mcp_discovery_failed")
    token_url = endpoint(discovery["token_endpoint"])
    auth_url = endpoint(discovery["authorization_endpoint"])
    pinned = srv.get("issuer")
    if pinned and issuer.rstrip("/") != pinned.rstrip("/"):
        raise Problem(422, "mcp_discovery_failed")
    trusted_origin = urlsplit(pinned) if pinned else origin
    if origin.hostname == "api.githubcopilot.com":
        trusted_origin = urlsplit("https://github.com")
    if srv.get("client_secret") and (
        (urlsplit(token_url).scheme, urlsplit(token_url).netloc)
        != (trusted_origin.scheme, trusted_origin.netloc)
        or urlsplit(token_url).netloc != urlsplit(issuer).netloc
        or (
            origin.hostname == "api.githubcopilot.com" and urlsplit(issuer).hostname != "github.com"
        )
    ):
        raise Problem(422, "mcp_discovery_failed")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )

    def persist() -> None:
        with store.connection(True) as db:
            assert_server_unchanged(db, srv["id"], snapshot)
            now = time.time()
            db.execute("DELETE FROM mcp_consents WHERE expires <= %s", (now,))
            if question:
                wait_row = one(
                    db,
                    """SELECT w.question, w.task, t.ws, t.owner, t.question_id,
                              COALESCE(w.agent_id, t.agent_id) AS eff_agent
                       FROM mcp_waits w
                       JOIN tasks t ON t.id = w.task
                       WHERE w.member = %s AND w.server = %s AND t.thread_id = %s
                         AND w.question = %s AND NOT w.invalidated""",
                    (user["id"], srv["id"], thread, question),
                )
                if not store._can_access_task_row(
                    db, user, str(wait_row["task"]), str(wait_row["ws"]), str(wait_row["owner"])
                ):
                    raise Problem(404, "not_found")
                active_qs = {
                    str(q["question_id"])
                    for q in store._active_pending_questions(
                        db, str(wait_row["task"]), agent_id=str(wait_row["eff_agent"])
                    )
                    if q.get("question_id")
                }
                if wait_row.get("question_id"):
                    active_qs.add(str(wait_row["question_id"]))
                if question not in active_qs:
                    raise Problem(404, "not_found")
            db.execute(
                """INSERT INTO mcp_consents (
                       state, server, member, verifier, token_url, resource, thread, question, expires
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    state,
                    srv["id"],
                    user["id"],
                    _cipher().encrypt(verifier.encode()),
                    token_url,
                    root,
                    thread,
                    question,
                    now + 600,
                ),
            )

    await asyncio.to_thread(persist)
    params = {
        "response_type": "code",
        "client_id": srv["client_id"],
        "redirect_uri": srv["callback"],
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": root,
    }
    if srv.get("scope"):
        params["scope"] = srv["scope"]
    return auth_url + "?" + urlencode(params)


async def exchange(srv: Row, url: str, data: dict[str, str]) -> Row:
    data = data | {"client_id": srv["client_id"]}
    if srv["client_secret"]:
        data["client_secret"] = _cipher().decrypt(bytes(srv["client_secret"])).decode()
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(url, data=data, headers={"Accept": "application/json"})
    if response.status_code >= 500 or response.status_code == 429:
        raise Problem(502, "mcp_request_failed")
    if not response.is_success:
        raise Problem(409, "mcp_connection_required")
    grant: Row = response.json()
    if not grant.get("access_token"):
        raise Problem(409, "mcp_connection_required")
    if "expires_in" in grant:
        grant["expires_at"] = time.time() + int(grant["expires_in"])
    return grant | {"token_url": url}


async def complete(store: Store, user: Row, state: str, code: str) -> str:
    def lookup() -> tuple[Row, Row]:
        with store.connection() as db:
            attempt_row = one(
                db,
                "SELECT * FROM mcp_consents WHERE state = %s AND member = %s AND expires > %s",
                (state, user["id"], time.time()),
            )
            srv_row = one(
                db,
                """SELECT s.*, o.issuer, o.scope
                   FROM mcp_servers s
                   LEFT JOIN mcp_oauth_settings o ON s.id = o.server
                   WHERE s.ws = %s AND s.id = %s""",
                (user["ws"], attempt_row["server"]),
            )
            return attempt_row, srv_row

    attempt, srv = await asyncio.to_thread(lookup)
    if (
        not bytes(attempt["verifier"])
        or srv["deleted"]
        or srv["auth"] != "oauth"
        or srv["url"] != attempt["resource"]
    ):
        raise Problem(409, "mcp_server_changed")
    snapshot = server_fingerprint(srv)
    grant = await exchange(
        srv,
        attempt["token_url"],
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": _cipher().decrypt(bytes(attempt["verifier"])).decode(),
            "redirect_uri": srv["callback"],
            "resource": attempt["resource"],
        },
    )

    login = grant.get("login")
    if not login and urlsplit(srv["url"]).hostname == "api.githubcopilot.com":
        # Keep the token at its MCP resource when resolving the provider identity.
        try:
            async with session(srv["url"], grant["access_token"]) as (remote, _guidance):
                profile = await remote.call_tool("get_me", {})
                if not profile.isError:
                    value = profile.structuredContent
                    if not value and profile.content and profile.content[0].type == "text":
                        value = json.loads(profile.content[0].text)
                    if isinstance(value, dict):
                        login = value.get("login")
        except (Problem, ValueError):
            login = None

    def commit() -> None:
        with store.connection(True) as db:
            assert_server_unchanged(db, srv["id"], snapshot)
            if not db.execute(
                "DELETE FROM mcp_consents WHERE state = %s AND member = %s AND expires > %s",
                (state, user["id"], time.time()),
            ).rowcount:
                raise Problem(409, "stale_question")
            db.execute(
                """INSERT INTO mcp_credentials (server, member, secret, revision)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (server, member) DO UPDATE
                   SET secret = EXCLUDED.secret, revision = EXCLUDED.revision""",
                (srv["id"], user["id"], _cipher().encrypt(json.dumps(grant).encode()), uid()),
            )
            db.execute(
                "DELETE FROM mcp_accounts WHERE server = %s AND member = %s",
                (srv["id"], user["id"]),
            )
            if isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", login):
                db.execute(
                    "INSERT INTO mcp_accounts (server, member, login) VALUES (%s, %s, %s)",
                    (srv["id"], user["id"], login),
                )
            if attempt["question"]:
                wait = db.execute(
                    "SELECT invalidated FROM mcp_waits WHERE question = %s AND server = %s AND member = %s",
                    (attempt["question"], srv["id"], user["id"]),
                ).fetchone()
                if wait is None or wait["invalidated"]:
                    raise Problem(409, "stale_question")
                store.enqueue(
                    user,
                    "Connection authorized",
                    state,
                    thread=attempt["thread"],
                    question=attempt["question"],
                    consent=True,
                    transaction=db,
                )

    await asyncio.to_thread(commit)
    return str(attempt["thread"])


async def refresh(
    store: Store,
    srv: Row,
    member: str,
    grant: Row,
    revision: str,
    *,
    expected: tuple[object, ...] | None = None,
) -> Row:
    if not grant.get("refresh_token"):
        raise Problem(409, "mcp_connection_required")
    snapshot = expected if expected is not None else server_fingerprint(srv)
    updated = await exchange(
        srv,
        grant["token_url"],
        {
            "grant_type": "refresh_token",
            "refresh_token": grant["refresh_token"],
            "resource": srv["url"],
        },
    )
    updated.setdefault("refresh_token", grant["refresh_token"])

    def commit() -> None:
        with store.connection(True) as db:
            assert_server_unchanged(db, srv["id"], snapshot)
            if not db.execute(
                """UPDATE mcp_credentials SET secret = %s, revision = %s
                   WHERE server = %s AND member = %s AND revision = %s""",
                (
                    _cipher().encrypt(json.dumps(updated).encode()),
                    uid(),
                    srv["id"],
                    member,
                    revision,
                ),
            ).rowcount:
                raise Problem(409, "mcp_connection_required")

    await asyncio.to_thread(commit)
    return updated
