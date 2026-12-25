"""Browser consent is durable across API requests and Worker leases."""

import asyncio
import json
import re
import secrets
import time
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from mcp.client.auth import OAuthFlowError, PKCEParameters
from mcp.client.auth.oauth2 import OAuthContext
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    issuers_match,
    validate_metadata_issuer,
)
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthMetadata,
    OAuthToken,
    ProtectedResourceMetadata,
)
from mcp.shared.auth_utils import (
    calculate_token_expiry,
    check_resource_allowed,
    resource_url_from_server_url,
)
from pydantic import AnyUrl, ValidationError

from .crypto import decrypt_secret, encrypt_secret
from .mcp_connections import (
    _classify_mcp_url,
    assert_server_unchanged,
    endpoint,
    mcp_http_client,
    server_fingerprint,
    session,
)
from .store import Problem, Row, Store, one, uid

TokenAuthMethod = Literal["none", "client_secret_post", "client_secret_basic"]


class _NoopTokenStorage:
    async def get_tokens(self) -> OAuthToken | None:
        return None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        return None

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        return None


_NOOP_STORAGE = _NoopTokenStorage()
MAX_OAUTH_RESPONSE_BYTES = 262_144


async def _read_bounded_json_dict(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    invalid_code: str,
    data: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Row | None]:
    try:
        async with client.stream(method, url, data=data, headers=headers) as response:
            status = response.status_code
            cl_raw = response.headers.get("content-length")
            if cl_raw is not None:
                try:
                    if int(cl_raw.split(",", 1)[0].strip()) > MAX_OAUTH_RESPONSE_BYTES:
                        raise Problem(502, invalid_code)
                except ValueError:
                    pass
            if not response.is_success:
                return status, None
            buf = bytearray()
            async for chunk in response.aiter_bytes():
                if not chunk:
                    continue
                buf.extend(chunk)
                if len(buf) > MAX_OAUTH_RESPONSE_BYTES:
                    raise Problem(502, invalid_code)
    except Problem:
        raise
    except httpx.TimeoutException as exc:
        raise Problem(504, "mcp_request_timeout") from exc
    except httpx.HTTPError as exc:
        raise Problem(502, "mcp_request_failed") from exc
    try:
        body = json.loads(buf.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise Problem(502, invalid_code) from exc
    if not isinstance(body, dict):
        raise Problem(502, invalid_code)
    return status, body


async def metadata(client: httpx.AsyncClient, urls: list[str]) -> Row:
    for url in urls:
        checked = endpoint(url)
        status, body = await _read_bounded_json_dict(
            client,
            "GET",
            checked,
            invalid_code="mcp_oauth_discovery_invalid",
        )
        if 200 <= status < 300 and body is not None:
            return body
    raise Problem(422, "mcp_discovery_failed")


def _select_token_auth_method(
    has_secret: bool, supported: list[str] | None
) -> TokenAuthMethod | None:
    if not has_secret:
        return "none"
    if supported is None:
        return None
    if "client_secret_basic" in supported:
        return "client_secret_basic"
    if "client_secret_post" in supported:
        return "client_secret_post"
    raise Problem(502, "mcp_oauth_discovery_invalid")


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
    root = endpoint(srv["url"])
    origin = urlsplit(root)
    pinned = str(srv.get("issuer") or "").strip()
    pinned_uses_direct = False
    if pinned:
        _, pinned_uses_direct = _classify_mcp_url(pinned, allow_loopback_redirect=False)

    _, root_uses_direct = _classify_mcp_url(root, allow_loopback_redirect=False)
    allow_direct_oauth = root_uses_direct or pinned_uses_direct
    async with mcp_http_client(timeout=15.0) as client:
        raw_resource = await metadata(
            client, build_protected_resource_metadata_discovery_urls(None, root)
        )
        try:
            prm = ProtectedResourceMetadata.model_validate(raw_resource)
        except ValidationError as exc:
            raise Problem(502, "mcp_oauth_discovery_invalid") from exc
        if not check_resource_allowed(
            requested_resource=resource_url_from_server_url(root),
            configured_resource=str(prm.resource),
        ):
            raise Problem(502, "mcp_oauth_discovery_invalid")
        raw_servers = raw_resource.get("authorization_servers")
        raw_issuer = (
            raw_servers[0].strip()
            if isinstance(raw_servers, list) and raw_servers and isinstance(raw_servers[0], str)
            else str(prm.authorization_servers[0])
        )
        if pinned and not issuers_match(raw_issuer, pinned):
            raise Problem(502, "mcp_oauth_discovery_invalid")
        if origin.hostname == "api.githubcopilot.com" and urlsplit(raw_issuer).hostname != "github.com":
            raise Problem(502, "mcp_oauth_discovery_invalid")
        issuer, issuer_uses_direct = _classify_mcp_url(raw_issuer, allow_loopback_redirect=False)
        if not allow_direct_oauth and issuer_uses_direct:
            raise Problem(502, "mcp_oauth_discovery_invalid")

        raw_discovery = await metadata(
            client, build_oauth_authorization_server_metadata_discovery_urls(issuer, root)
        )
        try:
            oauth_meta = OAuthMetadata.model_validate(raw_discovery)
            validate_metadata_issuer(oauth_meta, issuer)
        except (ValidationError, OAuthFlowError) as exc:
            raise Problem(502, "mcp_oauth_discovery_invalid") from exc
        raw_disc_issuer = raw_discovery.get("issuer")
        if isinstance(raw_disc_issuer, str) and not issuers_match(raw_disc_issuer.strip(), issuer):
            raise Problem(502, "mcp_oauth_discovery_invalid")

    raw_tok = raw_discovery.get("token_endpoint")
    raw_auth = raw_discovery.get("authorization_endpoint")
    token_url, tok_uses_direct = _classify_mcp_url(
        raw_tok.strip() if isinstance(raw_tok, str) else str(oauth_meta.token_endpoint),
        allow_loopback_redirect=False,
    )
    auth_url, auth_uses_direct = _classify_mcp_url(
        raw_auth.strip() if isinstance(raw_auth, str) else str(oauth_meta.authorization_endpoint),
        allow_loopback_redirect=False,
    )
    if not allow_direct_oauth and (tok_uses_direct or auth_uses_direct):
        raise Problem(502, "mcp_oauth_discovery_invalid")
    trusted_origin = urlsplit(pinned) if pinned else origin
    if origin.hostname == "api.githubcopilot.com":
        trusted_origin = urlsplit("https://github.com")
    if srv.get("client_secret") and (
        (urlsplit(token_url).scheme, urlsplit(token_url).netloc)
        != (trusted_origin.scheme, trusted_origin.netloc)
        or urlsplit(token_url).netloc != urlsplit(issuer).netloc
    ):
        raise Problem(502, "mcp_oauth_discovery_invalid")

    token_auth_method = _select_token_auth_method(
        bool(srv.get("client_secret")), oauth_meta.token_endpoint_auth_methods_supported
    )
    pkce = PKCEParameters.generate()
    state = secrets.token_urlsafe(32)
    consent_secret = json.dumps({"v": pkce.code_verifier, "m": token_auth_method})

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
                    encrypt_secret(consent_secret, context="mcp_consents"),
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
        "code_challenge": pkce.code_challenge,
        "code_challenge_method": "S256",
        "resource": root,
    }
    if srv.get("scope"):
        params["scope"] = srv["scope"]
    auth_split = urlsplit(auth_url)
    existing_q = [
        (k, v)
        for k, v in parse_qsl(auth_split.query, keep_blank_values=True)
        if k not in params
    ]
    merged_q = urlencode([*existing_q, *params.items()])
    return urlunsplit((auth_split.scheme, auth_split.netloc, auth_split.path, merged_q, ""))


def _prepare_token_request(
    srv: Row,
    base_data: dict[str, str],
    method: TokenAuthMethod,
    decrypted_secret: str | None,
) -> tuple[dict[str, str], dict[str, str]]:
    cb_raw = str(srv.get("callback") or "").strip()
    redirect_uris = [AnyUrl(cb_raw)] if cb_raw else [AnyUrl("https://localhost/api/mcp/callback")]
    client_info = OAuthClientInformationFull(
        client_id=str(srv["client_id"]),
        client_secret=decrypted_secret if method != "none" else None,
        token_endpoint_auth_method=method,
        redirect_uris=redirect_uris,
    )
    ctx = OAuthContext(
        server_url=str(srv["url"]),
        client_metadata=client_info,
        storage=_NOOP_STORAGE,
        redirect_handler=None,
        callback_handler=None,
        client_info=client_info,
    )
    return ctx.prepare_token_auth(
        base_data | {"client_id": str(srv["client_id"])},
        {"Accept": "application/json"},
    )


async def exchange(
    srv: Row,
    url: str,
    data: dict[str, str],
    *,
    token_auth_method: str | None = None,
) -> Row:
    checked_url = endpoint(url)
    raw_secret = srv.get("client_secret")
    decrypted_secret = (
        decrypt_secret(bytes(raw_secret), context="mcp_servers") if raw_secret else None
    )
    requested_method = token_auth_method or srv.get("_token_auth_method")
    methods_to_try: list[TokenAuthMethod]
    if not decrypted_secret:
        methods_to_try = ["none"]
    elif requested_method == "client_secret_basic":
        methods_to_try = ["client_secret_basic"]
    elif requested_method == "client_secret_post":
        methods_to_try = ["client_secret_post"]
    else:
        methods_to_try = ["client_secret_basic", "client_secret_post"]

    status_code = 0
    raw_grant: Row | None = None
    used_method: TokenAuthMethod = methods_to_try[0]
    async with mcp_http_client(timeout=20.0) as client:
        for idx, candidate_method in enumerate(methods_to_try):
            used_method = candidate_method
            req_data, req_headers = _prepare_token_request(
                srv, data, candidate_method, decrypted_secret
            )
            status_code, raw_grant = await _read_bounded_json_dict(
                client,
                "POST",
                checked_url,
                invalid_code="mcp_request_failed",
                data=req_data,
                headers=req_headers,
            )
            if status_code in (400, 401) and idx + 1 < len(methods_to_try):
                continue
            break

    if status_code >= 500 or status_code == 429:
        raise Problem(502, "mcp_request_failed")
    if not (200 <= status_code < 300) or raw_grant is None:
        raise Problem(409, "mcp_connection_required")
    try:
        parsed_tok = OAuthToken.model_validate(raw_grant)
    except ValidationError as exc:
        raise Problem(409, "mcp_connection_required") from exc
    if not parsed_tok.access_token:
        raise Problem(409, "mcp_connection_required")
    grant: Row = dict(raw_grant)
    grant["access_token"] = parsed_tok.access_token
    grant["token_type"] = parsed_tok.token_type
    expires_at = calculate_token_expiry(parsed_tok.expires_in)
    if expires_at is not None:
        grant["expires_at"] = expires_at
    if used_method != "none":
        grant["token_auth_method"] = used_method
    return grant | {"token_url": checked_url}


def _unpack_consent_verifier(raw_decrypted: str) -> tuple[str, str | None]:
    if raw_decrypted.startswith("{"):
        parsed = json.loads(raw_decrypted)
        if isinstance(parsed, dict) and isinstance(parsed.get("v"), str):
            method = parsed.get("m")
            return parsed["v"], method if isinstance(method, str) else None
    return raw_decrypted, None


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
    raw_verifier = decrypt_secret(bytes(attempt["verifier"]), context="mcp_consents")
    code_verifier, saved_method = _unpack_consent_verifier(raw_verifier)
    srv_for_exchange = (
        srv | {"_token_auth_method": saved_method} if saved_method else srv
    )
    grant = await exchange(
        srv_for_exchange,
        attempt["token_url"],
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": code_verifier,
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
                (srv["id"], user["id"], encrypt_secret(json.dumps(grant), context="mcp_grants"), uid()),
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
    saved_method = grant.get("token_auth_method")
    srv_for_exchange = (
        srv | {"_token_auth_method": saved_method}
        if isinstance(saved_method, str) and saved_method
        else srv
    )
    updated = await exchange(
        srv_for_exchange,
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
                    encrypt_secret(json.dumps(updated), context="mcp_grants"),
                    uid(),
                    srv["id"],
                    member,
                    revision,
                ),
            ).rowcount:
                raise Problem(409, "mcp_connection_required")

    await asyncio.to_thread(commit)
    return updated
