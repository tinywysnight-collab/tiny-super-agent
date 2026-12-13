import os
import re
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import (
    mcp_connections,
    model_connections,
    review_workflow,
    workflow_definitions,
    workflow_routing,
)
from .mcp_api import mount_mcp_routes
from .metering import Usage
from .plugin_api import mount_plugin_routes
from .pr_actions import decide, takeover
from .pr_tracking import save_sync_token
from .review_workflow import Node, Plan
from .rollouts import Rollouts
from .skills import mount_skills
from .store import TOOL_NAMES, VERIFICATION_CRITERIA_LIMIT, Problem, Row, Store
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
    collection_seconds: float | None = Field(None, gt=0)
    finalization_seconds: float | None = Field(None, gt=0)
    turn_limit: int | None = Field(None, gt=0)
    input_limit: int | None = Field(None, gt=0)
    tool_call_limit: int | None = Field(None, gt=0)
    tool_call_limits: dict[str, Annotated[int, Field(gt=0)]] = Field(default_factory=dict)
    child_limit: int | None = Field(None, gt=0)


class Definition(AgentName):
    harness_limits: HarnessLimits = Field(default_factory=lambda: HarnessLimits.model_validate({}))
    model_connection: Id | None = None
    fallback_model_connection: Id | None = None
    api_compatibility: ApiCompatibility = "openai"
    reasoning_enabled: bool = False
    reasoning_effort: ReasoningEffort = "medium"
    instructions: Text
    tools: list[str]
    model: str = Field(default="", max_length=180)
    skill_ids: list[Id] = Field(default_factory=list)
    delegate_ids: list[Id] = Field(default_factory=list)


class Message(Payload):
    text: Text
    request_id: Id


class WorkflowSelector(Payload):
    id: Id
    revision: int = Field(strict=True, gt=0)


class LaunchMessage(Payload):
    text: str = Field(
        min_length=1, max_length=10000 + len("   /verify \r\n") + VERIFICATION_CRITERIA_LIMIT
    )
    request_id: Id

    def split_task(self) -> tuple[str, str]:
        """Interpret the directive once, before routing a new user submission."""
        lines: list[str] = []
        criteria = ""
        fence = ""
        for line in self.text.splitlines(keepends=True):
            marker = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
            if marker:
                if not fence:
                    fence = marker[1]
                elif marker[1].startswith(fence) and not marker[2].strip():
                    fence = ""
            elif not fence and (command := re.match(r" {0,3}/verify(?=\s|$)", line, re.IGNORECASE)):
                value = line[command.end():].strip()
                if criteria or not value or len(value) > VERIFICATION_CRITERIA_LIMIT:
                    raise Problem(422, "invalid_verification_criteria")
                criteria = value
                continue
            lines.append(line)
        text = "".join(lines).strip()
        if not text:
            raise Problem(422, "verification_task_required" if criteria else "invalid_input")
        if len(text) > 10000:
            raise Problem(422, "task_text_too_long")
        return text, criteria


class TaskInput(LaunchMessage):
    workflow: WorkflowSelector | None = None
    agent_id: Id | None = None
    reasoning_effort: ReasoningEffort | None = None


class ReviewNode(Payload):
    agent_id: Id
    instructions: Annotated[str, StringConstraints(strip_whitespace=True, max_length=10000)] = ""


class ReviewConfiguration(Payload):
    parallel: list[Id | ReviewNode] = Field(min_length=1)
    join: Literal["all"]
    verify: Id | ReviewNode

    def plan(self) -> Plan:
        def node(item: str | ReviewNode) -> Node:
            return Node(item) if isinstance(item, str) else Node(item.agent_id, item.instructions)

        return Plan([node(item) for item in self.parallel], node(self.verify))


class ReviewWorkflow(LaunchMessage, ReviewConfiguration):
    """A manual submission supplies a fresh request in addition to the reusable settings."""


def review_configuration(data: Row) -> tuple[Row, set[str]]:
    settings = ReviewConfiguration.model_validate(data)
    plan = settings.plan()
    agents = {node.agent_id for node in [*plan.parallel, plan.verify]}
    return asdict(plan) | {"join": settings.join}, agents


def prepare_review(data: Row, text: str) -> workflow_routing.Assignment:
    settings = ReviewConfiguration.model_validate(data)
    plan = settings.plan()
    return workflow_routing.Assignment(
        plan.verify.agent_id,
        lambda db, task, run, payload, model: review_workflow.dispatch(
            db, task, run, payload, plan, model
        ),
    )


class Reply(Message):
    question_id: str | None = None
    reasoning_effort: ReasoningEffort | None = None


class RunRetry(Payload):
    run_id: Id


class ReviewDecision(Payload):
    action: Literal["refer", "ignore", "approve"]
    destination: Literal["thread", "pr"] = "thread"


class SyncToken(Payload):
    token: Text
    refresh_token: Text | None = None


class Invitation(Payload):
    username: Id


def create_app(store: Store, *,
               workflow_handlers: dict[str, workflow_routing.Handler] | None = None) -> FastAPI:
    events = WorkspaceEvents(store)
    app = FastAPI(title="Super Agent", docs_url=None, redoc_url=None, lifespan=events.lifespan)
    app.add_api_websocket_route("/api/events", events.subscribe)
    static = Path(__file__).with_name("static")
    administrator = os.getenv("AGENTOS_PLUGIN_ADMIN", "")
    rollouts = Rollouts(store)

    def permissions(user: Row) -> Row:
        return user | {
            "plugin_admin": bool(administrator)
            and user["ws"] == "workspace"
            and user["username"] == administrator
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

    mount_plugin_routes(app, rollouts, auth)
    mount_mcp_routes(app, store, auth)
    mount_skills(app, store, auth)
    model_connections.mount(app, store, auth)
    handlers = workflow_handlers if workflow_handlers is not None else {
        "review": workflow_routing.Handler(review_configuration, prepare_review)
    }
    workflow_definitions.mount(app, store, auth, {k: v.validate for k, v in handlers.items()})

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
            "workflow_routing": True,
            "model_connections": choices,
            "tools": [*TOOL_NAMES, *(tool["id"] for tool in definitions)],
            "definitions": definitions,
            "default_model": default["model"],
        }

    @app.get("/api/agents")
    def agents(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return store.agents(user)

    @app.post("/api/agents")
    def create(body: Definition, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.save_agent(user, body.model_dump() | {"harness_limits": body.harness_limits.model_dump(exclude_unset=True, exclude_none=True)})

    @app.patch("/api/agents/{agent}")
    def rename(agent: str, body: AgentName, user: Annotated[Row, Depends(auth)]) -> Row:
        return store.rename_agent(user, agent, body.name)

    @app.put("/api/agents/{agent}")
    def modify(agent: str, body: Definition, user: Annotated[Row, Depends(auth)]) -> Row:
        omitted = {
            "fallback_model_connection",
            "api_compatibility",
            "reasoning_enabled",
            "reasoning_effort",
            "delegate_ids",
            "skill_ids",
            "model_connection",
        } - body.model_fields_set
        data = body.model_dump(exclude=omitted)
        if "harness_limits" in body.model_fields_set:
            data["harness_limits"] = body.harness_limits.model_dump(exclude_unset=True, exclude_none=True)
        else:
            data.pop("harness_limits", None)
        return store.save_agent(user, data, agent)

    @app.get("/api/usage")
    def usage(user: Annotated[Row, Depends(auth)]) -> Usage:
        return store.workspace_usage(user)

    @app.get("/api/tasks")
    def tasks(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return store.tasks(user)

    @app.post("/api/tasks")
    def dispatch(body: TaskInput, user: Annotated[Row, Depends(auth)]) -> Row:
        text, criteria = body.split_task()
        return store.enqueue(
            user,
            text,
            body.request_id,
            agent=body.agent_id,
            reasoning_effort=body.reasoning_effort,
            verification_criteria=criteria,
            workflow=workflow_routing.recognize(
                handlers, text, body.agent_id, body.workflow.model_dump() if body.workflow else None
            ),
        )

    @app.post("/api/workflows/review")
    def review(body: ReviewWorkflow, user: Annotated[Row, Depends(auth)]) -> Row:
        text, criteria = body.split_task()
        plan = body.plan()
        return store.enqueue(
            user, text, body.request_id, agent=plan.verify.agent_id,
            review_plan=plan, verification_criteria=criteria,
        )

    @app.post("/api/tasks/{task}/retry-synthesis")
    def retry_synthesis(task: str, body: RunRetry, user: Annotated[Row, Depends(auth)]) -> Row:
        from .synthesis_retry import enqueue

        return enqueue(store, user, task, body.run_id)

    @app.post("/api/tasks/{task}/retry-verification")
    def retry_verification(task: str, body: RunRetry, user: Annotated[Row, Depends(auth)]) -> Row:
        from .verification_retry import enqueue

        return enqueue(store, user, task, body.run_id)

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
