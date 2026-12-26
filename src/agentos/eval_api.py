"""FastAPI routes for Cold-Start Evaluation Suites, Trace Harvesting, and Multi-Trial A/B Runs."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import evals
from .store import Problem, Row, Store

Id = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvalSuiteInput(_Payload):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
    description: str = Field(default="", max_length=1000)


class SeedFileInput(_Payload):
    path: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
    content: str = Field(default="", max_length=65_536)


class EvalCaseInput(_Payload):
    suite_id: Id | None = None
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]
    execution_mode: Literal["act", "plan"] = "act"
    rubric: str = Field(default="", max_length=4000)
    assertions: dict[str, Any] | None = None
    seed_files: list[SeedFileInput] | None = Field(default=None, max_length=20)
    recorded_tools: list[dict[str, Any]] | None = Field(default=None, max_length=64)


class EvalHarvestInput(_Payload):
    task_id: Id | None = None
    thread_id: Id | None = None
    suite_id: Id | None = None
    title: str | None = Field(default=None, max_length=240)
    rubric: str | None = Field(default=None, max_length=4000)
    assertions: dict[str, Any] | None = None
    include_recorded_tools: bool = True


class EvalTargetInput(_Payload):
    agent_id: Id
    version: int | None = Field(default=None, ge=1)
    model_connection: str | None = Field(default=None, max_length=180)
    label: str | None = Field(default=None, max_length=180)


class EvalRunStartInput(_Payload):
    suite_id: Id
    target_a: EvalTargetInput
    target_b: EvalTargetInput | None = None
    trials_k: int = Field(default=1, ge=1, le=5)
    tool_mode: Literal["live", "recorded"] = "live"
    case_ids: list[Id] = Field(default_factory=list, max_length=100)


def mount_eval_routes(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["admin"]:
            raise Problem(403, "access_denied")
        return user

    @app.get("/api/evals")
    def overview(user: Annotated[Row, Depends(auth)]) -> Row:
        return evals.list_eval_overview(store, user)

    @app.post("/api/evals/seed")
    def seed(user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.seed_builtin_suites(store, user)

    @app.get("/api/evals/candidates")
    def candidates(
        user: Annotated[Row, Depends(admin)],
        limit: Annotated[int, Query(ge=1, le=50)] = 25,
    ) -> Row:
        return {"items": evals.list_eval_candidates(store, user, limit=limit)}

    @app.post("/api/evals/harvest")
    def harvest(body: EvalHarvestInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.harvest_task_to_eval_case(
            store,
            user,
            task_id=body.task_id,
            thread_id=body.thread_id,
            suite_id=body.suite_id,
            title=body.title,
            rubric=body.rubric,
            assertions=body.assertions,
            include_recorded_tools=body.include_recorded_tools,
        )

    @app.get("/api/evals/suites/{suite_id}")
    def get_suite(suite_id: str, user: Annotated[Row, Depends(auth)]) -> Row:
        return evals.get_eval_suite_detail(store, user, suite_id)

    @app.post("/api/evals/suites")
    def create_suite(body: EvalSuiteInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.save_eval_suite(
            store,
            user,
            name=body.name,
            description=body.description,
        )

    @app.put("/api/evals/suites/{suite_id}")
    def update_suite(
        suite_id: str,
        body: EvalSuiteInput,
        user: Annotated[Row, Depends(admin)],
    ) -> Row:
        return evals.save_eval_suite(
            store,
            user,
            name=body.name,
            description=body.description,
            suite_id=suite_id,
        )

    @app.delete("/api/evals/suites/{suite_id}")
    def remove_suite(suite_id: str, user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.delete_eval_suite(store, user, suite_id)

    @app.post("/api/evals/cases")
    def create_case(body: EvalCaseInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.save_eval_case(
            store,
            user,
            suite_id=body.suite_id,
            title=body.title,
            prompt=body.prompt,
            execution_mode=body.execution_mode,
            rubric=body.rubric,
            assertions=body.assertions if body.assertions is not None else {},
            seed_files=(
                [sf.model_dump() for sf in body.seed_files]
                if body.seed_files is not None
                else []
            ),
            recorded_tools=body.recorded_tools if body.recorded_tools is not None else [],
        )

    @app.put("/api/evals/cases/{case_id}")
    def update_case(
        case_id: str,
        body: EvalCaseInput,
        user: Annotated[Row, Depends(admin)],
    ) -> Row:
        return evals.save_eval_case(
            store,
            user,
            suite_id=body.suite_id,
            title=body.title,
            prompt=body.prompt,
            execution_mode=body.execution_mode,
            rubric=body.rubric,
            assertions=body.assertions,
            seed_files=(
                [sf.model_dump() for sf in body.seed_files]
                if body.seed_files is not None
                else None
            ),
            recorded_tools=body.recorded_tools,
            case_id=case_id,
        )

    @app.delete("/api/evals/cases/{case_id}")
    def remove_case(case_id: str, user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.delete_eval_case(store, user, case_id)

    @app.post("/api/evals/runs")
    def create_run(body: EvalRunStartInput, user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.start_eval_run(
            store,
            user,
            suite_id=body.suite_id,
            target_a=body.target_a.model_dump(),
            target_b=body.target_b.model_dump() if body.target_b is not None else None,
            trials_k=body.trials_k,
            tool_mode=body.tool_mode,
            case_ids=body.case_ids,
        )

    @app.get("/api/evals/runs/{run_id}")
    def get_run(run_id: str, user: Annotated[Row, Depends(auth)]) -> Row:
        return evals.get_eval_run_detail(store, user, run_id)

    @app.post("/api/evals/runs/{run_id}/cancel")
    def cancel_run(run_id: str, user: Annotated[Row, Depends(admin)]) -> Row:
        return evals.cancel_eval_run(store, user, run_id)
