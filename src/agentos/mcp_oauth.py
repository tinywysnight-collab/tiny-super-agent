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

from .mcp_connections import endpoint, server, session
from .pr_tracking import _cipher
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
    if thread:
        detail = await asyncio.to_thread(store.thread, user, thread)
        if question and detail["question_id"] != question:
            raise Problem(409, "stale_question")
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
            if question:
                one(
                    db,
                    """SELECT w.question FROM mcp_waits w JOIN tasks t ON t.id=w.task
                    WHERE w.member=? AND w.server=? AND t.thread_id=? AND t.question_id=w.question
                    AND w.question=?""",
                    (user["id"], srv["id"], thread, question),
                )
            db.execute(
                "INSERT INTO mcp_consents VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    state,
                    srv["id"],
                    user["id"],
                    _cipher().encrypt(verifier.encode()),
                    token_url,
                    root,
                    thread,
                    question,
                    time.time() + 600,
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
        data["client_secret"] = _cipher().decrypt(srv["client_secret"]).decode()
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
    def lookup() -> Row:
        with store.connection() as db:
            return one(
                db,
                "SELECT * FROM mcp_consents WHERE state=? AND member=? AND expires>?",
                (state, user["id"], time.time()),
            )

    attempt = await asyncio.to_thread(lookup)
    srv = await asyncio.to_thread(server, store, user["ws"], attempt["server"])
    grant = await exchange(
        srv,
        attempt["token_url"],
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": _cipher().decrypt(attempt["verifier"]).decode(),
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
            if not db.execute(
                "DELETE FROM mcp_consents WHERE state=? AND member=? AND expires>?",
                (state, user["id"], time.time()),
            ).rowcount:
                raise Problem(409, "stale_question")
            db.execute(
                """INSERT INTO mcp_credentials VALUES (?,?,?,?) ON CONFLICT(server,member)
                   DO UPDATE SET secret=excluded.secret,revision=excluded.revision""",
                (srv["id"], user["id"], _cipher().encrypt(json.dumps(grant).encode()), uid()),
            )
            db.execute(
                "DELETE FROM mcp_accounts WHERE server=? AND member=?", (srv["id"], user["id"])
            )
            if isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", login):
                db.execute("INSERT INTO mcp_accounts VALUES(?,?,?)", (srv["id"], user["id"], login))
            if attempt["question"]:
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


async def refresh(store: Store, srv: Row, member: str, grant: Row, revision: str) -> Row:
    if not grant.get("refresh_token"):
        raise Problem(409, "mcp_connection_required")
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
    # A refresh may rotate tokens, but must not silently change receipt authority.
    for key in ("scope", "login", "sub", "resource"):
        if key in grant:
            updated.setdefault(key, grant[key])
        if key in updated and updated[key] != grant.get(key):
            raise Problem(409, "mcp_connection_required")

    def commit() -> None:
        with store.connection(True) as db:
            row = db.execute(
                """SELECT c.secret FROM mcp_credentials c JOIN mcp_servers s ON s.id=c.server
                   WHERE c.server=? AND c.member=? AND c.revision=? AND s.auth='oauth'
                     AND s.ws=? AND s.url=? AND s.client_id IS ?""",
                (srv["id"], member, revision, srv["ws"], srv["url"], srv["client_id"]),
            ).fetchone()
            if not row:
                raise Problem(409, "mcp_connection_required")
            # Another Worker may have already rotated this grant during the exchange.
            if json.loads(_cipher().decrypt(row["secret"])) != grant:
                return
            db.execute(
                "UPDATE mcp_credentials SET secret=? WHERE server=? AND member=? AND revision=?",
                (_cipher().encrypt(json.dumps(updated).encode()), srv["id"], member, revision),
            )

    await asyncio.to_thread(commit)
    return updated
