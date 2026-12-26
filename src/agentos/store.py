"""PostgreSQL owns the workspace, the queue, durable recovery state, and execution receipts."""

from __future__ import annotations

from .store_execution import _StoreExecutionMixin
from .store_types import (
    AGENT_BY_EXACT_VERSION,
    BUILTIN_SEARCH_ALIAS,
    CURRENT_AGENTS,
    DEFAULT_MAX_INPUT_TOKENS,
    DEFAULT_MAX_MODEL_CALLS,
    DEFAULT_MAX_RUN_SECONDS,
    LATEST_EDITOR_AGENTS,
    RESERVED_TOOL_NAMES,
    RETIRED_TOOL_NAMES,
    TOOL_NAMES,
    WEB_SEARCH,
    LoginRateLimiter,
    Problem,
    Row,
    Settings,
    _as_json_text,
    _ExpiredRunLeaseError,
    _load_message_attachments_map,
    _table_exists_in_current_schema,
    agent_catalog_changed,
    mcp_execution_member,
    model_history,
    one,
    parse_verify_directive,
    password_hash,
    resolve_rollout_version,
    route_state,
    salted_password,
    uid,
    validate_stage_plan_stages,
)


class Store(_StoreExecutionMixin):
    """Facade composing workspace, catalog, thread, submission, execution, and observability persistence."""


__all__ = [
    "AGENT_BY_EXACT_VERSION",
    "BUILTIN_SEARCH_ALIAS",
    "CURRENT_AGENTS",
    "DEFAULT_MAX_INPUT_TOKENS",
    "DEFAULT_MAX_MODEL_CALLS",
    "DEFAULT_MAX_RUN_SECONDS",
    "LATEST_EDITOR_AGENTS",
    "RESERVED_TOOL_NAMES",
    "RETIRED_TOOL_NAMES",
    "TOOL_NAMES",
    "WEB_SEARCH",
    "LoginRateLimiter",
    "Problem",
    "Row",
    "Settings",
    "Store",
    "_ExpiredRunLeaseError",
    "_as_json_text",
    "_load_message_attachments_map",
    "_table_exists_in_current_schema",
    "agent_catalog_changed",
    "mcp_execution_member",
    "model_history",
    "one",
    "parse_verify_directive",
    "password_hash",
    "resolve_rollout_version",
    "route_state",
    "salted_password",
    "uid",
    "validate_stage_plan_stages",
]
