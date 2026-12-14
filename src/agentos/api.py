import os
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import mcp_connections, model_connections
from .mcp_api import mount_mcp_routes
from .metering import Usage
from .plugin_api import mount_plugin_routes
from .pr_actions import decide, takeover
from .pr_tracking import save_sync_token
from .rollouts import Rollouts
from .skills import mount_skills
from .store import TOOL_NAMES, Problem, Row, Store
from .workspace_events import WorkspaceEvents

Locale = Literal["en", "zh-CN"]
ApiCompatibility = Literal["openai", "claude"]
ReasoningEffort = Literal["low", "medium", "high", "max"]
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
    model_connection: Id | None = None
    fallback_model_connection: Id | None = None
    api_compatibility: ApiCompatibility = "openai"
    reasoning_enabled: bool = False
    reasoning_effort: ReasoningEffort = "medium"
    harness_limits: HarnessLimits | None = None
    instructions: Text
    tools: list[str]
    model: str = Field(default="", max_length=180)
    skill_ids: list[Id] = Field(default_factory=list)
    delegate_ids: list[Id] = Field(default_factory=list)


class Message(Payload):
    text: Text
    request_id: Id
    reasoning_effort: ReasoningEffort | None = None


class TaskInput(Message):
    agent_id: Id | None = None


class Reply(Message):
    question_id: str | None = None


class RunRerun(Payload):
    request_id: Id


class ReviewDecision(Payload):
    action: Literal["refer", "ignore", "approve"]
    destination: Literal["thread", "pr"] = "thread"


class SyncToken(Payload):
    token: Text
    refresh_token: Text | None = None


class Invitation(Payload):
    username: Id


def create_app(store: Store) -> FastAPI:
    events = WorkspaceEvents(store)
    app = FastAPI(title="Super Agent", docs_url=None, redoc_url=None, lifespan=events.lifespan)
    app.add_api_websocket_route("/api/events", events.subscribe)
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

    @app.exception_handler(Problem)
    async def problem(request: Request, exc: Problem) -> JSONResponse:
        return JSONResponse({"error": exc.code}, status_code=exc.status)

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
    mount_mcp_routes(app, store, auth)
    mount_skills(app, store, auth)
    model_connections.mount(app, store, auth)

    @app.post("/api/login", dependencies=[Depends(guarded)])
    def login(body: Login, response: Response) -> Row:
        token, user = store.login(body.username, body.password, body.locale)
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

    @app.get("/api/connections/github/sync")
    def sync_status(user: Annotated[Row, Depends(auth)]) -> Row:
        with store.connection() as db:
            row = db.execute("SELECT 1 FROM github_sync_connections WHERE ws=? AND member=?",
                             (user["ws"], user["id"])).fetchone()
        return {"connected": row is not None}

    @app.put("/api/connections/github/sync")
    def sync_connect(body: SyncToken, user: Annotated[Row, Depends(auth)]) -> Row:
        save_sync_token(store, user, body.token, body.refresh_token)
        return {"connected": True}

    @app.delete("/api/connections/github/sync")
    def sync_disconnect(user: Annotated[Row, Depends(auth)]) -> Row:
        with store.connection(True) as db:
            db.execute("DELETE FROM github_sync_connections WHERE ws=? AND member=?",
                       (user["ws"], user["id"]))
            db.execute("""UPDATE pr_tracks SET pause='sync_connection_required',lease=NULL,lease_until=NULL
                          WHERE ws=? AND sync_owner=?""", (user["ws"], user["id"]))
        return {"connected": False}

    @app.post("/api/pr-tracking/{track}/takeover")
    async def resume_tracking(track: int, user: Annotated[Row, Depends(auth)]) -> Row:
        async with httpx.AsyncClient(timeout=20) as client:
            return await takeover(store, user, track, client)

    @app.post("/api/pr-actions/{message}")
    def decide_review(message: int, body: ReviewDecision, user: Annotated[Row, Depends(auth)]) -> Row:
        return decide(store, user, message, body.action, body.destination)

    @app.get("/api/tools")
    def tools(user: Annotated[Row, Depends(auth)]) -> Row:
        definitions = rollouts.catalog() if user["ws"] == "workspace" else []
        definitions.extend(mcp_connections.catalog(store, user["ws"]))
        with store.connection() as db:
            choices = model_connections.catalog(db, user["ws"])
            default = model_connections.resolve(db, user["ws"], store.cfg.default_model)
        return {
            "model_connections": choices,
            "tools": [*TOOL_NAMES, *(tool["id"] for tool in definitions)],
            "definitions": definitions,
            "default_model": default["model"],
        }

    @app.get("/api/agents")
    def agents(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return store.agents(user)

    @app.post("/api/agents")
    def create(body: Definition, user: Annotated[Row, Depends(workspace_admin)]) -> Row:
        return store.save_agent(user, body.model_dump())

    @app.patch("/api/agents/{agent}")
    def rename(agent: str, body: AgentName, user: Annotated[Row, Depends(workspace_admin)]) -> Row:
        return store.rename_agent(user, agent, body.name)

    @app.put("/api/agents/{agent}")
    def modify(agent: str, body: Definition, user: Annotated[Row, Depends(workspace_admin)]) -> Row:
        omitted = {
            "delegate_ids",
            "skill_ids",
            "model",
            "model_connection",
            "fallback_model_connection",
            "api_compatibility",
            "reasoning_enabled",
            "reasoning_effort",
            "harness_limits",
        } - body.model_fields_set
        payload = body.model_dump(exclude=omitted)
        if body.harness_limits is not None and "harness_limits" in body.model_fields_set:
            payload["harness_limits"] = body.harness_limits.model_dump(exclude_unset=True)
        return store.save_agent(user, payload, agent)

    @app.get("/api/usage")
    def usage(user: Annotated[Row, Depends(auth)]) -> Usage:
        return store.workspace_usage(user)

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
            reasoning_effort=body.reasoning_effort,
        )

    @app.post("/api/tasks/{task_id}/rerun")
    def rerun_task(task_id: str, body: RunRerun, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.rerun(user, task_id, body.request_id)

    @app.get("/api/threads/{thread}")
    def detail(thread: str, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.thread(user, thread)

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
