"""System tool catalog, version normalization, wire-name resolution, offline clock, and diagnostic allowlists."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SYSTEM_TOOL_NAMES: tuple[str, ...] = (
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
    "task",
    "write_todos",
    "ask_user",
    "web_search",
    "web_fetch",
    "apply_patch",
    "export_file",
    "current_time",
    "tool_search",
    "context_info",
    "compact_conversation",
    "search_history",
    "send_update",
    "sleep",
    "rename_thread",
)

CAPABILITY_GROUP_NAMES: tuple[str, ...] = (
    "files_read",
    "files_write",
    "web",
    "collaboration",
    "conversation",
)

CAPABILITY_GROUP_TOOLS: dict[str, tuple[str, ...]] = {
    "files_read": ("ls", "read_file", "glob", "grep"),
    "files_write": ("write_file", "edit_file", "delete", "apply_patch", "export_file"),
    "web": ("web_search", "web_fetch"),
    "collaboration": ("task",),
    "conversation": (
        "ask_user",
        "current_time",
        "search_history",
        "send_update",
        "rename_thread",
        "sleep",
    ),
}

AUTOMATIC_CORE_SYSTEM_TOOLS: tuple[str, ...] = (
    "write_todos",
    "tool_search",
    "context_info",
    "compact_conversation",
)

CAPABILITY_GROUP_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "files_read",
        "tools": list(CAPABILITY_GROUP_TOOLS["files_read"]),
        "source": "Deep Agents & AgentOS",
        "depends_on": [],
    },
    {
        "id": "files_write",
        "tools": list(CAPABILITY_GROUP_TOOLS["files_write"]),
        "source": "Deep Agents & AgentOS",
        "depends_on": ["files_read"],
    },
    {
        "id": "web",
        "tools": list(CAPABILITY_GROUP_TOOLS["web"]),
        "source": "AgentOS",
        "depends_on": [],
    },
    {
        "id": "collaboration",
        "tools": list(CAPABILITY_GROUP_TOOLS["collaboration"]),
        "source": "Deep Agents & AgentOS",
        "depends_on": [],
    },
    {
        "id": "conversation",
        "tools": list(CAPABILITY_GROUP_TOOLS["conversation"]),
        "source": "AgentOS",
        "depends_on": [],
    },
)

LEGACY_DEFAULT_SYSTEM_TOOLS: tuple[str, ...] = (
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
    "task",
    "write_todos",
    "ask_user",
)

MAIN_ONLY_SYSTEM_TOOLS: frozenset[str] = frozenset(
    {"search_history", "rename_thread", "send_update", "export_file", "task"}
)

FILE_SYSTEM_TOOLS: tuple[str, ...] = (
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
)

MCP_RESOURCE_TOOL_NAMES: tuple[str, ...] = (
    "list_mcp_resources",
    "list_mcp_resource_templates",
    "read_mcp_resource",
)

MCP_RESOURCE_GRANT_PREFIX = "builtin:mcp_resources:"
MCP_RESOURCE_GRANT_RE = re.compile(r"^builtin:mcp_resources:([A-Za-z0-9_-]{1,120}):([1-9][0-9]*)$")

RESERVED_MODEL_NAMES: frozenset[str] = frozenset(
    {
        *SYSTEM_TOOL_NAMES,
        *MCP_RESOURCE_TOOL_NAMES,
        "generate_image",
        "mention_agent",
        "read_todos",
        "read_skill",
        "execute",
        "delegate_to_agents",
    }
)

SYSTEM_TOOL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "ls": {
        "id": "ls",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "read_file": {
        "id": "read_file",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "write_file": {
        "id": "write_file",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": True,
        "depends_on": (),
    },
    "edit_file": {
        "id": "edit_file",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": True,
        "depends_on": (),
    },
    "delete": {
        "id": "delete",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": True,
        "depends_on": (),
    },
    "glob": {
        "id": "glob",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "grep": {
        "id": "grep",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "task": {
        "id": "task",
        "source": "Deep Agents",
        "category": "system",
        "scope": "main_only",
        "main_only": True,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "write_todos": {
        "id": "write_todos",
        "source": "LangChain",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "ask_user": {
        "id": "ask_user",
        "source": "AgentOS using LangGraph",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "web_search": {
        "id": "web_search",
        "source": "AgentOS",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": True,
        "mutates_files": False,
        "depends_on": (),
    },
    "web_fetch": {
        "id": "web_fetch",
        "source": "AgentOS",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": True,
        "mutates_files": False,
        "depends_on": (),
    },
    "apply_patch": {
        "id": "apply_patch",
        "source": "AgentOS",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": True,
        "depends_on": ("write_file", "edit_file", "delete"),
    },
    "export_file": {
        "id": "export_file",
        "source": "AgentOS",
        "category": "system",
        "scope": "main_only",
        "main_only": True,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": ("read_file",),
    },
    "current_time": {
        "id": "current_time",
        "source": "AgentOS",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "tool_search": {
        "id": "tool_search",
        "source": "AgentOS",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "context_info": {
        "id": "context_info",
        "source": "AgentOS",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "compact_conversation": {
        "id": "compact_conversation",
        "source": "Deep Agents",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "search_history": {
        "id": "search_history",
        "source": "AgentOS",
        "category": "system",
        "scope": "main_only",
        "main_only": True,
        "read_only": True,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "send_update": {
        "id": "send_update",
        "source": "AgentOS",
        "category": "system",
        "scope": "main_only",
        "main_only": True,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "sleep": {
        "id": "sleep",
        "source": "AgentOS",
        "category": "system",
        "scope": "agent_and_subagent",
        "main_only": False,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
    "rename_thread": {
        "id": "rename_thread",
        "source": "AgentOS",
        "category": "system",
        "scope": "main_only",
        "main_only": True,
        "read_only": False,
        "network": False,
        "mutates_files": False,
        "depends_on": (),
    },
}

READ_ONLY_SYSTEM_TOOLS: frozenset[str] = frozenset(
    name for name, meta in SYSTEM_TOOL_DEFINITIONS.items() if meta["read_only"]
)

VOLATILE_READ_SYSTEM_TOOLS: frozenset[str] = frozenset(
    {"current_time", "context_info", "search_history", "tool_search"}
)


def expand_capability_groups(groups: Sequence[str]) -> list[str]:
    """Expand validated capability groups plus automatic core runtime tools into ordered `system_tools`."""
    if not groups:
        return []
    chosen: set[str] = set(AUTOMATIC_CORE_SYSTEM_TOOLS)
    for group in groups:
        chosen.update(CAPABILITY_GROUP_TOOLS[group])
    return [name for name in SYSTEM_TOOL_NAMES if name in chosen]


def capability_groups_for_system_tools(system_tools: Sequence[str]) -> list[str]:
    """Deterministically derive enabled `capability_groups` from a normalized `versions.system_tools` snapshot."""
    sys_set = set(system_tools)
    return [
        group
        for group in CAPABILITY_GROUP_NAMES
        if sys_set.issuperset(CAPABILITY_GROUP_TOOLS[group])
    ]


def partial_capability_groups(system_tools: Sequence[str]) -> list[str]:
    granted = set(system_tools)
    return [
        group
        for group, tools in CAPABILITY_GROUP_TOOLS.items()
        if granted.intersection(tools) and not granted.issuperset(tools)
    ]


def external_wire_name(tool_id: str) -> str:
    """Return model-safe wire name for an external wheel or MCP tool ID."""
    if (
        tool_id in RESERVED_MODEL_NAMES
        or tool_id.startswith("agentos_wheel_")
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool_id)
    ):
        digest = hashlib.sha256(tool_id.encode("utf-8")).hexdigest()[:48]
        return f"agentos_wheel_{digest}"
    return tool_id


def parse_mcp_resource_grant(grant_id: str) -> tuple[str, int] | None:
    match = MCP_RESOURCE_GRANT_RE.fullmatch(grant_id)
    if match is None:
        return None
    return match.group(1), int(match.group(2))


def format_mcp_resource_grant(server_id: str, identity_gen: int) -> str:
    return f"{MCP_RESOURCE_GRANT_PREFIX}{server_id}:{identity_gen}"


def is_platform_search_id(tool_id: str, *, legacy_search_digest: str | None) -> bool:
    if tool_id == "builtin:web_search":
        return True
    return bool(tool_id == "web_search" and legacy_search_digest is None)


def normalize_version_tools(
    raw_system_tools: Any,
    raw_tools: Any,
    *,
    legacy_search_digest: str | None,
) -> tuple[list[str], list[str]]:
    """Normalize `(system_tools, tools)` from a stored or legacy `versions` / `pending_routes` row."""
    tools_list = [str(item) for item in raw_tools] if isinstance(raw_tools, list) else []
    had_platform_search = any(
        is_platform_search_id(item, legacy_search_digest=legacy_search_digest)
        for item in tools_list
    )
    external_tools = [
        item
        for item in tools_list
        if not is_platform_search_id(item, legacy_search_digest=legacy_search_digest)
    ]
    if raw_system_tools is None:
        synthesized = list(LEGACY_DEFAULT_SYSTEM_TOOLS)
        if had_platform_search and "web_search" not in synthesized:
            synthesized.append("web_search")
        return synthesized, external_tools
    saved_set = (
        {str(item) for item in raw_system_tools if str(item) in SYSTEM_TOOL_DEFINITIONS}
        if isinstance(raw_system_tools, list)
        else set()
    )
    if had_platform_search:
        saved_set.add("web_search")
    ordered_system = [name for name in SYSTEM_TOOL_NAMES if name in saved_set]
    return ordered_system, external_tools


def effective_scope_system_tools(
    system_tools: Sequence[str],
    *,
    is_child: bool,
) -> list[str]:
    """Return effective authorized system tools for main or child subagent scope."""
    allowed = set(system_tools)
    if is_child:
        allowed -= MAIN_ONLY_SYSTEM_TOOLS
    return [name for name in SYSTEM_TOOL_NAMES if name in allowed]


def can_mention_peers_for_system_tools(system_tools: Sequence[str] | None) -> bool:
    """Return whether an Agent version's normalized system tools (`collaboration`) authorize `mention_agent`."""
    if system_tools is None:
        return True
    return "task" in system_tools


def resolve_persisted_call_target(
    call_name: str,
    *,
    system_tools_raw: Sequence[str] | None,
    normalized_system_tools: Sequence[str],
    external_tools: Sequence[str],
    framework: bool = False,
    has_image_generation: bool = False,
) -> tuple[Literal["system", "external", "mcp_resource", "unknown"], str]:
    """Resolve a persisted checkpoint ToolCall or historical receipt name against the pinned version."""
    alias_to_ext = {
        external_wire_name(ext_id): ext_id
        for ext_id in external_tools
        if not ext_id.startswith(MCP_RESOURCE_GRANT_PREFIX)
    }
    if call_name in alias_to_ext:
        return ("external", alias_to_ext[call_name])
    if call_name in MCP_RESOURCE_TOOL_NAMES and any(
        ext_id.startswith(MCP_RESOURCE_GRANT_PREFIX) for ext_id in external_tools
    ):
        return ("mcp_resource", call_name)
    if (
        not framework
        and call_name in external_tools
        and not call_name.startswith(MCP_RESOURCE_GRANT_PREFIX)
        and (system_tools_raw is None or call_name not in normalized_system_tools)
        and not (call_name == "generate_image" and has_image_generation)
    ):
        return ("external", call_name)
    if call_name == "generate_image" and has_image_generation:
        return ("system", "generate_image")
    if call_name in normalized_system_tools:
        return ("system", call_name)
    return ("unknown", call_name)


def strip_url_for_diagnostics(raw_url: str) -> str:
    """Strip userinfo, query string and fragment from a URL before writing receipts or traces."""
    trimmed = raw_url.strip()
    if not trimmed:
        return ""
    try:
        parts = urlsplit(trimmed)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    host = parts.hostname or ""
    if not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    safe_path = parts.path or "/"
    return urlunsplit((scheme, netloc, safe_path, "", ""))[:512]


def _resolve_zone_sync(cleaned: str) -> ZoneInfo:
    return ZoneInfo(cleaned)


async def current_time_lookup(
    zone: str = "UTC",
    *,
    now_override: datetime | None = None,
) -> dict[str, Any]:
    """Return offline current time in UTC or a valid IANA time zone with zero network calls."""
    if not isinstance(zone, str):
        raise TypeError("invalid_timezone")
    cleaned = zone.strip()
    if (
        not cleaned
        or len(cleaned) > 128
        or cleaned.startswith("/")
        or ".." in cleaned
        or "\\" in cleaned
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        raise ValueError("invalid_timezone")
    try:
        zi = await asyncio.to_thread(_resolve_zone_sync, cleaned)
    except (ValueError, ZoneInfoNotFoundError, KeyError) as exc:
        raise ValueError("invalid_timezone") from exc
    instant = (now_override.astimezone(zi)) if now_override is not None else datetime.now(zi)
    offset = instant.utcoffset()
    if offset is None or int(offset.total_seconds()) == 0:
        offset_label = "UTC"
    else:
        total_minutes = int(offset.total_seconds() // 60)
        sign = "+" if total_minutes >= 0 else "-"
        abs_minutes = abs(total_minutes)
        offset_label = f"UTC{sign}{abs_minutes // 60:02d}:{abs_minutes % 60:02d}"
    return {
        "time": instant.isoformat(timespec="seconds"),
        "utc_time": instant.astimezone(UTC).isoformat(timespec="seconds"),
        "timezone": zi.key,
        "utc_offset": offset_label,
        "abbreviation": instant.tzname() or offset_label,
        "source": "Worker clock (IANA time zone)",
    }


def sanitize_tool_diagnostic_args(
    tool_name: str,
    raw_args: Any,
    *,
    framework: bool = True,
) -> dict[str, Any]:
    """Allowlist tool call arguments for receipts, traces, input deltas, NOTIFY frames and OTLP logs."""
    if tool_name == "execute":
        return {}
    if not isinstance(raw_args, Mapping):
        return {}
    if not framework and tool_name not in MCP_RESOURCE_TOOL_NAMES:
        scrubbed = _scrub_external_diagnostic_value(raw_args)
        return scrubbed if isinstance(scrubbed, dict) else {}
    out: dict[str, Any] = {}
    if tool_name in ("ls", "read_file", "write_file", "edit_file", "delete", "export_file"):
        for key in ("file_path", "path"):
            val = raw_args.get(key)
            if isinstance(val, str):
                out[key] = val[:512]
        for num_key in ("offset", "limit"):
            num = raw_args.get(num_key)
            if isinstance(num, int) and not isinstance(num, bool):
                out[num_key] = num
        if tool_name == "write_file" and isinstance(raw_args.get("content"), str):
            out["content_chars"] = len(raw_args["content"])
        if tool_name == "edit_file":
            if isinstance(raw_args.get("old_string"), str):
                out["old_chars"] = len(raw_args["old_string"])
            if isinstance(raw_args.get("new_string"), str):
                out["new_chars"] = len(raw_args["new_string"])
            if isinstance(raw_args.get("replace_all"), bool):
                out["replace_all"] = raw_args["replace_all"]
        return out
    if tool_name in ("glob", "grep"):
        for key in ("path", "pattern"):
            val = raw_args.get(key)
            if isinstance(val, str):
                out[key] = val[:256] if key == "path" else f"<{len(val)} chars>"
        return out
    if tool_name == "apply_patch":
        ops = raw_args.get("operations")
        if isinstance(ops, list):
            out["operation_count"] = len(ops)
            paths: list[str] = []
            kinds: list[str] = []
            for item in ops[:20]:
                if isinstance(item, Mapping):
                    op_kind = item.get("op") or item.get("type")
                    if isinstance(op_kind, str):
                        kinds.append(op_kind[:16])
                    for pkey in ("path", "source", "destination"):
                        pval = item.get(pkey)
                        if isinstance(pval, str) and pval not in paths:
                            paths.append(pval[:256])
            out["operations"] = kinds
            out["paths"] = paths[:40]
        return out
    if tool_name == "web_search":
        kind = raw_args.get("kind")
        if isinstance(kind, str):
            out["kind"] = kind[:32]
        query = raw_args.get("query")
        if isinstance(query, str):
            out["query_chars"] = len(query)
        domains = raw_args.get("domains")
        if isinstance(domains, list):
            out["domains"] = [str(d)[:128] for d in domains[:10] if isinstance(d, str)]
        return out
    if tool_name == "web_fetch":
        url = raw_args.get("url")
        if isinstance(url, str):
            out["url"] = strip_url_for_diagnostics(url)
        return out
    if tool_name == "current_time":
        zone = raw_args.get("zone")
        if isinstance(zone, str):
            out["zone"] = zone[:128]
        return out
    if tool_name == "tool_search":
        if isinstance(raw_args.get("kind"), str):
            out["kind"] = str(raw_args["kind"])[:32]
        if isinstance(raw_args.get("query"), str):
            out["query_chars"] = len(str(raw_args["query"]))
        if isinstance(raw_args.get("cursor"), str):
            out["has_cursor"] = True
        return out
    if tool_name in ("context_info", "compact_conversation"):
        return out
    if tool_name == "search_history":
        if isinstance(raw_args.get("query"), str):
            out["query_chars"] = len(str(raw_args["query"]))
        if isinstance(raw_args.get("cursor"), str):
            out["has_cursor"] = True
        return out
    if tool_name == "send_update":
        if isinstance(raw_args.get("text"), str):
            out["text_chars"] = len(str(raw_args["text"]))
        return out
    if tool_name == "sleep":
        secs = raw_args.get("seconds")
        if isinstance(secs, int) and not isinstance(secs, bool):
            out["seconds"] = secs
        return out
    if tool_name == "rename_thread":
        title = raw_args.get("title")
        if isinstance(title, str):
            out["title_chars"] = len(title.strip())
        return out
    if tool_name == "task":
        sub = raw_args.get("subagent_type")
        if isinstance(sub, str):
            out["subagent_type"] = sub[:128]
        desc = raw_args.get("description") or raw_args.get("prompt")
        if isinstance(desc, str):
            out["prompt_chars"] = len(desc)
        return out
    if tool_name == "write_todos":
        todos = raw_args.get("todos")
        if isinstance(todos, list):
            out["todo_count"] = len(todos)
        return out
    if tool_name == "ask_user":
        if isinstance(raw_args.get("text"), str):
            out["text_chars"] = len(str(raw_args["text"]))
        opts = raw_args.get("options")
        if isinstance(opts, list):
            out["option_count"] = len(opts)
        return out
    if tool_name == "generate_image":
        if isinstance(raw_args.get("prompt"), str):
            out["prompt_chars"] = len(str(raw_args["prompt"]).strip())
        srcs = raw_args.get("source_images")
        if isinstance(srcs, list):
            out["source_image_count"] = len(srcs)
            if not srcs:
                out["source_images"] = []
            else:
                clean_srcs = [
                    vp
                    for p in srcs[:10]
                    if (vp := _clean_diagnostic_virtual_path(p)) is not None
                ]
                if clean_srcs:
                    out["source_images"] = clean_srcs
        ar = raw_args.get("aspect_ratio")
        if (
            isinstance(ar, str)
            and 1 <= len(ar) <= 16
            and all(ch.isalnum() or ch in ":._-" for ch in ar)
        ):
            out["aspect_ratio"] = ar
        sz = raw_args.get("size")
        if (
            isinstance(sz, str)
            and 1 <= len(sz) <= 16
            and all(ch.isalnum() or ch in "._-" for ch in sz)
        ):
            out["size"] = sz
        return out
    if tool_name in MCP_RESOURCE_TOOL_NAMES:
        for key in ("server", "server_id", "uri"):
            val = raw_args.get(key)
            if isinstance(val, str):
                out[key] = strip_url_for_diagnostics(val) if val.startswith(("http://", "https://")) else val[:256]
        if isinstance(raw_args.get("cursor"), str):
            out["has_cursor"] = True
        if isinstance(raw_args.get("variables"), Mapping):
            out["variable_keys"] = sorted(str(k)[:64] for k in list(raw_args["variables"].keys())[:20])
        return out
    # External MCP / wheel tools: preserve structured arguments while stripping URL query strings and binary blobs.
    scrubbed = _scrub_external_diagnostic_value(raw_args)
    return scrubbed if isinstance(scrubbed, dict) else {}


def _clean_diagnostic_virtual_path(raw_path: Any) -> str | None:
    if not isinstance(raw_path, str):
        return None
    trimmed = raw_path.strip()
    if (
        not trimmed
        or len(trimmed) > 256
        or not trimmed.startswith("/")
        or trimmed.endswith("/")
    ):
        return None
    parts = [seg for seg in trimmed.split("/") if seg]
    if len(parts) < 2 or len(parts) > 8:
        return None
    for seg in parts:
        if (
            seg in (".", "..")
            or len(seg) > 64
            or not all(ch.isalnum() or ch in "._-" for ch in seg)
        ):
            return None
    return "/" + "/".join(parts)


def _scrub_external_diagnostic_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "<nested>"
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        if value.startswith(("http://", "https://")):
            return strip_url_for_diagnostics(value)
        if value.startswith("data:") and ";base64," in value[:128]:
            return f"<data_uri[{len(value)} chars]>"
        return value
    if isinstance(value, list):
        out_list = []
        for item in value[:50]:
            if isinstance(item, Mapping) and item.get("type") == "image":
                out_list.append(
                    {
                        "type": "image",
                        "mimeType": item.get("mimeType") or item.get("mime_type"),
                        "omitted_bytes": True,
                    }
                )
            else:
                out_list.append(_scrub_external_diagnostic_value(item, depth=depth + 1))
        return out_list
    if isinstance(value, Mapping):
        out_dict: dict[str, Any] = {}
        for k, v in list(value.items())[:50]:
            sk = str(k)[:64]
            if isinstance(v, str) and (
                sk in ("base64", "image_bytes")
                or (sk == "data" and len(v) > 256 and " " not in v[:256])
            ):
                out_dict[sk] = f"<omitted[{len(v)} chars]>"
            else:
                out_dict[sk] = _scrub_external_diagnostic_value(v, depth=depth + 1)
        return out_dict
    return str(value)[:256]


_ALLOWED_WEB_ERROR_REASONS: dict[tuple[str, str], frozenset[str]] = {
    ("web_fetch", "fetch_destination_denied"): frozenset({"dns_non_public"}),
    ("web_fetch", "fetch_timeout"): frozenset({"dns_lookup_failed"}),
    ("web_fetch", "fetch_network_error"): frozenset({"dns_lookup_failed"}),
    ("web_search", "search_unavailable"): frozenset({"dns_non_public", "dns_lookup_failed"}),
    ("web_search", "search_timeout"): frozenset({"dns_lookup_failed"}),
}


def allowed_web_error_reason(tool_name: str, error_code: str, reason: object) -> str | None:
    if not isinstance(reason, str):
        return None
    if reason in _ALLOWED_WEB_ERROR_REASONS.get((tool_name, error_code), ()):
        return reason
    return None


def sanitize_tool_diagnostic_result(
    tool_name: str,
    raw_result: Any,
    *,
    framework: bool = True,
) -> Any:
    """Allowlist tool result metadata for receipts, traces, input deltas, NOTIFY frames and OTLP logs."""
    if not framework and tool_name not in MCP_RESOURCE_TOOL_NAMES:
        scrubbed_ext = _scrub_external_diagnostic_value(raw_result)
        if isinstance(scrubbed_ext, str):
            stripped_ext = scrubbed_ext.strip()
            if stripped_ext.startswith(("{", "[")):
                try:
                    scrubbed_ext = _scrub_external_diagnostic_value(json.loads(stripped_ext))
                except ValueError:
                    pass
        if isinstance(scrubbed_ext, dict) and "error" in scrubbed_ext and "reason" in scrubbed_ext:
            scrubbed_ext = {k: v for k, v in scrubbed_ext.items() if k != "reason"}
        return scrubbed_ext
    parsed: Any = raw_result
    if isinstance(raw_result, str):
        stripped = raw_result.strip()
        if stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                parsed = raw_result
    if tool_name == "execute" or (
        tool_name == "export_file" and isinstance(parsed, Mapping) and parsed.get("sandbox")
    ):
        if not isinstance(parsed, Mapping):
            return {}
        return {
            k: parsed[k] for k in ("sandbox", "generation", "exit_code", "elapsed_ms", "background",
                                   "truncated", "scope", "size", "sha256", "mime", "error")
            if k in parsed and type(parsed[k]) in (int, bool, str, type(None))
            and len(str(parsed[k])) <= 128
        }
    if isinstance(parsed, Mapping):
        err = parsed.get("error")
        if isinstance(err, str):
            out_err: dict[str, Any] = {"error": err[:128]}
            safe_reason = allowed_web_error_reason(tool_name, err, parsed.get("reason"))
            if safe_reason is not None:
                out_err["reason"] = safe_reason
            for safe_key in (
                "status_code",
                "path",
                "tool",
                "server",
                "limit_bytes",
                "max_seconds",
                "remaining_image_calls",
                "max_image_calls",
            ):
                if safe_key in parsed and isinstance(parsed[safe_key], (str, int, float, bool)):
                    out_err[safe_key] = parsed[safe_key]
            return out_err
        if tool_name == "generate_image":
            return {
                k: parsed[k]
                for k in (
                    "path",
                    "file_id",
                    "mime_type",
                    "width",
                    "height",
                    "size_bytes",
                    "digest",
                    "model",
                    "visual_check_available",
                    "remaining_image_calls",
                )
                if k in parsed and isinstance(parsed[k], (str, int, float, bool))
            }
        if tool_name == "web_fetch":
            return {
                k: (
                    strip_url_for_diagnostics(str(parsed[k]))
                    if k in ("original_url", "final_url") and isinstance(parsed.get(k), str)
                    else parsed[k]
                )
                for k in (
                    "original_url",
                    "final_url",
                    "title",
                    "content_type",
                    "retrieved_at",
                    "truncated",
                    "text_chars",
                    "status_code",
                )
                if k in parsed
            } | (
                {"text_chars": len(parsed["text"])}
                if "text" in parsed and isinstance(parsed["text"], str) and "text_chars" not in parsed
                else {}
            )
        if tool_name == "web_search":
            res_out: dict[str, Any] = {}
            for k in ("timezone", "time", "condition", "temperature_c", "location", "source"):
                if k in parsed and isinstance(parsed[k], (str, int, float, bool)):
                    res_out[k] = parsed[k]
            if isinstance(parsed.get("results"), list):
                items = []
                for item in parsed["results"][:10]:
                    if isinstance(item, Mapping):
                        entry: dict[str, Any] = {}
                        if isinstance(item.get("title"), str):
                            entry["title"] = item["title"][:160]
                        if isinstance(item.get("url"), str):
                            entry["url"] = strip_url_for_diagnostics(item["url"])
                        items.append(entry)
                res_out["result_count"] = len(parsed["results"])
                res_out["results"] = items
            return res_out
        if tool_name == "apply_patch":
            return {
                k: parsed[k]
                for k in ("applied", "added", "updated", "moved", "deleted", "paths", "operation_count")
                if k in parsed
            }
        if tool_name == "export_file":
            return {
                k: parsed[k]
                for k in ("file_id", "display_name", "mime_type", "size_bytes", "source_path", "digest")
                if k in parsed
            }
        if tool_name in ("current_time", "context_info", "sleep", "send_update", "rename_thread", "compact_conversation"):
            return {
                str(k)[:64]: v
                for k, v in parsed.items()
                if isinstance(v, (str, int, float, bool, list)) and str(k) != "summary"
            }
        if tool_name in ("tool_search", "search_history", *MCP_RESOURCE_TOOL_NAMES):
            summary_out: dict[str, Any] = {}
            for k in ("count", "total", "truncated", "next_cursor", "server", "uri", "mime_type"):
                if k in parsed and (
                    isinstance(parsed[k], (str, int, float, bool))
                    or (parsed[k] is None and k == "next_cursor")
                ):
                    summary_out[k] = parsed[k]
            for list_key in ("items", "todos", "matches", "resources", "templates"):
                if isinstance(parsed.get(list_key), list):
                    summary_out[f"{list_key}_count"] = len(parsed[list_key])
            if isinstance(parsed.get("text"), str):
                summary_out["text_chars"] = len(parsed["text"])
            return summary_out
        if tool_name in SYSTEM_TOOL_DEFINITIONS:
            return {
                str(k)[:64]: v
                for k, v in parsed.items()
                if isinstance(v, (str, int, float, bool))
                and str(k) not in ("content", "text", "body", "html", "patch", "data", "base64")
            }
        # External MCP / plugin structured dict: scrub URL query strings and binary image payloads.
        res_scrubbed = _scrub_external_diagnostic_value(parsed)
        return res_scrubbed if isinstance(res_scrubbed, dict) else {"value": res_scrubbed}
    if tool_name not in SYSTEM_TOOL_DEFINITIONS and tool_name not in MCP_RESOURCE_TOOL_NAMES:
        return _scrub_external_diagnostic_value(raw_result)
    if isinstance(parsed, list):
        return {"item_count": len(parsed)}
    if isinstance(parsed, str):
        return {"char_count": len(parsed), "line_count": parsed.count("\n") + (1 if parsed else 0)}
    return {"ok": True}
