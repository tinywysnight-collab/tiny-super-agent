import asyncio
import ipaddress
import os
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import deployment, mcp_connections, memory, model_connections
from .channel_api import mount_channel_routes
from .eval_api import mount_eval_routes
from .general_tools import (
    CAPABILITY_GROUP_DEFINITIONS,
    CAPABILITY_GROUP_NAMES,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
)
from .health import Readiness
from .mcp_api import mount_mcp_routes
from .media_policy import MediaProblem
from .metering import Usage
from .observability_api import mount_observability_routes
from .plugin_api import mount_plugin_routes
from .rollouts import Rollouts
from .skills import mount_skills
from .store import TOOL_NAMES, LoginRateLimiter, Problem, Row, Store
from .thread_files import mount_thread_file_routes
from .trace_explorer import mount_trace_explorer
from .workspace_events import WorkspaceEvents

LOGIN_WINDOW_SECONDS = 60.0
LOGIN_MAX_ACCOUNT_FAILURES = 5
LOGIN_MAX_IP_FAILURES = 10
LOGIN_MAX_GLOBAL_ACCOUNT_FAILURES = 25
LOGIN_MAX_TRACKED_KEYS = 4096
LOGIN_MAX_CONCURRENT = 4
LOGIN_SEMAPHORE_TIMEOUT_SECONDS = 2.0
_DEFAULT_LOGIN_CLOCK: Callable[[], float] = time.monotonic
LOGIN_CLOCK: Callable[[], float] = _DEFAULT_LOGIN_CLOCK
LOGIN_WALL_CLOCK: Callable[[], float] = time.time


def _login_wall_now(mono_now: float) -> float:
    if LOGIN_WALL_CLOCK is not time.time:
        return LOGIN_WALL_CLOCK()
    if LOGIN_CLOCK is not _DEFAULT_LOGIN_CLOCK:
        return mono_now
    return LOGIN_WALL_CLOCK()


class _ProcessLoginSemaphore:
    """Event-loop-agnostic process-wide concurrency bound for scrypt verifications."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = 0
        self._waiters: deque[tuple[asyncio.AbstractEventLoop, asyncio.Future[None]]] = deque()

    def _wake_next_locked(self) -> None:
        while self._waiters and self._active < max(1, int(LOGIN_MAX_CONCURRENT)):
            w_loop, w_fut = self._waiters.popleft()
            if w_fut.done():
                continue
            self._active += 1
            w_loop.call_soon_threadsafe(self._resolve_waiter, w_fut)
            return

    def _resolve_waiter(self, fut: asyncio.Future[None]) -> None:
        if not fut.done():
            fut.set_result(None)
        else:
            self.release()

    async def acquire(self, timeout: float) -> bool:
        cap = max(1, int(LOGIN_MAX_CONCURRENT))
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._active < cap and not self._waiters:
                self._active += 1
                return True
            fut: asyncio.Future[None] = loop.create_future()
            entry = (loop, fut)
            self._waiters.append(entry)
        try:
            await asyncio.wait_for(asyncio.shield(fut), timeout=max(0.001, float(timeout)))
            return True
        except BaseException:
            should_release = False
            with self._lock:
                if fut.done():
                    should_release = True
                else:
                    fut.cancel()
                    try:
                        self._waiters.remove(entry)
                    except ValueError:
                        pass
            if should_release:
                self.release()
            raise

    async def try_acquire(self, timeout: float) -> bool:
        try:
            return await self.acquire(timeout)
        except TimeoutError:
            return False

    def release(self) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)
            self._wake_next_locked()


_LOGIN_SEMAPHORE = _ProcessLoginSemaphore()


def _trusted_proxy_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    is_dep = bool(deployment.deployed() or os.getenv("AGENTOS_HTTPS") == "1")
    for raw in os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1,::1").split(","):
        token = raw.strip()
        if not token:
            continue
        if token == "*":
            if is_dep:
                continue
            nets.extend(
                (
                    ipaddress.ip_network("0.0.0.0/0"),
                    ipaddress.ip_network("::/0"),
                )
            )
            continue
        try:
            net = ipaddress.ip_network(token, strict=False)
        except ValueError:
            continue
        if is_dep and net.prefixlen == 0:
            continue
        nets.append(net)
    return nets


def validated_forwarded_allow_ips() -> str:
    return ",".join(str(net) for net in _trusted_proxy_networks())


def _is_trusted_proxy_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(addr in net for net in nets)


def _resolve_client_ip(request: Request) -> str:
    direct = (request.client.host if request.client else "") or "unknown"
    try:
        direct_ip = ipaddress.ip_address(direct)
    except ValueError:
        return direct
    trusted = _trusted_proxy_networks()
    if _is_trusted_proxy_ip(direct_ip, trusted):
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            hops: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
            valid_chain = True
            for part in xff.split(","):
                item = part.strip()
                if not item:
                    continue
                try:
                    hops.append(ipaddress.ip_address(item))
                except ValueError:
                    valid_chain = False
                    break
            if valid_chain and hops:
                for hop in reversed(hops):
                    if not _is_trusted_proxy_ip(hop, trusted):
                        return hop.compressed
                return hops[0].compressed
    return direct_ip.compressed

Locale = Literal["en", "zh-CN"]
ApiCompatibility = Literal["openai", "claude"]
ReasoningEffort = Literal["low", "medium", "high", "max"]
ApprovalPolicy = Literal["none", "external_writes", "sandbox_and_writes"]
ExecutionMode = Literal["act", "plan"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]
Id = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Payload):
    username: Id
    password: str = Field(min_length=1, max_length=1024)
    locale: Locale | None = None


class Preference(Payload):
    locale: Locale


class AgentName(Payload):
    name: Id


class HarnessLimits(Payload):
    max_input_tokens: int | None = Field(default=None, ge=1, le=50_000_000)
    max_model_calls: int | None = Field(default=None, ge=1, le=10_000)
    max_run_seconds: int | None = Field(default=None, ge=1, le=86_400)


class Definition(AgentName):
    sandbox_profile: Id | None = None
    expected_version: int | None = None
    model_connection: Id | None = None
    fallback_model_connection: Id | None = None
    image_model_connection: str | None = Field(default=None, max_length=180)
    max_image_calls: int = Field(default=8, ge=1, le=32)
    api_compatibility: ApiCompatibility | None = None
    reasoning_enabled: bool = False
    reasoning_effort: ReasoningEffort = "medium"
    approval_policy: ApprovalPolicy = "none"
    harness_limits: HarnessLimits | None = None
    instructions: Text
    capability_groups: list[str] = Field(default_factory=lambda: list(CAPABILITY_GROUP_NAMES))
    system_tools: list[str] = Field(default_factory=lambda: list(SYSTEM_TOOL_NAMES))
    tools: list[str] = Field(default_factory=list)
    model: str = Field(default="", max_length=180)
    skill_ids: list[Id] = Field(default_factory=list)
    delegate_ids: list[object] = Field(default_factory=list)
    rollout_mode: Literal["promote", "draft", "canary"] | None = None
    canary_percent: int | None = Field(default=None, ge=0, le=100)


class AgentRolloutUpdate(Payload):
    action: Literal["set_canary", "promote", "pause", "rollback"] | None = None
    stable_version: int | None = Field(default=None, ge=1)
    candidate_version: int | None = Field(default=None, ge=1)
    target_version: int | None = Field(default=None, ge=1)
    canary_percent: int | None = Field(default=None, ge=0, le=100)
    auto_rollback: bool | None = None


class MentionToken(Payload):
    agent_id: Id
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(min_length=2, max_length=200)


class Message(Payload):
    text: Text
    request_id: Id
    reasoning_effort: ReasoningEffort | None = None
    execution_mode: ExecutionMode | None = None
    attachment_ids: list[Id] = Field(default_factory=list, max_length=10)
    mention_tokens: list[MentionToken] = Field(default_factory=list, max_length=50)


class TaskInput(Message):
    sandbox_choices: dict[Id, str] = Field(default_factory=dict, max_length=20)
    confirm_shared: bool = False
    agent_id: Id | None = None
    agent_ids: list[Id] = Field(default_factory=list, max_length=20)


class Reply(Message):
    question_id: str | None = None


class RunRerun(Payload):
    request_id: Id
    agent_id: Id | None = None


class ThreadAgentInvite(Payload):
    agent_id: Id


class RenameConfirmation(Payload):
    question_id: Id
    decision: Literal["confirm", "cancel"]
    request_id: Id
    reasoning_effort: ReasoningEffort | None = None


class ToolApprovalDecisionItem(Payload):
    type: Literal["approve", "edit", "reject"]
    args: dict[str, Any] | None = None
    message: str | None = Field(default=None, max_length=1000)


class ToolApprovalSubmission(Payload):
    question_id: Id
    decisions: list[ToolApprovalDecisionItem] = Field(min_length=1, max_length=64)
    request_id: Id
    reasoning_effort: ReasoningEffort | None = None


class Invitation(Payload):
    username: Id


class MemoryFileUpdate(Payload):
    scope: Literal["user", "agent", "workspace"]
    agent_id: str | None = Field(default=None, max_length=180)
    file_name: str = Field(min_length=1, max_length=99)
    content: str = Field(default="", max_length=200_000)


class MemorySearchInput(Payload):
    query: str = Field(min_length=1, max_length=1000)
    scope: Literal["all", "user", "agent", "workspace"] = "all"
    agent_id: str | None = Field(default=None, max_length=180)
    limit: int = Field(default=10, ge=1, le=25)


def create_app(store: Store) -> FastAPI:
    events = WorkspaceEvents(store)
    app = FastAPI(title="Super Agent", docs_url=None, redoc_url=None, lifespan=events.lifespan)
    app.add_api_websocket_route("/api/events", events.subscribe)

    def check_db() -> None:
        with store.connection() as db:
            db.execute("SELECT 1")

    readiness = Readiness(check_db)

    @app.get("/health/live")
    async def live() -> JSONResponse:
        return JSONResponse({"status":"ok"})

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        if await readiness.check():
            return JSONResponse({"status":"ok"})
        return JSONResponse({"status":"unavailable"},status_code=503)

    static = Path(__file__).with_name("static")
    administrator = os.getenv("AGENTOS_PLUGIN_ADMIN", "")
    rollouts = Rollouts(store)

    def permissions(user: Row) -> Row:
        plugin_admin = (
            bool(administrator)
            and user["ws"] == "workspace"
            and user["username"] == administrator
        )
        return user | {
            "plugin_admin": plugin_admin,
            "admin": (user["ws"] == "workspace" and user["id"] == "owner") or plugin_admin,
        }

    @app.middleware("http")
    async def security_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if store.cfg.secure_cookie:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
        )
        return resp

    @app.exception_handler(Problem)
    async def problem(request: Request, exc: Problem) -> JSONResponse:
        details = exc.details if isinstance(exc, MediaProblem) else {}
        return JSONResponse(
            {"error": exc.code, **details},
            status_code=exc.status,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"error": "invalid_input"}, status_code=422)

    def guarded(request: Request) -> None:
        if request.method in ("GET", "HEAD"):
            return
        origin = request.headers.get("origin")
        if request.headers.get("x-workspace-request") != "1" or (
            origin and origin != str(request.base_url).rstrip("/")
        ):
            raise Problem(403, "access_denied")

    def auth(request: Request) -> Row:
        guarded(request)
        user = store.identity(request.cookies.get("agentos_session", ""))
        if request.query_params.get("workspace_id", user["ws"]) != user["ws"]:
            raise Problem(403, "access_denied")
        return permissions(user)

    def workspace_admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["admin"]:
            raise Problem(403, "access_denied")
        return user

    mount_plugin_routes(app, rollouts, auth)
    mount_channel_routes(app, store, auth)
    mount_mcp_routes(app, store, auth)
    from .sandbox_projects import mount_projects

    mount_skills(app, store, auth)
    mount_projects(app, store, auth)
    model_connections.mount(app, store, auth)
    mount_observability_routes(app, store, auth, permissions)
    mount_trace_explorer(app, store, auth)
    mount_thread_file_routes(app, store, auth)
    mount_eval_routes(app, store, auth)

    login_limiter = LoginRateLimiter(max_tracked_keys=LOGIN_MAX_TRACKED_KEYS)

    @app.post("/api/login", dependencies=[Depends(guarded)])
    async def login(request: Request, body: Login, response: Response) -> Row:
        client_ip = _resolve_client_ip(request)
        if not await _LOGIN_SEMAPHORE.try_acquire(float(LOGIN_SEMAPHORE_TIMEOUT_SECONDS)):
            raise Problem(429, "login_rate_limited", headers={"Retry-After": "1"})

        def verify_login() -> tuple[str, Row]:
            try:
                now_ts = LOGIN_CLOCK()
                wall_now = _login_wall_now(now_ts)
                retry_after = login_limiter.check(
                    client_ip,
                    body.username,
                    now=now_ts,
                    window_seconds=LOGIN_WINDOW_SECONDS,
                    max_account_failures=LOGIN_MAX_ACCOUNT_FAILURES,
                    max_ip_failures=LOGIN_MAX_IP_FAILURES,
                    reserve=True,
                )
                if retry_after is not None:
                    raise Problem(429, "login_rate_limited", headers={"Retry-After": str(retry_after)})
                db_retry = store.check_account_login_throttle(
                    client_ip,
                    body.username,
                    now=wall_now,
                    window_seconds=LOGIN_WINDOW_SECONDS,
                    max_account_failures=LOGIN_MAX_ACCOUNT_FAILURES,
                    max_ip_failures=LOGIN_MAX_IP_FAILURES,
                    max_global_account_failures=LOGIN_MAX_GLOBAL_ACCOUNT_FAILURES,
                )
                if db_retry is not None:
                    login_limiter.release(client_ip, body.username)
                    raise Problem(429, "login_rate_limited", headers={"Retry-After": str(db_retry)})
                try:
                    result = store.login(body.username, body.password, body.locale)
                    login_limiter.clear_account(client_ip, body.username)
                    store.clear_account_login_throttle(client_ip, body.username)
                    return result
                except Problem as exc:
                    if exc.status == 401:
                        fail_ts = LOGIN_CLOCK()
                        fail_wall = _login_wall_now(fail_ts)
                        login_limiter.record_failure(
                            client_ip, body.username, now=fail_ts, window_seconds=LOGIN_WINDOW_SECONDS
                        )
                        store.record_account_login_failure(
                            client_ip,
                            body.username,
                            now=fail_wall,
                            window_seconds=LOGIN_WINDOW_SECONDS,
                            max_account_failures=LOGIN_MAX_ACCOUNT_FAILURES,
                            max_ip_failures=LOGIN_MAX_IP_FAILURES,
                            max_global_account_failures=LOGIN_MAX_GLOBAL_ACCOUNT_FAILURES,
                        )
                    raise
                finally:
                    login_limiter.release(client_ip, body.username)
            finally:
                _LOGIN_SEMAPHORE.release()

        # Cancellation must not release the slot while the hash is still running.
        token, user = await asyncio.shield(asyncio.to_thread(verify_login))
        response.set_cookie(
            "agentos_session",
            token,
            httponly=True,
            samesite="strict",
            secure=store.cfg.secure_cookie,
            max_age=7 * 86400,
            path="/",
        )
        return permissions(user)

    @app.post("/api/logout")
    def logout(request: Request, response: Response, user: Annotated[Row, Depends(auth)]) -> Row:
        store.logout(request.cookies["agentos_session"])
        response.delete_cookie("agentos_session", path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(user: Annotated[Row, Depends(auth)]) -> Row:
        return user

    @app.post("/api/preferences")
    def preferences(body: Preference, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.locale(user, body.locale)

    @app.get("/api/tools")
    def tools(user: Annotated[Row, Depends(auth)]) -> Row:
        definitions = rollouts.catalog() if user["ws"] == "workspace" else []
        definitions.extend(mcp_connections.catalog(store, user["ws"]))
        with store.connection() as db:
            choices = model_connections.catalog(db, user["ws"])
            default = model_connections.resolve(db, user["ws"], store.cfg.default_model)
        system_defs = [
            {
                **SYSTEM_TOOL_DEFINITIONS[name],
                "depends_on": list(SYSTEM_TOOL_DEFINITIONS[name]["depends_on"]),
            }
            for name in SYSTEM_TOOL_NAMES
        ]
        return {
            "model_connections": choices,
            "capability_groups": [
                {
                    **group,
                    "tools": list(group["tools"]),
                    "depends_on": list(group["depends_on"]),
                }
                for group in CAPABILITY_GROUP_DEFINITIONS
            ],
            "system_tools": list(SYSTEM_TOOL_NAMES),
            "system_definitions": system_defs,
            "tools": [*TOOL_NAMES, *(tool["id"] for tool in definitions)],
            "definitions": definitions,
            "default_model": default["model"],
        }

    @app.get("/api/agents")
    def agents(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return store.agents(user)

    @app.post("/api/agents")
    def create(body: Definition, user: Annotated[Row, Depends(workspace_admin)]) -> Row:
        if {"capability_groups", "system_tools"} <= body.model_fields_set:
            raise Problem(422, "invalid_input")
        omitted = (
            {
                "capability_groups",
                "system_tools",
                "tools",
                "image_model_connection",
                "max_image_calls",
                "approval_policy",
                "rollout_mode",
                "canary_percent",
            }
            - body.model_fields_set
        ) | {"api_compatibility"}
        payload = body.model_dump(exclude=omitted)
        return store.save_agent(user, payload)

    @app.get("/api/agents/{agent}/rollout")
    def get_rollout(agent: str, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.get_agent_rollout(user, agent)

    @app.put("/api/agents/{agent}/rollout")
    def put_rollout(
        agent: str,
        body: AgentRolloutUpdate,
        user: Annotated[Row, Depends(workspace_admin)],
    ) -> Row:
        return store.update_agent_rollout(
            user,
            agent,
            body.model_dump(exclude_unset=True),
        )

    @app.patch("/api/agents/{agent}")
    def rename(agent: str, body: AgentName, user: Annotated[Row, Depends(workspace_admin)]) -> Row:
        return store.rename_agent(user, agent, body.name)

    @app.put("/api/agents/{agent}")
    def modify(agent: str, body: Definition, user: Annotated[Row, Depends(workspace_admin)]) -> Row:
        if {"capability_groups", "system_tools"} <= body.model_fields_set:
            raise Problem(422, "invalid_input")
        omitted = {
            "capability_groups",
            "system_tools",
            "tools",
            "delegate_ids",
            "skill_ids",
            "sandbox_profile",
            "model",
            "model_connection",
            "fallback_model_connection",
            "image_model_connection",
            "max_image_calls",
            "reasoning_enabled",
            "reasoning_effort",
            "approval_policy",
            "harness_limits",
            "rollout_mode",
            "canary_percent",
        } - body.model_fields_set
        payload = body.model_dump(exclude=omitted | {"api_compatibility"})
        if body.harness_limits is not None and "harness_limits" in body.model_fields_set:
            payload["harness_limits"] = body.harness_limits.model_dump(exclude_unset=True)
        return store.save_agent(user, payload, agent)

    @app.get("/api/usage")
    def usage(user: Annotated[Row, Depends(auth)]) -> Usage:
        return store.workspace_usage(user)

    def _resolve_memory_scope_target_sync(
        user: Row,
        scope: memory.MemoryScope,
        agent_id: str | None,
        *,
        require_write: bool,
    ) -> str:
        ws = str(user["ws"])
        uid_str = str(user["id"])
        is_admin = bool(user["admin"])
        with store.connection() as db:
            if scope == "user":
                scope_id = uid_str
            elif scope == "workspace":
                scope_id = "*"
            else:
                aid = (agent_id or "").strip()
                if aid:
                    found = db.execute(
                        "SELECT id FROM agents WHERE id = %s AND ws = %s",
                        (aid, ws),
                    ).fetchone()
                    if found is None:
                        raise Problem(404, "not_found")
                    scope_id = str(found["id"])
                else:
                    first_ag = db.execute(
                        "SELECT id FROM agents WHERE ws = %s ORDER BY seq ASC, id ASC LIMIT 1",
                        (ws,),
                    ).fetchone()
                    scope_id = str(first_ag["id"]) if first_ag is not None else "general"
            if require_write and not memory.can_user_write_memory_scope(
                db,
                ws=ws,
                user_id=uid_str,
                is_admin=is_admin,
                scope=scope,
                scope_id=scope_id,
            ):
                raise Problem(403, "access_denied")
            return scope_id

    @app.get("/api/memory")
    def get_memory_state(
        user: Annotated[Row, Depends(auth)],
        agent_id: str | None = None,
    ) -> Row:
        ws = str(user["ws"])
        uid_str = str(user["id"])
        is_admin = bool(user["admin"])
        with store.connection() as db:
            agent_rows = db.execute(
                "SELECT id, display_name AS name, owner FROM agents WHERE ws = %s ORDER BY seq ASC, id ASC",
                (ws,),
            ).fetchall()
            agents_list: list[dict[str, Any]] = [
                {
                    "id": str(r["id"]),
                    "name": str(r["name"]),
                    "can_write": bool(is_admin or str(r["owner"]) == uid_str),
                }
                for r in agent_rows
            ]
            req_aid = (agent_id or "").strip()
            if req_aid:
                if not any(a["id"] == req_aid for a in agents_list):
                    raise Problem(404, "not_found")
                selected_agent_id = req_aid
            else:
                selected_agent_id = agents_list[0]["id"] if agents_list else "general"
            can_write_agent = memory.can_user_write_memory_scope(
                db,
                ws=ws,
                user_id=uid_str,
                is_admin=is_admin,
                scope="agent",
                scope_id=selected_agent_id,
            )
            can_write_workspace = memory.can_user_write_memory_scope(
                db,
                ws=ws,
                user_id=uid_str,
                is_admin=is_admin,
                scope="workspace",
                scope_id="*",
            )
            emb_status = memory.describe_workspace_embedding_status(db, ws)
            user_files = memory.list_memory_scope_files_sync(
                db, ws=ws, scope="user", scope_id=uid_str
            )
            agent_files = memory.list_memory_scope_files_sync(
                db, ws=ws, scope="agent", scope_id=selected_agent_id
            )
            workspace_files = memory.list_memory_scope_files_sync(
                db, ws=ws, scope="workspace", scope_id="*"
            )
        return {
            "embedding_status": emb_status,
            "selected_agent_id": selected_agent_id,
            "can_write_user": True,
            "can_write_agent": can_write_agent,
            "can_write_workspace": can_write_workspace,
            "agents": agents_list,
            "files": {
                "user": user_files,
                "agent": agent_files,
                "workspace": workspace_files,
            },
        }

    @app.put("/api/memory/file")
    async def save_memory_file(
        body: MemoryFileUpdate,
        user: Annotated[Row, Depends(auth)],
    ) -> Row:
        clean_fname = body.file_name.strip()
        scope_id = await asyncio.to_thread(
            _resolve_memory_scope_target_sync,
            user,
            body.scope,
            body.agent_id,
            require_write=True,
        )
        try:
            scrubbed = await memory.write_and_index_memory_file(
                store,
                getattr(app.state, "aux_http", None),
                ws=str(user["ws"]),
                scope=body.scope,
                scope_id=scope_id,
                file_name=clean_fname,
                raw_content=body.content,
                author_user=str(user["id"]),
            )
        except ValueError as exc:
            raise Problem(422, "invalid_memory_file") from exc
        return {
            "ok": True,
            "scope": body.scope,
            "scope_id": scope_id,
            "file_name": clean_fname,
            "path": f"/memory/{body.scope}/{clean_fname}",
            "content": scrubbed,
            "size_bytes": len(scrubbed.encode("utf-8")),
        }

    @app.delete("/api/memory/file")
    def remove_memory_file(
        scope: Literal["user", "agent", "workspace"],
        file_name: str,
        user: Annotated[Row, Depends(auth)],
        agent_id: str | None = None,
    ) -> Row:
        clean_fname = file_name.strip()
        if not memory._SAFE_MEMORY_SLUG_RE.fullmatch(clean_fname):
            raise Problem(422, "invalid_memory_file")
        scope_id = _resolve_memory_scope_target_sync(
            user, scope, agent_id, require_write=True
        )
        deleted = memory.delete_memory_file_sync(
            store,
            ws=str(user["ws"]),
            scope=scope,
            scope_id=scope_id,
            file_name=clean_fname,
        )
        return {"ok": True, "deleted": deleted}

    @app.delete("/api/memory/clear")
    def clear_memory_scope(
        user: Annotated[Row, Depends(auth)],
        scope: Literal["user", "agent", "workspace"] = "user",
        agent_id: str | None = None,
    ) -> Row:
        scope_id = _resolve_memory_scope_target_sync(
            user, scope, agent_id, require_write=True
        )
        removed = memory.clear_memory_scope_sync(
            store,
            ws=str(user["ws"]),
            scope=scope,
            scope_id=scope_id,
        )
        return {"ok": True, "scope": scope, "removed_files": removed}

    @app.post("/api/memory/search")
    async def search_memory_entries(
        body: MemorySearchInput,
        user: Annotated[Row, Depends(auth)],
    ) -> Row:
        ws = str(user["ws"])
        uid_str = str(user["id"])

        def _build_allowed_scopes() -> list[tuple[memory.MemoryScope, str]]:
            allowed: list[tuple[memory.MemoryScope, str]] = []
            if body.scope in ("all", "user"):
                allowed.append(("user", uid_str))
            with store.connection() as db:
                if body.scope in ("all", "agent"):
                    req_aid = (body.agent_id or "").strip()
                    if req_aid:
                        found = db.execute(
                            "SELECT id FROM agents WHERE id = %s AND ws = %s",
                            (req_aid, ws),
                        ).fetchone()
                        if found is None:
                            raise Problem(404, "not_found")
                        allowed.append(("agent", str(found["id"])))
                    else:
                        rows = db.execute(
                            "SELECT id FROM agents WHERE ws = %s ORDER BY seq ASC, id ASC",
                            (ws,),
                        ).fetchall()
                        if rows:
                            for r in rows:
                                allowed.append(("agent", str(r["id"])))
                        else:
                            allowed.append(("agent", "general"))
            if body.scope in ("all", "workspace"):
                allowed.append(("workspace", "*"))
            return allowed

        allowed_scopes = await asyncio.to_thread(_build_allowed_scopes)
        return await memory.search_memories_hybrid(
            store,
            getattr(app.state, "aux_http", None),
            ws=ws,
            query=body.query,
            allowed_scopes=allowed_scopes,
            limit=body.limit,
        )

    @app.get("/api/tasks")
    def tasks(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return store.tasks(user)

    @app.post("/api/tasks")
    def dispatch(body: TaskInput, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.enqueue(
            user,
            body.text,
            body.request_id,
            agent=body.agent_id,
            agent_ids=body.agent_ids,
            sandbox_choices=body.sandbox_choices,
            confirm_shared=body.confirm_shared,
            mention_tokens=[t.model_dump() for t in body.mention_tokens],
            reasoning_effort=body.reasoning_effort,
            execution_mode=body.execution_mode,
            attachment_ids=body.attachment_ids,
        )

    @app.post("/api/tasks/{task_id}/rerun")
    def rerun_task(task_id: str, body: RunRerun, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.rerun(user, task_id, body.request_id, agent_id=body.agent_id)

    @app.get("/api/threads/{thread}")
    def detail(thread: str, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.thread(user, thread)

    @app.get("/api/threads/{thread}/agents")
    def list_thread_agents(thread: str, user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return store.thread_agents(user, thread)

    @app.post("/api/threads/{thread}/agents")
    def invite_thread_agent(
        thread: str, body: ThreadAgentInvite, user: Annotated[Row, Depends(auth)]
    ) -> Row:
        return store.invite_thread_agent(user, thread, body.agent_id)

    @app.delete("/api/threads/{thread}/agents/{agent_id}")
    def remove_thread_agent(
        thread: str, agent_id: str, user: Annotated[Row, Depends(auth)]
    ) -> Row:
        return store.remove_thread_agent(user, thread, agent_id)

    @app.get("/api/threads/{thread}/traces")
    def thread_traces(thread: str, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.thread_traces(user, thread)

    @app.post("/api/threads/{thread}/members")
    def invite_member(thread: str, body: Invitation, user: Annotated[Row, Depends(auth)]) -> Row:
        store.invite(user, thread, body.username)
        return {"ok": True}

    @app.post("/api/threads/{thread}/messages")
    def reply(thread: str, body: Reply, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.enqueue(
            user,
            body.text,
            body.request_id,
            thread=thread,
            question=body.question_id,
            mention_tokens=[t.model_dump() for t in body.mention_tokens],
            reasoning_effort=body.reasoning_effort,
            execution_mode=body.execution_mode,
            attachment_ids=body.attachment_ids,
        )

    @app.post("/api/threads/{thread}/rename-confirmation")
    def confirm_rename(
        thread: str,
        body: RenameConfirmation,
        user: Annotated[Row, Depends(auth)],
    ) -> Row:
        return store.confirm_thread_rename(
            user,
            thread,
            body.question_id,
            body.decision,
            body.request_id,
            reasoning_effort=body.reasoning_effort,
        )

    @app.post("/api/threads/{thread}/tool-approval")
    def submit_tool_approval(
        thread: str,
        body: ToolApprovalSubmission,
        user: Annotated[Row, Depends(auth)],
    ) -> Row:
        return store.approve_thread_tool_calls(
            user,
            thread,
            body.question_id,
            [d.model_dump(exclude_none=True) for d in body.decisions],
            body.request_id,
            reasoning_effort=body.reasoning_effort,
        )

    @app.get("/")
    def home() -> FileResponse:
        return FileResponse(static / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/assets", StaticFiles(directory=static, check_dir=False))
    demo = Path(__file__).resolve().parents[2] / "prototype" / "dist"
    if demo.is_dir():
        app.mount("/demo", StaticFiles(directory=demo, html=True))
    return app
