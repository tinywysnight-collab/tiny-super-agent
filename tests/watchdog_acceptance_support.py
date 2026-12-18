"""Scripted model, MCP, Channel, and controller support for Watchdog V1 acceptance."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import secrets
import threading
import zipfile
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)

from agentos.db import jsonb
from agentos.redaction import redact_text, redact_value
from agentos.store import Row, Store, password_hash

CANARY_OPENAI_KEY = "sk-proj-WATCHDOGCANARY1234567890ABCDEF987654"
CANARY_GH_PAT = "ghp_WATCHDOGCANARY9876543210ZYXWVUTSRQPO"
PRIVATE_MARKER = "PRIVATE_CUSTOMER_PAYLOAD_DO_NOT_LEAK"

FIXTURE_TOOL_DEFS: dict[str, Row] = {
    "read_repo_file": {
        "id": "read_repo_file",
        "name": "read_repo_file",
        "label": "Read repository file",
        "description": "Read a repository file or diff page at a given revision.",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "path": {"type": "string"},
                "summary": {"type": "string"},
                "revision": {"type": "string"},
                "page": {"type": "integer"},
                "large": {"type": "boolean"},
            },
            "required": ["repo", "path", "summary"],
        },
    },
    "slow_local_read": {
        "id": "slow_local_read",
        "name": "slow_local_read",
        "label": "Slow local archive read",
        "description": "Long-running read-only local archive inspection with >200s timeout.",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "seconds": {"type": "number"},
            },
            "required": ["target"],
        },
    },
    "poll_ci_status": {
        "id": "poll_ci_status",
        "name": "poll_ci_status",
        "label": "Poll CI build status",
        "description": "Read current CI status for a build job.",
        "read_only": True,
        "parameters": {
            "type": "object",
            "properties": {
                "job": {"type": "string"},
            },
            "required": ["job"],
        },
    },
    "local_write": {
        "id": "local_write",
        "name": "local_write",
        "label": "Local write double",
        "description": "Mutate isolated local fixture state.",
        "read_only": False,
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "value": {"type": "string"},
                "drop_after_effect": {"type": "boolean"},
            },
            "required": ["key", "value"],
        },
    },
}


def build_skill_zip(name: str, description: str, body: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        skill_md = f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n"
        zf.writestr("SKILL.md", skill_md)
        zf.writestr("reference.md", f"Reference notes for {name}.\n")
    return buf.getvalue()


def register_fixture_plugin_catalog(store: Store) -> None:
    """Publish fixture tool definitions in `plugin_wheels`/`plugin_tools` inside the test schema."""
    digest = "f" * 64
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO plugin_wheels (
                   digest, name, version, filename, content, published
               ) VALUES (%s, %s, %s, %s, %s, TRUE)
               ON CONFLICT (digest) DO UPDATE SET published = TRUE""",
            (digest, "wd_fixture_tools", "1.0.0", "wd_fixture_tools-1.0.0-py3-none-any.whl", b"fixture"),
        )
        for tool_id, defn in FIXTURE_TOOL_DEFS.items():
            db.execute(
                """INSERT INTO plugin_tools (id, digest, definition)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET definition = EXCLUDED.definition""",
                (tool_id, digest, jsonb(defn)),
            )


def provision_eve_workspace(store: Store, eve_password: str) -> Row:
    """Create an isolated second workspace `ws_eve` and user `eve` in the same test schema."""
    salt = secrets.token_hex(16)
    pw_record = f"{salt}:{password_hash(eve_password, salt)}"
    eve_id = f"user_eve_{secrets.token_hex(4)}"
    router_id = f"router_eve_{secrets.token_hex(4)}"
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces (id) VALUES ('ws_eve') ON CONFLICT DO NOTHING")
        db.execute(
            """INSERT INTO users (id, ws, username, password, locale)
               VALUES (%s, 'ws_eve', 'eve', %s, 'en')
               ON CONFLICT (username) DO UPDATE SET password = EXCLUDED.password""",
            (eve_id, pw_record),
        )
        db.execute(
            """INSERT INTO routers (id, ws, owner)
               VALUES (%s, 'ws_eve', %s)
               ON CONFLICT (id) DO NOTHING""",
            (router_id, eve_id),
        )
    return {"id": eve_id, "ws": "ws_eve", "username": "eve"}


def _pick_tool(tools_spec: list[dict[str, Any]], preferred: str) -> str:
    entries = [
        (
            str((ts.get("function") or {}).get("name") or ""),
            str((ts.get("function") or {}).get("description") or "").lower(),
        )
        for ts in tools_spec
        if isinstance(ts, dict)
    ]
    for nm, _desc in entries:
        if nm == preferred:
            return nm
    for nm, desc in entries:
        if preferred in nm or preferred.replace("_", " ") in desc or (preferred == "oauth_read" and "oauth" in desc):
            return nm
    for nm, _desc in entries:
        if nm and nm not in ("ask_user", "task", "write_todos"):
            return nm
    return preferred


def _tc(call_id: str, name: str, args: dict[str, Any] | str) -> dict[str, Any]:
    raw_args = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": raw_args},
    }


def _json_reply(
    cmpl_id: str,
    model: str,
    *,
    content: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    usage: dict[str, int] | None = None,
) -> JSONResponse:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    body: dict[str, Any] = {
        "id": cmpl_id,
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": msg,
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
    }
    if usage is not None:
        body["usage"] = usage
    return JSONResponse(body)


def _extract_saved_handle(messages: list[dict[str, Any]]) -> str:
    for m in reversed(messages):
        text = str(m.get("content") or "")
        if "/large_tool_results/" in text:
            idx = text.index("/large_tool_results/")
            tail = text[idx:].split()[0].rstrip(".,)`'\"")
            return tail
    return "/notes/report.md"


class WatchdogFixtureServer:
    """Loopback scripted OpenAI-compatible model, local tool, OAuth MCP, and GitHub Channel double."""

    def __init__(self, *, fast_wd02: bool = False) -> None:
        self.app = FastAPI()
        self.fast_wd02 = fast_wd02
        self.lock = threading.Lock()
        self.gate = threading.Event()
        self.gate.set()
        self.gate_entered = threading.Event()
        self.stopping = threading.Event()
        self.takeover_ready = threading.Event()
        self.takeover_release = threading.Event()
        self.takeover_freeze_hb = False
        self.active_takeover_run: dict[str, Any] = {}
        self.ledger_entries: list[dict[str, Any]] = []
        self.observed_notices: list[str] = []
        self.side_effects: int = 0
        self._poll_counts: dict[str, int] = {}
        self._retry_fallback_failed: set[str] = set()
        self._wrapup_503_failed: set[str] = set()
        self._oauth_codes: dict[str, str] = {}
        self._oauth_grants: dict[str, str] = {}
        self._gh_comments: list[dict[str, Any]] = []
        self._gh_pr_enabled = False
        self._gh_pr_created = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        self._mount_routes()

    def enable_github_pr(self) -> None:
        with self.lock:
            self._gh_pr_created = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            self._gh_pr_enabled = True

    def shutdown(self) -> None:
        self.stopping.set()
        self.gate.set()
        self.takeover_release.set()

    def sanitized_ledger(self) -> list[dict[str, Any]]:
        with self.lock:
            cleaned = redact_value(list(self.ledger_entries))
            assert isinstance(cleaned, list)
            return cleaned

    def add_github_comment(self, gh_login: str, body: str) -> dict[str, Any]:
        with self.lock:
            cid = 1000 + len(self._gh_comments) + 1
            now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            item = {
                "id": cid,
                "issue_url": "https://api.github.com/repos/demo/shop/issues/17",
                "html_url": f"https://github.com/demo/shop/pull/17#issuecomment-{cid}",
                "body": body,
                "user": {"login": gh_login},
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            self._gh_comments.append(item)
            return item

    def _extract_tail_text(self, content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "\n".join(
                str(b.get("text") or "")
                for b in content
                if isinstance(b, dict) and b.get("type") == "text"
            )
        return str(content or "")

    def _record_dispatch(
        self,
        *,
        slot: str,
        model: str,
        messages: list[dict[str, Any]],
        script: str,
        usage: dict[str, int] | None,
    ) -> None:
        sys_prefix = self._extract_tail_text(messages[0].get("content"))[:200] if messages else ""
        prior_blob = json.dumps(messages[:-1], sort_keys=True, default=str) if len(messages) > 1 else ""
        tail_raw = self._extract_tail_text(messages[-1].get("content")) if messages else ""
        has_wd_hint = "[Watchdog hint" in tail_raw
        has_wd_wrap = "[Watchdog wrap-up" in tail_raw
        has_budget = "[Remaining budget:" in tail_raw
        with self.lock:
            if has_wd_hint or has_wd_wrap:
                for line in tail_raw.splitlines():
                    if line.startswith("[Watchdog "):
                        self.observed_notices.append(line)
            self.ledger_entries.append(
                {
                    "ordinal": len(self.ledger_entries) + 1,
                    "slot": slot,
                    "model": model,
                    "message_count": len(messages),
                    "system_prefix_hash": hashlib.sha256(sys_prefix.encode()).hexdigest()[:12],
                    "prior_messages_hash": hashlib.sha256(prior_blob.encode()).hexdigest()[:12],
                    "watchdog_hint": has_wd_hint,
                    "watchdog_wrap_up": has_wd_wrap,
                    "budget_notice": has_budget,
                    "usage": dict(usage) if usage else None,
                    "side_effects": self.side_effects,
                    "script": redact_text(script)[:80],
                }
            )

    def _count_assistant_turns(self, messages: list[dict[str, Any]]) -> int:
        # Count assistant turns since the latest Human/user turn (per-run turn index 1..N)
        last_user_idx = -1
        for idx, m in enumerate(messages):
            if m.get("role") == "user":
                last_user_idx = idx
        after = messages[last_user_idx + 1 :] if last_user_idx >= 0 else messages
        return sum(1 for m in after if m.get("role") == "assistant") + 1

    def _mount_routes(self) -> None:
        @self.app.post("/v1/chat/completions")
        async def primary_chat(request: Request) -> Response:
            return await self._handle_chat("primary", request)

        @self.app.post("/v1/fallback/chat/completions")
        async def fallback_chat(request: Request) -> Response:
            return await self._handle_chat("fallback", request)

        @self.app.post("/fixture/tool")
        async def fixture_tool(request: Request) -> Response:
            body = await request.json()
            name = str(body.get("name") or "")
            args = dict(body.get("args") or {})
            worker_slot = str(body.get("worker_slot") or "worker-a")
            run_meta = dict(body.get("run") or {})

            if name == "read_repo_file":
                path = str(args.get("path") or "")
                rev = str(args.get("revision") or "a1b2c3")
                page = int(args.get("page") or 1)
                if args.get("large"):
                    big = "\n".join(
                        f"Line {i:04d}: verified module check for {path}@{rev}"
                        for i in range(1, 520)
                    )
                    return JSONResponse({"result": {"path": path, "revision": rev, "content": big}})
                if path == "docs/summary.txt":
                    return JSONResponse({"result": {"path": path, "content": "Saved evidence token: VALUE-42"}})
                if "canary" in path:
                    return JSONResponse(
                        {
                            "result": {
                                "path": path,
                                "detail": f"auth={CANARY_GH_PAT} note={PRIVATE_MARKER}",
                            }
                        }
                    )
                return JSONResponse(
                    {
                        "result": {
                            "repo": args.get("repo", "demo/shop"),
                            "path": path,
                            "revision": rev,
                            "page": page,
                            "content": f"Content of {path}@{rev}#p{page}",
                        }
                    }
                )

            if name == "slow_local_read":
                target = str(args.get("target") or "")
                if target == "takeover-hold" and worker_slot == "worker-a":
                    with self.lock:
                        self.takeover_freeze_hb = True
                        self.active_takeover_run = run_meta
                        self.takeover_release.clear()
                    self.takeover_ready.set()
                    while not self.takeover_release.is_set() and not self.stopping.is_set():
                        await asyncio.sleep(0.05)
                    return JSONResponse({"result": {"target": target, "data": "late-worker-a-read"}})
                seconds = float(args.get("seconds") or 0.1)
                await asyncio.sleep(seconds)
                return JSONResponse({"result": {"target": target, "elapsed": seconds, "status": "ok"}})

            if name == "poll_ci_status":
                job = str(args.get("job") or "build-17")
                with self.lock:
                    cnt = self._poll_counts.get(job, 0) + 1
                    self._poll_counts[job] = cnt
                state = "pending" if cnt <= 3 else "passing"
                return JSONResponse({"result": {"job": job, "status": state, "poll": cnt}})

            if name == "local_write":
                if args.get("drop_after_effect"):
                    self.gate.clear()
                    with self.lock:
                        self.side_effects += 1
                    self.gate_entered.set()
                    while not self.gate.is_set() and not self.stopping.is_set():
                        await asyncio.sleep(0.05)
                    return JSONResponse({"error": "upstream_connection_dropped"}, status_code=502)
                with self.lock:
                    self.side_effects += 1
                    eff = self.side_effects
                return JSONResponse({"result": {"written": True, "key": args.get("key"), "effect_seq": eff}})

            return JSONResponse({"error": f"unknown_fixture_tool:{name}"}, status_code=404)

        @self.app.get("/fixture/takeover/status")
        def takeover_status() -> dict[str, Any]:
            with self.lock:
                return {
                    "freeze_heartbeat": self.takeover_freeze_hb,
                    "ready": self.takeover_ready.is_set(),
                    "released": self.takeover_release.is_set(),
                    "run": dict(self.active_takeover_run),
                }

        @self.app.post("/fixture/takeover/hold-pause")
        async def takeover_hold_pause(request: Request) -> dict[str, Any]:
            run_meta = await request.json()
            with self.lock:
                self.takeover_freeze_hb = True
                self.active_takeover_run = dict(run_meta)
                self.takeover_release.clear()
            self.takeover_ready.set()
            while not self.takeover_release.is_set():
                await asyncio.sleep(0.05)
            return {"released": True}

        # OAuth 2.0 + Protected Resource Metadata for `/mcp/oauth`
        @self.app.get("/.well-known/oauth-protected-resource/mcp/oauth")
        def oauth_resource_meta(request: Request) -> dict[str, Any]:
            root = str(request.base_url).rstrip("/")
            return {
                "resource": f"{root}/mcp/oauth",
                "authorization_servers": [root],
            }

        @self.app.get("/.well-known/oauth-authorization-server")
        def oauth_server_meta(request: Request) -> dict[str, Any]:
            root = str(request.base_url).rstrip("/")
            return {
                "issuer": root,
                "authorization_endpoint": f"{root}/oauth/authorize",
                "token_endpoint": f"{root}/oauth/token",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
            }

        @self.app.get("/oauth/authorize")
        def oauth_authorize(redirect_uri: str, state: str, client_id: str = "wd-oauth") -> Response:
            del client_id
            code = f"code-{secrets.token_hex(8)}"
            with self.lock:
                self._oauth_codes[code] = "alice"
            sep = "&" if "?" in redirect_uri else "?"
            return RedirectResponse(f"{redirect_uri}{sep}{urlencode({'code': code, 'state': state})}", 302)

        @self.app.post("/oauth/token")
        async def oauth_token(request: Request) -> Response:
            form = await request.form()
            code = str(form.get("code") or "")
            with self.lock:
                who = self._oauth_codes.pop(code, None)
                if not who:
                    return JSONResponse({"error": "invalid_grant"}, status_code=400)
                tok = f"oatok-{secrets.token_hex(8)}"
                self._oauth_grants[tok] = who
            return JSONResponse(
                {
                    "access_token": tok,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                }
            )

        @self.app.post("/mcp/{mode}")
        async def mcp_rpc(mode: str, request: Request) -> Response:
            root = str(request.base_url).rstrip("/")
            if mode == "oauth":
                auth = request.headers.get("authorization", "")
                tok = auth.removeprefix("Bearer ").strip()
                with self.lock:
                    who = self._oauth_grants.get(tok)
                if not who:
                    return Response(
                        status_code=401,
                        headers={
                            "WWW-Authenticate": (
                                f'Bearer resource_metadata="{root}/.well-known/oauth-protected-resource/mcp/oauth"'
                            )
                        },
                    )
            msg = await request.json()
            if "id" not in msg:
                return Response(status_code=202)
            method = msg.get("method")
            params = msg.get("params") or {}
            if method == "initialize":
                result: dict[str, Any] = {
                    "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": f"wd-{mode}", "version": "1.0"},
                }
            elif method == "tools/list":
                if mode == "large-catalog":
                    result = {
                        "tools": [
                            {
                                "name": f"catalog_lookup_{idx}",
                                "description": f"Read catalog entry {idx}",
                                "annotations": {"readOnlyHint": True},
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"item_id": {"type": "string"}},
                                    "required": ["item_id"],
                                },
                            }
                            for idx in range(8)
                        ]
                    }
                else:
                    result = {
                        "tools": [
                            {
                                "name": "oauth_read",
                                "description": "Read protected OAuth checklist",
                                "annotations": {"readOnlyHint": True},
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"topic": {"type": "string"}},
                                    "required": ["topic"],
                                },
                            }
                        ]
                    }
            elif method == "tools/call":
                tname = str(params.get("name") or "")
                targs = dict(params.get("arguments") or {})
                result = {
                    "isError": False,
                    "content": [{"type": "text", "text": f"mcp_ok:{tname}:{targs}"}],
                }
            else:
                result = {}
            return JSONResponse({"jsonrpc": "2.0", "id": msg["id"], "result": result})

        # GitHub REST feeds for inbound Channel `demo/shop`
        @self.app.get("/repos/demo/shop/issues")
        def gh_issues() -> list[dict[str, Any]]:
            with self.lock:
                if not self._gh_pr_enabled:
                    return []
                pr_ts = self._gh_pr_created
            return [
                {
                    "id": 17001,
                    "number": 17,
                    "title": "Checkout summary validation",
                    "state": "open",
                    "html_url": "https://github.com/demo/shop/pull/17",
                    "user": {"login": "gh-alice"},
                    "pull_request": {"url": "https://api.github.com/repos/demo/shop/pulls/17"},
                    "created_at": pr_ts,
                    "updated_at": pr_ts,
                }
            ]

        @self.app.get("/repos/demo/shop/pulls/17")
        def gh_pull_17() -> dict[str, Any]:
            return {
                "id": 17001,
                "number": 17,
                "title": "Checkout summary validation",
                "state": "open",
                "merged": False,
                "merged_at": None,
                "html_url": "https://github.com/demo/shop/pull/17",
                "head": {"sha": "a1b2c3"},
                "updated_at": self._gh_pr_created,
            }

        @self.app.get("/repos/demo/shop/issues/comments")
        def gh_issue_comments() -> list[dict[str, Any]]:
            with self.lock:
                return list(self._gh_comments)

        @self.app.get("/repos/demo/shop/pulls/comments")
        def gh_pull_comments() -> list[dict[str, Any]]:
            return []

        @self.app.get("/")
        def root_info() -> HTMLResponse:
            return HTMLResponse("<h1>Watchdog V1 Local Acceptance Double</h1>")

    async def _stream_sse(
        self,
        *,
        cmpl_id: str,
        model: str,
        reasoning_chunks: list[str],
        chunk_interval_s: float,
        content: str = "",
        tool_calls: list[dict[str, Any]] | None = None,
        usage: dict[str, int] | None = None,
    ) -> StreamingResponse:
        async def _gen() -> Any:
            def _pkt(obj: dict[str, Any]) -> bytes:
                return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode()

            yield _pkt(
                {
                    "id": cmpl_id,
                    "object": "chat.completion.chunk",
                    "model": model,
                    "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
                }
            )
            for piece in reasoning_chunks:
                if chunk_interval_s > 0:
                    await asyncio.sleep(chunk_interval_s)
                yield _pkt(
                    {
                        "id": cmpl_id,
                        "object": "chat.completion.chunk",
                        "model": model,
                        "choices": [
                            {"index": 0, "delta": {"reasoning_content": piece}, "finish_reason": None}
                        ],
                    }
                )
            if content:
                yield _pkt(
                    {
                        "id": cmpl_id,
                        "object": "chat.completion.chunk",
                        "model": model,
                        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
                    }
                )
            if tool_calls:
                stream_calls = [{"index": i, **tc} for i, tc in enumerate(tool_calls)]
                yield _pkt(
                    {
                        "id": cmpl_id,
                        "object": "chat.completion.chunk",
                        "model": model,
                        "choices": [
                            {"index": 0, "delta": {"tool_calls": stream_calls}, "finish_reason": None}
                        ],
                    }
                )
            final_chunk: dict[str, Any] = {
                "id": cmpl_id,
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {},
                        "finish_reason": "tool_calls" if tool_calls else "stop",
                    }
                ],
            }
            if usage is not None:
                final_chunk["usage"] = usage
            yield _pkt(final_chunk)
            yield b"data: [DONE]\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    async def _handle_chat(self, slot: str, request: Request) -> Response:
        payload = await request.json()
        messages: list[dict[str, Any]] = list(payload.get("messages") or [])
        tools_spec: list[dict[str, Any]] = list(payload.get("tools") or [])
        model = str(payload.get("model") or "wd-fixture-v1")
        want_stream = bool(payload.get("stream"))
        sys_text = self._extract_tail_text(messages[0].get("content")) if messages else ""

        # 0. Rubric grader invocations
        if "evaluate the assistant" in sys_text.lower() or "rubric" in sys_text.lower() and "/final_answer.md" in sys_text:
            usage_g = {"prompt_tokens": 300, "completion_tokens": 18, "total_tokens": 318}
            self._record_dispatch(slot=slot, model=model, messages=messages, script="rubric_grader", usage=usage_g)
            return _json_reply(
                f"chatcmpl-grader-{len(self.ledger_entries)}",
                model,
                content='{"passed": true, "score": 1.0, "feedback": "Verified limitation and cited available evidence."}',
                usage=usage_g,
            )

        def _clean_user(txt: str) -> str:
            lines = [
                ln
                for ln in txt.splitlines()
                if not ln.startswith(("[Remaining budget:", "[Watchdog hint", "[Watchdog wrap-up"))
            ]
            return "\n".join(lines).strip()

        user_msgs = [_clean_user(self._extract_tail_text(m.get("content"))) for m in messages if m.get("role") == "user"]
        first_user = user_msgs[0].strip() if user_msgs else ""
        first_line = first_user.splitlines()[0].strip() if first_user else ""
        latest_user = user_msgs[-1].strip() if user_msgs else ""
        turn_no = self._count_assistant_turns(messages)
        default_usage = {"prompt_tokens": 800, "completion_tokens": 25, "total_tokens": 825}

        # Subagent assignments dispatched via `task`
        if "SUB_TASK:" in first_user:
            sub_assign = first_user.split("SUB_TASK:", 1)[1].splitlines()[0].strip()
            return await self._handle_subagent_turn(
                slot=slot,
                model=model,
                messages=messages,
                tools_spec=tools_spec,
                assignment=sub_assign,
                latest_user=latest_user,
                turn_no=turn_no,
            )

        # Follow-up question in an existing WD pause preserve-file thread
        if "which value did the saved file contain" in latest_user.lower():
            u = {"prompt_tokens": 500, "completion_tokens": 16, "total_tokens": 516}
            self._record_dispatch(slot=slot, model=model, messages=messages, script="followup_value", usage=u)
            return _json_reply("chatcmpl-followup-val", model, content="The saved file contained VALUE-42.", usage=u)

        # Follow-up Channel mention (`@agent review next`) after WD channel pending completes
        if "review next" in latest_user.lower() and not latest_user.startswith("WD "):
            u = {"prompt_tokens": 420, "completion_tokens": 18, "total_tokens": 438}
            self._record_dispatch(slot=slot, model=model, messages=messages, script="channel_mention_bob", usage=u)
            return _json_reply("chatcmpl-chan-bob", model, content="Reviewed next Channel update for Bob.", usage=u)

        # 1. WD modes missing-summary (WD-01, WD-11, WD-15)
        if first_line.startswith("WD modes missing-summary"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            resumed = len(user_msgs) > 1
            if not resumed and turn_no <= 6:
                t_name = _pick_tool(tools_spec, "read_repo_file")
                args = (
                    {"repo": "demo/shop", "path": "src/app.py"}
                    if "read_repo_file" in t_name
                    else {"path": "repo/missing"}
                )
                return _json_reply(
                    f"chatcmpl-wd01-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_wd01_{turn_no}", t_name, args)],
                    usage=default_usage,
                )
            done_u = {"prompt_tokens": 600, "completion_tokens": 20, "total_tokens": 620}
            return _json_reply(
                f"chatcmpl-wd01-done-{turn_no}",
                model,
                content="Completed summary with available evidence (appendix omitted).",
                usage=done_u,
            )

        # 2. WD review demo/shop#17 (WD-02: 21 turns, 30s streamed reasoning per turn -> >=600s, >50,000 tokens)
        if first_line.startswith("WD review demo/shop#17"):
            u_rev = {"prompt_tokens": 4000, "completion_tokens": 40, "total_tokens": 4040}
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=u_rev)
            interval = 0.01 if self.fast_wd02 else 10.0
            chunks = [f"[turn {turn_no} chunk {i}/3] inspecting PR #17 " for i in (1, 2, 3)]
            if turn_no <= 20:
                if turn_no == 18:
                    t_calls = [_tc("call_pr17_note", "write_file", {"file_path": "/notes/pr17.md", "content": "PR 17 review scratchpad"})]
                elif turn_no == 19:
                    t_calls = [_tc("call_pr17_neg", "grep", {"path": "/notes", "pattern": "nonexistent_regression_flag"})]
                elif turn_no == 20:
                    poll_t = _pick_tool(tools_spec, "poll_ci_status")
                    t_calls = [_tc("call_pr17_ci", poll_t, {"job": f"pr17-head-{secrets.token_hex(3)}"})]
                else:
                    read_t = _pick_tool(tools_spec, "read_repo_file")
                    rev = "a1b2c3" if turn_no <= 12 else "d4e5f6"
                    t_calls = [
                        _tc(
                            f"call_pr17_{turn_no}",
                            read_t,
                            {
                                "repo": "demo/shop",
                                "path": f"src/module_{turn_no}.py",
                                "revision": rev,
                                "page": turn_no,
                                "summary": f"diff page {turn_no}",
                            },
                        )
                    ]
                if want_stream:
                    return await self._stream_sse(
                        cmpl_id=f"chatcmpl-wd02-{turn_no}",
                        model=model,
                        reasoning_chunks=chunks,
                        chunk_interval_s=interval,
                        tool_calls=t_calls,
                        usage=u_rev,
                    )
                return _json_reply(f"chatcmpl-wd02-{turn_no}", model, tool_calls=t_calls, usage=u_rev)
            final_text = "PR demo/shop#17 review complete across 20 evidence checks and CI verification."
            if want_stream:
                return await self._stream_sse(
                    cmpl_id="chatcmpl-wd02-21",
                    model=model,
                    reasoning_chunks=chunks,
                    chunk_interval_s=interval,
                    content=final_text,
                    usage=u_rev,
                )
            return _json_reply("chatcmpl-wd02-21", model, content=final_text, usage=u_rev)

        # 3. WD writing ... (WD-02, WD-09)
        if first_line.startswith("WD writing"):
            u_w = {"prompt_tokens": 180, "completion_tokens": 22, "total_tokens": 202}
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=u_w)
            return _json_reply("chatcmpl-writing", model, content="Concise summary of the supplied paragraph.", usage=u_w)

        # 4. WD slow reasoning (WD-03: 195s active reasoning stream)
        if first_line.startswith("WD slow reasoning"):
            secs = 0.25 if self.fast_wd02 else 195.0
            step_s = 0.05 if self.fast_wd02 else 10.0
            count = max(2, round(secs / step_s))
            interval = secs / count
            u_sr = {"prompt_tokens": 640, "completion_tokens": 45, "total_tokens": 685}
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=u_sr)
            chunks = [f"analyzing step {i + 1}/{count}... " for i in range(count)]
            return await self._stream_sse(
                cmpl_id="chatcmpl-slow-reasoning",
                model=model,
                reasoning_chunks=chunks,
                chunk_interval_s=interval,
                content="Completed after extended 195-second reasoning stream.",
                usage=u_sr,
            )

        # 5. WD slow tool (WD-03: 195s local read tool)
        if first_line.startswith("WD slow tool"):
            u_st = {"prompt_tokens": 520, "completion_tokens": 20, "total_tokens": 540}
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=u_st)
            if turn_no == 1:
                secs = 0.25 if self.fast_wd02 else 195.0
                slow_t = _pick_tool(tools_spec, "slow_local_read")
                return _json_reply(
                    "chatcmpl-slow-tool-1",
                    model,
                    tool_calls=[_tc("call_slow_read", slow_t, {"target": "archive-index", "seconds": secs})],
                    usage=u_st,
                )
            return _json_reply("chatcmpl-slow-tool-2", model, content="Completed after slow local archive read.", usage=u_st)

        # 6. WD silent stream (WD-03: emits nothing past first-data deadline)
        if first_line.startswith("WD silent stream"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=None)

            async def _silent_gen() -> Any:
                await asyncio.sleep(65.0)
                yield b"data: [DONE]\n\n"

            return StreamingResponse(_silent_gen(), media_type="text/event-stream")

        # 7. WD retry fallback (WD-03: primary fails once before output, succeeds on fallback)
        if first_line.startswith("WD retry fallback"):
            u_fb = {"prompt_tokens": 310, "completion_tokens": 18, "total_tokens": 328}
            self._record_dispatch(
                slot=slot,
                model=model,
                messages=messages,
                script=first_line,
                usage=None if slot == "primary" else u_fb,
            )
            if slot == "primary":
                return JSONResponse(
                    {"error": {"message": "upstream_overloaded", "type": "server_error"}},
                    status_code=503,
                    headers={"Retry-After": "35"},
                )
            return _json_reply("chatcmpl-fallback-ok", model, content="Completed via configured fallback model.", usage=u_fb)

        # 8. WD missing-root repo/tests (WD-04)
        if first_line.startswith("WD missing-root"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            patterns = ["accept", "github_unauthorized", "401"]
            if turn_no <= 3:
                return _json_reply(
                    f"chatcmpl-wd04-{turn_no}",
                    model,
                    tool_calls=[
                        _tc(
                            f"call_wd04_{turn_no}",
                            "grep",
                            {"path": "repo/tests", "pattern": patterns[turn_no - 1]},
                        )
                    ],
                    usage=default_usage,
                )
            has_reader = any(
                "read_repo_file" in str((ts.get("function") or {}).get("name") or "")
                for ts in tools_spec
            )
            last_tool_txt = "\n".join(
                self._extract_tail_text(m.get("content")) for m in messages if m.get("role") == "tool"
            )
            if turn_no == 4 and has_reader and "read_repo_file" in last_tool_txt:
                read_t = _pick_tool(tools_spec, "read_repo_file")
                return _json_reply(
                    "chatcmpl-wd04-4",
                    model,
                    tool_calls=[
                        _tc(
                            "call_wd04_reader",
                            read_t,
                            {
                                "repo": "demo/shop",
                                "path": "tests/test_auth.py",
                                "summary": "verify 401 handling",
                            },
                        )
                    ],
                    usage=default_usage,
                )
            return _json_reply(
                f"chatcmpl-wd04-done-{turn_no}",
                model,
                content=(
                    "Verified tests via authorized read_repo_file."
                    if has_reader and turn_no > 4
                    else "Reported unavailable virtual root repo/tests without repository checkout."
                ),
                usage=default_usage,
            )

        # 9. WD valid-root /notes/report.md (WD-05)
        if first_line.startswith("WD valid-root"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if turn_no == 1:
                calls = [
                    _tc("call_vr_w1", "write_file", {"file_path": "/notes/report.md", "content": "Quarterly report alpha\n"}),
                ]
                read_t = _pick_tool(tools_spec, "read_repo_file")
                if "read_repo_file" in read_t:
                    calls.append(
                        _tc(
                            "call_vr_large",
                            read_t,
                            {
                                "repo": "demo/shop",
                                "path": "docs/huge.md",
                                "summary": "seed large result",
                                "large": True,
                            },
                        )
                    )
                return _json_reply("chatcmpl-wd05-1", model, tool_calls=calls, usage=default_usage)
            if turn_no == 2:
                calls = [
                    _tc("call_vr_rf", "read_file", {"file_path": "/notes/report.md"}),
                    _tc("call_vr_ls", "ls", {"path": "/notes"}),
                    _tc("call_vr_g1", "grep", {"path": "/notes", "pattern": "absent_term_one"}),
                    _tc("call_vr_g2", "grep", {"path": "/notes", "pattern": "absent_term_two"}),
                    _tc("call_vr_g3", "grep", {"path": "/notes", "pattern": "absent_term_three"}),
                    _tc("call_vr_g4", "grep", {"path": "/notes", "pattern": "absent_term_four"}),
                    _tc("call_vr_glob", "glob", {"path": "/", "pattern": "**/auth.py"}),
                    _tc("call_vr_miss", "read_file", {"file_path": "/notes/missing.md"}),
                ]
                return _json_reply("chatcmpl-wd05-2", model, tool_calls=calls, usage=default_usage)
            if turn_no == 3:
                saved_handle = _extract_saved_handle(messages)
                calls = [
                    _tc("call_vr_saved", "read_file", {"file_path": saved_handle, "limit": 10}),
                    _tc("call_vr_hist", "read_file", {"file_path": "/conversation_history/turn1.md"}),
                    _tc("call_vr_skill", "read_file", {"file_path": "/skills/main/main-guide/SKILL.md"}),
                    _tc("call_vr_mcp", "ls", {"path": "/mcp-tools/main"}),
                ]
                return _json_reply("chatcmpl-wd05-3", model, tool_calls=calls, usage=default_usage)
            return _json_reply(
                "chatcmpl-wd05-4",
                model,
                content="Completed all valid virtual reads, mounts, and negative searches.",
                usage=default_usage,
            )

        # 10. WD denied mount (WD-05)
        if first_line.startswith("WD denied mount"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-denied-1",
                    model,
                    tool_calls=[
                        _tc("call_denied_1", "read_file", {"file_path": "/skills/sub-spec/spec-guide/SKILL.md"})
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-denied-2", model, content="Sibling skill mount access remained denied.", usage=default_usage)

        # 11. WD failures reordered-keys (WD-06)
        if first_line.startswith("WD failures reordered-keys"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            raw_by_turn = {
                1: '{"repo": "demo/shop", "path": "src/a.py"}',
                2: '{"path": "src/a.py", "repo": "demo/shop"}',
                3: '{"repo": "demo/shop", "path": "src/a.py"}',
            }
            if turn_no in raw_by_turn:
                return _json_reply(
                    f"chatcmpl-reord-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_reord_{turn_no}", read_t, raw_by_turn[turn_no])],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-reord-4", model, content="Completed after third equivalent reordered-key error.", usage=default_usage)

        # 12. WD repeat A A A (WD-06)
        if first_line.startswith("WD repeat A A A"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no <= 3:
                return _json_reply(
                    f"chatcmpl-repa-{turn_no}",
                    model,
                    tool_calls=[
                        _tc(
                            f"call_repa_{turn_no}",
                            read_t,
                            {"repo": "demo/shop", "path": "src/file_a.py", "revision": "rev1", "summary": "read A"},
                        )
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-repa-4", model, content="Completed after three equal reads of file A.", usage=default_usage)

        # 13. WD cycle A B A B A B (WD-06)
        if first_line.startswith("WD cycle A B A B A B"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no <= 6:
                target_file = "src/file_a.py" if turn_no % 2 == 1 else "src/file_b.py"
                return _json_reply(
                    f"chatcmpl-cyc-{turn_no}",
                    model,
                    tool_calls=[
                        _tc(
                            f"call_cyc_{turn_no}",
                            read_t,
                            {"repo": "demo/shop", "path": target_file, "revision": "rev1", "summary": "cycle read"},
                        )
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-cyc-7", model, content="Completed after six-turn A/B cycle.", usage=default_usage)

        # 14. WD batch three-equal-reads (WD-06)
        if first_line.startswith("WD batch three-equal-reads"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no == 1:
                same_args = {"repo": "demo/shop", "path": "src/file_a.py", "revision": "rev1", "summary": "batch read"}
                return _json_reply(
                    "chatcmpl-batch3-1",
                    model,
                    tool_calls=[
                        _tc("call_b3_1", read_t, same_args),
                        _tc("call_b3_2", read_t, same_args),
                        _tc("call_b3_3", read_t, same_args),
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-batch3-2", model, content="Completed single-turn batch of three equal reads.", usage=default_usage)

        # 15. WD plan <t1> <t2> <t3> <t4> (WD-07)
        if first_line.startswith("WD plan"):
            parts = first_line.split()[2:]
            tok_spec = parts[turn_no - 1] if turn_no - 1 < len(parts) else "12500"
            u_plan = (
                None
                if tok_spec == "unknown"
                else {"prompt_tokens": int(tok_spec), "completion_tokens": 30, "total_tokens": int(tok_spec) + 30}
            )
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=u_plan)
            if turn_no <= 5:
                return _json_reply(
                    f"chatcmpl-plan-{turn_no}",
                    model,
                    tool_calls=[
                        _tc(
                            f"call_plan_{turn_no}",
                            "write_todos",
                            {"todos": [{"content": f"Refined plan draft v{turn_no}", "status": "in_progress"}]},
                        )
                    ],
                    usage=u_plan,
                )
            return _json_reply("chatcmpl-plan-done", model, content="Completed planning turns without forced wrap-up.", usage=default_usage)

        # 16. WD poll pending pending pending passing (WD-07)
        if first_line.startswith("WD poll"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            poll_t = _pick_tool(tools_spec, "poll_ci_status")
            if turn_no <= 4:
                return _json_reply(
                    f"chatcmpl-poll-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_poll_{turn_no}", poll_t, {"job": "build-17"})],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-poll-5", model, content="CI build-17 transitioned from pending to passing.", usage=default_usage)

        # 17. WD progress mixed-batch (WD-07)
        if first_line.startswith("WD progress mixed-batch"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no in (1, 2, 3, 6, 7):
                return _json_reply(
                    f"chatcmpl-mix-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_mix_err_{turn_no}", read_t, {"repo": "demo/shop", "path": "src/x.py"})],
                    usage=default_usage,
                )
            if turn_no == 4:
                return _json_reply(
                    "chatcmpl-mix-4",
                    model,
                    tool_calls=[
                        _tc("call_mix_dup", read_t, {"repo": "demo/shop", "path": "src/x.py"}),
                        _tc(
                            "call_mix_new",
                            read_t,
                            {"repo": "demo/shop", "path": "src/new_page.py", "page": 2, "summary": "new page"},
                        ),
                        _tc("call_mix_wf", "write_file", {"file_path": "/notes/draft.md", "content": "Draft v1\n"}),
                    ],
                    usage=default_usage,
                )
            if turn_no == 5:
                return _json_reply(
                    "chatcmpl-mix-5",
                    model,
                    tool_calls=[
                        _tc(
                            "call_mix_ed",
                            "edit_file",
                            {"file_path": "/notes/draft.md", "old_string": "Draft v1", "new_string": "Draft v2"},
                        ),
                        _tc(
                            "call_mix_rev",
                            read_t,
                            {"repo": "demo/shop", "path": "src/new_page.py", "revision": "rev2", "summary": "updated rev"},
                        ),
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-mix-8", model, content="Mixed-batch progress cleared streak before two trailing errors.", usage=default_usage)

        # 18. WD recover saved evidence / WD recover blocks (WD-08)
        if first_line.startswith("WD recover"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-rec-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_rec_seed",
                            read_t,
                            {"repo": "demo/shop", "path": "docs/cached.md", "summary": "seed saved result", "large": True},
                        )
                    ],
                    usage=default_usage,
                )
            if turn_no in (2, 3, 4):
                return _json_reply(
                    f"chatcmpl-rec-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_rec_fail_{turn_no}", read_t, {"repo": "demo/shop", "path": "src/blocked.py"})],
                    usage=default_usage,
                )
            if turn_no == 5:
                saved_handle = _extract_saved_handle(messages)
                return _json_reply(
                    "chatcmpl-rec-5",
                    model,
                    tool_calls=[_tc("call_rec_read_saved", "read_file", {"file_path": saved_handle, "limit": 15})],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-rec-6", model, content="Recovered using saved virtual evidence after Watchdog hint.", usage=default_usage)

        # 19. WD partial review (WD-08 with /verify)
        if first_line.startswith("WD partial review"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            tail_txt = self._extract_tail_text(messages[-1].get("content")) if messages else ""
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-part-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_part_ok",
                            read_t,
                            {"repo": "demo/shop", "path": "src/verified.py", "summary": "gather verified file"},
                        )
                    ],
                    usage=default_usage,
                )
            if "[Watchdog wrap-up" not in tail_txt and turn_no <= 6:
                return _json_reply(
                    f"chatcmpl-part-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_part_blk_{turn_no}", read_t, {"repo": "demo/shop", "path": "src/unverified_appendix.py"})],
                    usage=default_usage,
                )
            return _json_reply(
                "chatcmpl-part-final",
                model,
                content="Verified src/verified.py. Limitation: src/unverified_appendix.py remained unverified due to missing summary argument.",
                usage=default_usage,
            )

        # 20. WD pause preserve-file / WD pause gated / WD channel pending (WD-09, WD-10)
        if first_line.startswith(("WD pause preserve-file", "WD pause gated", "WD channel pending")):
            if first_line.startswith("WD pause gated") and turn_no == 1 and len(user_msgs) == 1:
                self.gate.clear()
                self.gate_entered.set()
                while not self.gate.is_set() and not self.stopping.is_set():
                    await asyncio.sleep(0.05)
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            resumed = len(user_msgs) > 1
            if not resumed:
                if turn_no == 1:
                    return _json_reply(
                        "chatcmpl-pause-1",
                        model,
                        tool_calls=[
                            _tc(
                                "call_pause_seed",
                                read_t,
                                {"repo": "demo/shop", "path": "docs/summary.txt", "summary": "read immutable summary"},
                            )
                        ],
                        usage=default_usage,
                    )
                return _json_reply(
                    f"chatcmpl-pause-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_pause_err_{turn_no}", read_t, {"repo": "demo/shop", "path": "docs/appendix.txt"})],
                    usage=default_usage,
                )
            # Resumed Run 2: reuse VALUE-42 without re-reading docs/summary.txt!
            joined_users = "\n".join(user_msgs)
            units_note = " in English units" if "English units" in joined_users else ""
            return _json_reply(
                f"chatcmpl-pause-resumed-{turn_no}",
                model,
                content=f"Delivered summary from saved evidence VALUE-42{units_note} (appendix skipped per instruction: {latest_user}).",
                usage={"prompt_tokens": 540, "completion_tokens": 24, "total_tokens": 564},
            )

        # 21. WD ordinary city (WD-10)
        if first_line.startswith("WD ordinary city"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if len(user_msgs) == 1 and turn_no == 1:
                return _json_reply(
                    "chatcmpl-city-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_ask_city",
                            "ask_user",
                            {"text": "Which city should we check?", "options": ["Shanghai", "Singapore"]},
                        )
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-city-2", model, content=f"Confirmed city: {latest_user}.", usage=default_usage)

        # 22. WD two questions (WD-10: two concurrent subagents each ask a question)
        if first_line.startswith("WD two questions"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            has_task_results = any(m.get("role") == "tool" for m in messages)
            if not has_task_results:
                return _json_reply(
                    "chatcmpl-twoq-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_twoq_a",
                            "task",
                            {"subagent_type": "general-purpose", "description": "SUB_TASK: ask_departure"},
                        ),
                        _tc(
                            "call_twoq_b",
                            "task",
                            {"subagent_type": "general-purpose", "description": "SUB_TASK: ask_arrival"},
                        ),
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-twoq-2", model, content="Both subagent city questions resolved: Shanghai and Singapore.", usage=default_usage)

        # 23. WD plain question (WD-10: text ending with ? creates no wait)
        if first_line.startswith("WD plain question"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            return _json_reply(
                "chatcmpl-plain-q",
                model,
                content="All checks passed cleanly. Would you like another report later?",
                usage=default_usage,
            )

        # 24. WD consent sibling (WD-10: one child completes read_repo_file, sibling pauses on personal OAuth)
        if first_line.startswith("WD consent sibling"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            has_task_results = any(m.get("role") == "tool" for m in messages)
            if not has_task_results:
                return _json_reply(
                    "chatcmpl-consent-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_cons_fast",
                            "task",
                            {"subagent_type": "general-purpose", "description": "SUB_TASK: fast_read_once"},
                        ),
                        _tc(
                            "call_cons_oauth",
                            "task",
                            {"subagent_type": "qa-oauth-sibling", "description": "SUB_TASK: oauth_protected_read"},
                        ),
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-consent-2", model, content="Completed fast sibling and authorized OAuth sibling.", usage=default_usage)

        # 25. WD wrapup http-503 (WD-11)
        if first_line.startswith("WD wrapup http-503"):
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no == 6 and first_user not in self._wrapup_503_failed:
                self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=None)
                if slot == "fallback":
                    self._wrapup_503_failed.add(first_user)
                return JSONResponse(
                    {"error": {"message": "wrapup_dispatch_unavailable", "type": "server_error"}},
                    status_code=503,
                    headers={"Retry-After": "35"},
                )
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if turn_no <= 5:
                return _json_reply(
                    f"chatcmpl-w503-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_w503_{turn_no}", read_t, {"repo": "demo/shop", "path": "src/app.py"})],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-w503-done", model, content="Completed wrap-up turn cleanly after checkpoint rerun.", usage=default_usage)

        # 26. WD malformed multi-tool (WD-11)
        if first_line.startswith("WD malformed multi-tool"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-malf-1",
                    model,
                    tool_calls=[
                        _tc("call_malf_ok", read_t, {"repo": "demo/shop", "path": "src/a.py", "summary": "ok"}),
                        _tc("call_malf_bad", read_t, '{"repo": "demo/shop", "broken_json": '),
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-malf-2", model, content="Recovered after malformed tool arguments notice.", usage=default_usage)

        # 27. WD deadline reasoning (WD-11)
        if first_line.startswith("WD deadline reasoning"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=None)
            chunks = [f"deadline chunk {i} " for i in range(10)]
            return await self._stream_sse(
                cmpl_id="chatcmpl-deadline",
                model=model,
                reasoning_chunks=chunks,
                chunk_interval_s=0.45,
                content="Should be preempted by run_deadline.",
                usage=default_usage,
            )

        # 28. WD input exhausted (WD-11)
        if first_line.startswith("WD input exhausted"):
            u_big = {"prompt_tokens": 1650, "completion_tokens": 20, "total_tokens": 1670}
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=u_big)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            return _json_reply(
                f"chatcmpl-inp-{turn_no}",
                model,
                tool_calls=[_tc(f"call_inp_{turn_no}", read_t, {"repo": "demo/shop", "path": "src/a.py", "summary": "ok"})],
                usage=u_big,
            )

        # 29. WD write unknown (WD-11)
        if first_line.startswith("WD write unknown"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            write_t = _pick_tool(tools_spec, "local_write")
            if turn_no in (1, 2):
                return _json_reply(
                    f"chatcmpl-wunk-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_wunk_r{turn_no}", read_t, {"repo": "demo/shop", "path": "src/a.py"})],
                    usage=default_usage,
                )
            return _json_reply(
                "chatcmpl-wunk-3",
                model,
                tool_calls=[
                    _tc("call_wunk_r3", read_t, {"repo": "demo/shop", "path": "src/a.py"}),
                    _tc("call_wunk_w", write_t, {"key": "release-flag", "value": "on", "drop_after_effect": True}),
                ],
                usage=default_usage,
            )

        # 30. WD write ambiguous (WD-11)
        if first_line.startswith("WD write ambiguous"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            write_t = _pick_tool(tools_spec, "local_write")
            return _json_reply(
                "chatcmpl-wamb-1",
                model,
                tool_calls=[_tc("call_wamb_1", write_t, {"key": "ambiguous-key", "value": "v1"})],
                usage=default_usage,
            )

        # 31. WD parallel specialist (WD-12)
        if first_line.startswith("WD parallel specialist"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-parspec-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_ps_blocked",
                            "task",
                            {"subagent_type": "qa-specialist", "description": "SUB_TASK: loop_blocked_7"},
                        ),
                        _tc(
                            "call_ps_healthy",
                            "task",
                            {"subagent_type": "qa-specialist", "description": "SUB_TASK: healthy_three_pages"},
                        ),
                    ],
                    usage=default_usage,
                )
            return _json_reply(
                "chatcmpl-parspec-2",
                model,
                content="Synthesized healthy specialist pages B1-B3 and noted blocked target A limitation.",
                usage=default_usage,
            )

        # 32. WD delegate A A A B (WD-12)
        if first_line.startswith("WD delegate A A A B"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if turn_no <= 3:
                return _json_reply(
                    f"chatcmpl-del-{turn_no}",
                    model,
                    tool_calls=[
                        _tc(
                            f"call_del_a_{turn_no}",
                            "task",
                            {"subagent_type": "qa-specialist", "description": "SUB_TASK: static_target_A"},
                        )
                    ],
                    usage=default_usage,
                )
            if turn_no == 4:
                return _json_reply(
                    "chatcmpl-del-4",
                    model,
                    tool_calls=[
                        _tc(
                            "call_del_b",
                            "task",
                            {"subagent_type": "qa-specialist", "description": "SUB_TASK: dynamic_target_B"},
                        )
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-del-5", model, content="Delegation switched from repeated target A to fresh target B.", usage=default_usage)

        # 33. WD mixed child-modes (WD-12)
        if first_line.startswith("WD mixed child-modes"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-mixchild-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_mc_gp",
                            "task",
                            {"subagent_type": "general-purpose", "description": "SUB_TASK: loop_blocked_7"},
                        ),
                        _tc(
                            "call_mc_spec",
                            "task",
                            {"subagent_type": "qa-specialist", "description": "SUB_TASK: loop_blocked_7"},
                        ),
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-mixchild-2", model, content="Compared general-purpose (inherited observe) with specialist (enforce).", usage=default_usage)

        # 34. WD polling specialist (WD-12)
        if first_line.startswith("WD polling specialist"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-pollspec-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_pollspec_1",
                            "task",
                            {"subagent_type": "qa-polling-specialist", "description": "SUB_TASK: loop_blocked_7"},
                        )
                    ],
                    usage=default_usage,
                )
            return _json_reply("chatcmpl-pollspec-2", model, content="Polling specialist completed in observe mode without early return.", usage=default_usage)

        # 35. WD redaction split (WD-14)
        if first_line.startswith("WD redaction split"):
            self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line, usage=default_usage)
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if turn_no <= 3:
                chunks = [
                    "Inspecting token ",
                    CANARY_OPENAI_KEY[:14],
                    CANARY_OPENAI_KEY[14:],
                    f" with {PRIVATE_MARKER}",
                ]
                t_calls = [
                    _tc(
                        f"call_red_{turn_no}",
                        read_t,
                        {"repo": "demo/shop", "path": f"secrets/{CANARY_GH_PAT}/canary.txt"},
                    )
                ]
                if want_stream:
                    return await self._stream_sse(
                        cmpl_id=f"chatcmpl-red-{turn_no}",
                        model=model,
                        reasoning_chunks=chunks,
                        chunk_interval_s=0.01,
                        tool_calls=t_calls,
                        usage=default_usage,
                    )
                return _json_reply(f"chatcmpl-red-{turn_no}", model, tool_calls=t_calls, usage=default_usage)
            return _json_reply("chatcmpl-red-4", model, content="Completed redaction verification safely.", usage=default_usage)

        # 36. WD takeover pause (WD-16: Worker A records 1000/100 across 6 turns, holds before pause; Worker B records 600/60 across 4 turns with 1 nudge)
        if first_line.startswith("WD takeover pause"):
            is_worker_b = request.headers.get("x-wd-worker-slot") == "worker-b"
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if not is_worker_b:
                u_a = (
                    {"prompt_tokens": 160, "completion_tokens": 16, "total_tokens": 176}
                    if turn_no <= 5
                    else {"prompt_tokens": 200, "completion_tokens": 20, "total_tokens": 220}
                )
                self._record_dispatch(slot=slot, model=model, messages=messages, script="WD takeover pause (A)", usage=u_a)
                return _json_reply(
                    f"chatcmpl-tka-{turn_no}",
                    model,
                    tool_calls=[_tc(f"call_tka_{turn_no}", read_t, {"repo": "demo/shop", "path": "src/a.py"})],
                    usage=u_a,
                )
            u_b = {"prompt_tokens": 150, "completion_tokens": 15, "total_tokens": 165}
            self._record_dispatch(slot=slot, model=model, messages=messages, script="WD takeover pause (B)", usage=u_b)
            b_turn = (
                sum(
                    1
                    for m in messages
                    if m.get("role") == "assistant"
                    and any(str(tc.get("id") or "").startswith("call_tkb_") for tc in (m.get("tool_calls") or []))
                )
                + 1
            )
            if b_turn <= 3:
                return _json_reply(
                    f"chatcmpl-tkb-{b_turn}",
                    model,
                    tool_calls=[_tc(f"call_tkb_{b_turn}", read_t, {"repo": "demo/shop", "path": "src/b.py"})],
                    usage=u_b,
                )
            return _json_reply("chatcmpl-tkb-4", model, content="Worker B completed Attempt 2 after one nudge.", usage=u_b)

        # 37. WD takeover read (WD-16: Worker A delays read-only tool across takeover; Worker B completes cleanly)
        if first_line.startswith("WD takeover read"):
            is_worker_b = request.headers.get("x-wd-worker-slot") == "worker-b"
            slow_t = _pick_tool(tools_spec, "slow_local_read")
            read_t = _pick_tool(tools_spec, "read_repo_file")
            if not is_worker_b:
                u_ra = {"prompt_tokens": 400, "completion_tokens": 40, "total_tokens": 440}
                self._record_dispatch(slot=slot, model=model, messages=messages, script="WD takeover read (A)", usage=u_ra)
                if turn_no == 1:
                    return _json_reply(
                        "chatcmpl-tkra-1",
                        model,
                        tool_calls=[_tc("call_tkra_hold", slow_t, {"target": "takeover-hold"})],
                        usage=u_ra,
                    )
                return _json_reply("chatcmpl-tkra-2", model, content="Stale Worker A completion.", usage=u_ra)
            u_rb = {"prompt_tokens": 300, "completion_tokens": 30, "total_tokens": 330}
            self._record_dispatch(slot=slot, model=model, messages=messages, script="WD takeover read (B)", usage=u_rb)
            b_rturn = (
                sum(
                    1
                    for m in messages
                    if m.get("role") == "assistant"
                    and any(str(tc.get("id") or "").startswith("call_tkrb_") for tc in (m.get("tool_calls") or []))
                )
                + 1
            )
            if b_rturn == 1:
                return _json_reply(
                    "chatcmpl-tkrb-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_tkrb_ok",
                            read_t,
                            {"repo": "demo/shop", "path": "src/clean.py", "summary": "attempt 2 clean read"},
                        )
                    ],
                    usage=u_rb,
                )
            return _json_reply("chatcmpl-tkrb-2", model, content="Worker B completed Attempt 2 after clean read.", usage=u_rb)

        u_norm = {"prompt_tokens": 120, "completion_tokens": 16, "total_tokens": 136}
        self._record_dispatch(slot=slot, model=model, messages=messages, script=first_line or "normal", usage=u_norm)
        return _json_reply(
            f"chatcmpl-normal-{turn_no}",
            model,
            content=f"Fixture normal reply for: {redact_text(first_line)[:80]}",
            usage=u_norm,
        )

    async def _handle_subagent_turn(
        self,
        *,
        slot: str,
        model: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        assignment: str,
        latest_user: str,
        turn_no: int,
    ) -> Response:
        u_sub = {"prompt_tokens": 320, "completion_tokens": 18, "total_tokens": 338}
        self._record_dispatch(slot=slot, model=model, messages=messages, script=f"sub:{assignment}", usage=u_sub)
        read_t = _pick_tool(tools_spec, "read_repo_file")

        if assignment == "loop_blocked_7":
            if turn_no <= 6:
                return _json_reply(
                    f"chatcmpl-subloop-{turn_no}",
                    model,
                    tool_calls=[
                        _tc(
                            f"call_subloop_{turn_no}",
                            read_t,
                            {"repo": "demo/shop", "path": "src/target_a_blocked.py"},
                        )
                    ],
                    usage=u_sub,
                )
            return _json_reply(
                "chatcmpl-subloop-7",
                model,
                content="Reached T7 without Watchdog containment (observe mode).",
                usage=u_sub,
            )

        if assignment == "healthy_three_pages":
            if turn_no <= 3:
                return _json_reply(
                    f"chatcmpl-subok-{turn_no}",
                    model,
                    tool_calls=[
                        _tc(
                            f"call_subok_{turn_no}",
                            read_t,
                            {
                                "repo": "demo/shop",
                                "path": "docs/target_b.md",
                                "page": turn_no,
                                "summary": f"read page {turn_no}",
                            },
                        )
                    ],
                    usage=u_sub,
                )
            return _json_reply("chatcmpl-subok-4", model, content="Healthy specialist verified pages 1, 2, and 3 of target B.", usage=u_sub)

        if assignment == "static_target_A":
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-substa-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_substa_1",
                            read_t,
                            {"repo": "demo/shop", "path": "src/static_a.py", "revision": "rev1", "summary": "inspect A"},
                        )
                    ],
                    usage=u_sub,
                )
            return _json_reply("chatcmpl-substa-2", model, content="Module A unchanged (rev1).", usage=u_sub)

        if assignment == "dynamic_target_B":
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-subdyn-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_subdyn_1",
                            read_t,
                            {"repo": "demo/shop", "path": "src/dynamic_b.py", "revision": "rev2", "summary": "inspect B"},
                        )
                    ],
                    usage=u_sub,
                )
            return _json_reply("chatcmpl-subdyn-2", model, content="Module B updated with new handler (rev2).", usage=u_sub)

        if assignment in ("ask_departure", "ask_arrival"):
            has_tool = any(m.get("role") == "tool" for m in messages)
            if not has_tool and turn_no == 1:
                label = "Select departure city" if assignment == "ask_departure" else "Select arrival city"
                return _json_reply(
                    f"chatcmpl-{assignment}-1",
                    model,
                    tool_calls=[
                        _tc(f"call_{assignment}", "ask_user", {"text": label, "options": ["Shanghai", "Singapore"]})
                    ],
                    usage=u_sub,
                )
            return _json_reply(f"chatcmpl-{assignment}-2", model, content=f"{assignment} resolved: {latest_user}", usage=u_sub)

        if assignment == "fast_read_once":
            if turn_no == 1:
                return _json_reply(
                    "chatcmpl-fastsib-1",
                    model,
                    tool_calls=[
                        _tc(
                            "call_fastsib_1",
                            read_t,
                            {"repo": "demo/shop", "path": "src/sibling_fast.py", "summary": "fast sibling read"},
                        )
                    ],
                    usage=u_sub,
                )
            return _json_reply("chatcmpl-fastsib-2", model, content="Fast sibling read completed once.", usage=u_sub)

        if assignment == "oauth_protected_read":
            has_tool = any(m.get("role") == "tool" for m in messages)
            oauth_t = _pick_tool(tools_spec, "oauth_read")
            if not has_tool:
                return _json_reply(
                    "chatcmpl-oauthsib-1",
                    model,
                    tool_calls=[_tc("call_oauthsib_1", oauth_t, {"topic": "release-checklist"})],
                    usage=u_sub,
                )
            return _json_reply("chatcmpl-oauthsib-2", model, content="OAuth protected checklist read succeeded.", usage=u_sub)

        return _json_reply("chatcmpl-sub-generic", model, content=f"Completed assignment {assignment}.", usage=u_sub)
