"""Three-Worker multi-Agent shared thread acceptance harness strictly isolated to `agentos_test`."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from html import escape, unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet
from wsproto import ConnectionType, WSConnection
from wsproto.events import AcceptConnection, CloseConnection, Message
from wsproto.events import Request as WsRequest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from peer_scenarios import PeerScenarios
from pg_harness import temporary_test_schema, test_database_url

from agentos.db import assert_test_database_dsn
from agentos.store import Settings, Store, salted_password


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class ControlPanelState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.scenarios = None
        self.state: dict[str, Any] = {
            "stage_plan_mode": "parallel",  # "parallel" | "sequential" | "malformed" | "custom"
            "custom_stages": None,
            "fail_next_router": False,
            "route_target_agent_id": None,
            "delay_seconds": 0.0,
            "agent_delays": {},
            "agent_scripts": {},
            "fail_agents": {},
            "calls": [],
        }

    def get(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self.state))

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if patch.get("reset_calls"):
                self.state["calls"] = []
                patch = {k: v for k, v in patch.items() if k != "reset_calls"}
            self.state.update(patch)
            return json.loads(json.dumps(self.state))

    def pop_agent_step(self, agent_key: str) -> dict[str, Any] | None:
        with self._lock:
            scripts = self.state.get("agent_scripts")
            if isinstance(scripts, dict):
                queue = scripts.get(agent_key)
                if isinstance(queue, list) and queue:
                    return dict(queue.pop(0))
            return None

    def consume_agent_failure(self, agent_key: str) -> int | None:
        with self._lock:
            fails = self.state.get("fail_agents")
            if isinstance(fails, dict) and agent_key in fails:
                spec = fails[agent_key]
                if isinstance(spec, dict):
                    rem = int(spec.get("remaining", 0))
                    if rem > 0:
                        spec["remaining"] = rem - 1
                        return int(spec.get("status", 503))
            return None

    def record_call(self, info: dict[str, Any]) -> None:
        with self._lock:
            self.state["calls"].append(info)


def _detect_agent_key(sys_text: str) -> str:
    low = sys_text.lower()
    if "audit authentication, permissions, and secrets" in low:
        return "security"
    if "audit latency, query indexes, and lock contention" in low:
        return "perf"
    if "provide plain-text critique only" in low:
        return "critic"
    if "design api contracts, write shared specifications" in low:
        return "architect"
    return "agent"


def _format_tool_calls(raw_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_calls):
        cid = str(tc.get("id") or f"call-{int(time.time() * 1000)}-{idx}")
        name = str(tc["name"])
        args = tc.get("arguments", {})
        args_str = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
        out.append(
            {
                "id": cid,
                "type": "function",
                "function": {"name": name, "arguments": args_str},
            }
        )
    return out


def _start_mat_mcp_server(port: int) -> tuple[ThreadingHTTPServer, dict[str, Any]]:
    """Loopback MCP/OAuth provider exposing `audit_repo_policy` (personal OAuth) and
    `record_perf_marker` (non-read-only write) for MAT-07/MAT-08 and automated acceptance."""
    lock = threading.Lock()
    state: dict[str, Any] = {
        "codes": {},
        "grants": {},
        "calls": [],
    }
    base_root = f"http://127.0.0.1:{port}"

    class McpHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_json(
            self, code: int, payload: dict[str, Any], headers: dict[str, str] | None = None
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for hk, hv in (headers or {}).items():
                self.send_header(hk, hv)
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, code: int, body: str) -> None:
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            path = parsed.path
            if path == "/.well-known/oauth-protected-resource":
                self._send_json(
                    200,
                    {"resource": f"{base_root}/oauth", "authorization_servers": [base_root]},
                )
                return
            if path.startswith("/.well-known/oauth-protected-resource/"):
                suffix = path.removeprefix("/.well-known/oauth-protected-resource/")
                self._send_json(
                    200,
                    {"resource": f"{base_root}/{suffix}", "authorization_servers": [base_root]},
                )
                return
            if path == "/.well-known/oauth-authorization-server":
                self._send_json(
                    200,
                    {
                        "issuer": base_root,
                        "authorization_endpoint": f"{base_root}/authorize",
                        "token_endpoint": f"{base_root}/token",
                        "code_challenge_methods_supported": ["S256"],
                    },
                )
                return
            if path == "/authorize":
                q = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
                if q.get("client_id") != "workspace-test" or not q.get("code_challenge"):
                    self._send_html(400, "Unknown client")
                    return
                cb = urlsplit(q.get("redirect_uri", ""))
                if cb.hostname not in ("127.0.0.1", "localhost") or cb.path != "/api/mcp/callback":
                    self._send_html(400, "Invalid callback")
                    return
                links: list[str] = []
                with lock:
                    for who in ("owner", "alice", "bob"):
                        code = secrets.token_urlsafe(24)
                        state["codes"][code] = dict(q) | {"who": who}
                        target = (
                            q["redirect_uri"]
                            + "?"
                            + urlencode({"code": code, "state": q["state"]})
                        )
                        links.append(f'<p><a href="{escape(target)}">Authorize {who}</a></p>')
                self._send_html(200, "".join(links))
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            parsed = urlsplit(self.path)
            path = parsed.path
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b""
            if path == "/token":
                form = {
                    k: v[0]
                    for k, v in parse_qs(raw_body.decode("utf-8", errors="replace")).items()
                    if v
                }
                with lock:
                    if form.get("grant_type") == "authorization_code":
                        attempt = state["codes"].pop(form.get("code", ""), {})
                        verifier = str(form.get("code_verifier") or "")
                        digest = (
                            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                            .rstrip(b"=")
                            .decode()
                        )
                        if not attempt or attempt.get("code_challenge") != digest:
                            self._send_json(400, {"error": "invalid_grant"})
                            return
                        who = str(attempt["who"])
                    else:
                        refresh = form.get("refresh_token", "")
                        if refresh not in state["grants"]:
                            self._send_json(400, {"error": "invalid_grant"})
                            return
                        who = str(state["grants"][refresh])
                    access = secrets.token_urlsafe(24)
                    refresh_new = secrets.token_urlsafe(24)
                    state["grants"][access] = who
                    state["grants"][refresh_new] = who
                self._send_json(
                    200,
                    {
                        "login": who,
                        "access_token": access,
                        "token_type": "Bearer",
                        "expires_in": 300,
                        "refresh_token": refresh_new,
                    },
                )
                return

            if path not in ("/oauth", "/perf"):
                self._send_json(404, {"error": "not_found"})
                return

            who = "anonymous"
            if path == "/oauth":
                auth_hdr = self.headers.get("Authorization", "")
                tok = auth_hdr.removeprefix("Bearer ").strip()
                with lock:
                    who = str(state["grants"].get(tok) or "")
                if not who:
                    self.send_response(401)
                    self.send_header(
                        "WWW-Authenticate",
                        f'Bearer resource_metadata="{base_root}/.well-known/oauth-protected-resource/oauth"',
                    )
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

            msg = json.loads(raw_body or b"{}")
            if "id" not in msg:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            method = str(msg.get("method") or "")
            params = msg.get("params") or {}
            if method == "initialize":
                result: dict[str, Any] = {
                    "protocolVersion": params.get("protocolVersion", "2025-03-26"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": f"mat-{path.lstrip('/')}", "version": "1.0"},
                }
            elif method == "tools/list":
                if path == "/oauth":
                    result = {
                        "tools": [
                            {
                                "name": "audit_repo_policy",
                                "description": "Audit repository authentication and policy rules (read-only personal OAuth).",
                                "annotations": {"readOnlyHint": True},
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"repo": {"type": "string"}},
                                    "required": ["repo"],
                                },
                            }
                        ]
                    }
                else:
                    result = {
                        "tools": [
                            {
                                "name": "record_perf_marker",
                                "description": "Record a performance benchmark marker (non-read-only write).",
                                "annotations": {"readOnlyHint": False},
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"label": {"type": "string"}},
                                    "required": ["label"],
                                },
                            }
                        ]
                    }
            elif method == "tools/call":
                t_name = str(params.get("name") or "")
                t_args = params.get("arguments") or {}
                with lock:
                    state["calls"].append(
                        {"endpoint": path, "who": who, "tool": t_name, "arguments": t_args}
                    )
                if path == "/oauth" and t_name == "audit_repo_policy":
                    repo = str(t_args.get("repo") or "unknown")
                    result = {
                        "isError": False,
                        "content": [{"type": "text", "text": f"policy-ok:{repo}:by={who}"}],
                    }
                elif path == "/perf" and t_name == "record_perf_marker":
                    label = str(t_args.get("label") or "default")
                    result = {
                        "isError": False,
                        "content": [{"type": "text", "text": f"marker-recorded:{label}"}],
                    }
                else:
                    self._send_json(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32602, "message": f"Unknown tool: {t_name}"},
                        },
                    )
                    return
            else:
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "error": {"code": -32601, "message": f"Unsupported method: {method}"},
                    },
                )
                return

            self._send_json(200, {"jsonrpc": "2.0", "id": msg["id"], "result": result})

    srv = ThreadingHTTPServer(("127.0.0.1", port), McpHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


class LiveTraceWsCollector:
    """Minimal wsproto WebSocket subscriber to `/api/events?live_trace=1`."""

    def __init__(self, host: str, port: int, cookie_header: str) -> None:
        self._host = host
        self._port = port
        self._cookie_header = cookie_header
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self.frames: list[dict[str, Any]] = []
        self.error: Exception | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self, timeout: float = 5.0) -> None:
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError(f"LiveTraceWsCollector failed to connect: {self.error}")
        if self.error is not None:
            raise self.error

    def stop(self) -> list[dict[str, Any]]:
        self._stop.set()
        self._thread.join(timeout=3.0)
        with self._lock:
            return list(self.frames)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.frames)

    def _run(self) -> None:
        sock = socket.create_connection((self._host, self._port), timeout=5.0)
        sock.settimeout(0.2)
        ws = WSConnection(ConnectionType.CLIENT)
        try:
            extra_headers: list[tuple[bytes, bytes]] = [
                (b"Origin", f"http://{self._host}:{self._port}".encode("ascii")),
            ]
            if self._cookie_header:
                extra_headers.append((b"Cookie", self._cookie_header.encode("utf-8")))
            req = ws.send(
                WsRequest(
                    host=f"{self._host}:{self._port}",
                    target="/api/events?live_trace=1",
                    extra_headers=extra_headers,
                )
            )
            sock.sendall(req)
            buf = ""
            accepted = False
            while not self._stop.is_set():
                try:
                    data = sock.recv(65536)
                except TimeoutError:
                    continue
                if not data:
                    break
                ws.receive_data(data)
                for ev in ws.events():
                    if isinstance(ev, AcceptConnection):
                        accepted = True
                        self._ready.set()
                    elif isinstance(ev, Message):
                        buf += ev.data if isinstance(ev.data, str) else ev.data.decode("utf-8")
                        if ev.message_finished:
                            try:
                                parsed = json.loads(buf)
                            except json.JSONDecodeError:
                                parsed = None
                            buf = ""
                            if isinstance(parsed, dict) and isinstance(
                                parsed.get("live_trace"), dict
                            ):
                                with self._lock:
                                    self.frames.append(parsed["live_trace"])
                    elif isinstance(ev, CloseConnection):
                        return
            if not accepted:
                self.error = RuntimeError("WebSocket closed before AcceptConnection")
                self._ready.set()
        except (OSError, RuntimeError, ValueError) as exc:  # pragma: no cover - defensive cleanup
            self.error = exc
            self._ready.set()
        finally:
            try:
                sock.close()
            except OSError:
                pass


def _fixture_callback(auth_url: str, who: str) -> dict[str, str]:
    """Prepare a loopback response so a test can defer delivery until after removal."""
    assert urlsplit(auth_url).hostname == "127.0.0.1"
    page = httpx.get(auth_url, timeout=10.0)
    assert page.status_code == 200, page.text
    match = re.search(rf'href="([^"]+)">Authorize {re.escape(who)}<', page.text)
    assert match is not None, f"Authorize link for {who} not found in: {page.text}"
    callback_url = unescape(match.group(1))
    qs = parse_qs(urlsplit(callback_url).query)
    return {"state": qs["state"][0], "code": qs["code"][0]}


def _complete_oauth_consent(client: httpx.Client, auth_url: str, who: str) -> None:
    cb_resp = client.post("/api/mcp/callback", json=_fixture_callback(auth_url, who))
    assert cb_resp.status_code == 200, cb_resp.text


def _start_fixture_model_server(panel: ControlPanelState, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_sse(
            self,
            *,
            cid: str,
            model_name: str,
            content_chunks: list[str] | None = None,
            tool_calls: list[dict[str, Any]] | None = None,
            chunk_delay: float = 0.0,
        ) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            def _emit(obj: dict[str, Any]) -> None:
                self.wfile.write(
                    ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")
                )
                self.wfile.flush()

            if tool_calls:
                delta_tcs = [
                    {
                        "index": idx,
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["function"]["name"],
                            "arguments": tc["function"]["arguments"],
                        },
                    }
                    for idx, tc in enumerate(tool_calls)
                ]
                _emit(
                    {
                        "id": cid,
                        "object": "chat.completion.chunk",
                        "model": model_name,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"role": "assistant", "tool_calls": delta_tcs},
                                "finish_reason": None,
                            }
                        ],
                    }
                )
                _emit(
                    {
                        "id": cid,
                        "object": "chat.completion.chunk",
                        "model": model_name,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                        "usage": {
                            "prompt_tokens": 25,
                            "completion_tokens": 12,
                            "total_tokens": 37,
                        },
                    }
                )
            else:
                chunks = content_chunks or ["Ack."]
                for idx, chunk in enumerate(chunks):
                    if chunk_delay > 0 and idx > 0:
                        time.sleep(chunk_delay)
                    delta: dict[str, Any] = {"content": chunk}
                    if idx == 0:
                        delta["role"] = "assistant"
                    _emit(
                        {
                            "id": cid,
                            "object": "chat.completion.chunk",
                            "model": model_name,
                            "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                        }
                    )
                _emit(
                    {
                        "id": cid,
                        "object": "chat.completion.chunk",
                        "model": model_name,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        "usage": {
                            "prompt_tokens": 25,
                            "completion_tokens": 15,
                            "total_tokens": 40,
                        },
                    }
                )
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def do_GET(self) -> None:
            if self.path == "/panel/state":
                self._send_json(
                    200, panel.get() | (panel.scenarios.live() if panel.scenarios else {})
                )
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/panel/state":
                if panel.scenarios and ("peer_case" in body or "peer_action" in body):
                    outcome = panel.scenarios.control(body)
                    self._send_json(422 if "error" in outcome else 200, outcome)
                else:
                    self._send_json(200, panel.update(body))
                return
            if self.path.endswith("/chat/completions"):
                started_at = time.time()
                cfg = panel.get()
                msgs = body.get("messages") or []
                first_sys = str(msgs[0].get("content", "")) if msgs else ""
                full_text = json.dumps(msgs, ensure_ascii=False)
                is_stream = bool(body.get("stream"))
                model_name = str(body.get("model") or "fixture-model")
                tool_results = [
                    str(m.get("content") or "")
                    for m in msgs
                    if isinstance(m, dict) and m.get("role") == "tool"
                ]

                if "Choose the best available agent" in full_text:
                    if cfg.get("fail_next_router"):
                        panel.update({"fail_next_router": False})
                        panel.record_call(
                            {
                                "kind": "router",
                                "started_at": started_at,
                                "ended_at": time.time(),
                                "status": 503,
                            }
                        )
                        self._send_json(503, {"error": "simulated_router_503"})
                        return
                    chosen = cfg.get("route_target_agent_id")
                    if not chosen:
                        user_payload = json.loads(msgs[-1]["content"])
                        chosen = user_payload["agents"][0]["id"]
                    panel.record_call(
                        {
                            "kind": "router",
                            "chosen": str(chosen),
                            "started_at": started_at,
                            "ended_at": time.time(),
                            "status": 200,
                        }
                    )
                    self._send_json(
                        200,
                        {
                            "id": f"cmpl-route-{int(time.time() * 1000)}",
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", "content": str(chosen)},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {
                                "prompt_tokens": 20,
                                "completion_tokens": 5,
                                "total_tokens": 25,
                            },
                        },
                    )
                    return

                if "stage_plan" in full_text or "execution stages" in full_text.lower():
                    mode = cfg.get("stage_plan_mode", "parallel")
                    if mode == "malformed":
                        content = "not-json{{"
                    elif mode == "custom" and isinstance(cfg.get("custom_stages"), list):
                        content = json.dumps({"stages": cfg["custom_stages"]})
                    else:
                        user_payload = json.loads(msgs[-1]["content"])
                        ids = [t["id"] for t in user_payload.get("targets", [])]
                        stages = [ids] if mode == "parallel" else [[i] for i in ids]
                        content = json.dumps({"stages": stages})
                    panel.record_call(
                        {
                            "kind": "stage_plan",
                            "mode": mode,
                            "started_at": started_at,
                            "ended_at": time.time(),
                            "status": 200,
                        }
                    )
                    self._send_json(
                        200,
                        {
                            "id": f"cmpl-plan-{int(time.time() * 1000)}",
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", "content": content},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {
                                "prompt_tokens": 30,
                                "completion_tokens": 12,
                                "total_tokens": 42,
                            },
                        },
                    )
                    return

                agent_key = _detect_agent_key(first_sys)
                step = panel.pop_agent_step(agent_key)
                if (
                    step
                    and step.get("hold")
                    and panel.scenarios
                    and not panel.scenarios.gate.wait(180)
                ):
                    self._send_json(503, {"error": "fixture_gate_timeout"})
                    return
                delay = float(
                    (step or {}).get("delay_seconds")
                    or (cfg.get("agent_delays") or {}).get(agent_key)
                    or cfg.get("delay_seconds")
                    or 0.0
                )
                if delay > 0:
                    time.sleep(delay)

                fail_code = (
                    int(step["status"])
                    if step and int(step.get("status", 200)) >= 400
                    else panel.consume_agent_failure(agent_key)
                )
                if fail_code is not None:
                    panel.record_call(
                        {
                            "kind": "agent",
                            "agent_key": agent_key,
                            "model": model_name,
                            "msg_count": len(msgs),
                            "tool_results": tool_results,
                            "started_at": started_at,
                            "ended_at": time.time(),
                            "status": fail_code,
                        }
                    )
                    self._send_json(fail_code, {"error": f"simulated_http_{fail_code}"})
                    return

                cid = f"cmpl-{agent_key}-{int(time.time() * 1000)}"
                tool_calls = (
                    _format_tool_calls(step["tool_calls"])
                    if (step and step.get("tool_calls"))
                    else None
                )
                reply_text = str(
                    (step or {}).get("content")
                    or f"Ack from {agent_key} fixture model ({model_name})."
                )
                if step and step.get("echo_last_tool_result") and tool_results:
                    reply_text = f"{reply_text} [{tool_results[-1]}]"
                chunks = (
                    [str(c) for c in step["stream_chunks"]]
                    if step and isinstance(step.get("stream_chunks"), list)
                    else [reply_text]
                )
                chunk_delay = float((step or {}).get("chunk_delay_seconds") or 0.0)
                if is_stream:
                    self._send_sse(
                        cid=cid,
                        model_name=model_name,
                        content_chunks=chunks,
                        tool_calls=tool_calls,
                        chunk_delay=chunk_delay,
                    )
                else:
                    msg_obj: dict[str, Any] = {
                        "role": "assistant",
                        "content": "" if tool_calls else reply_text,
                    }
                    if tool_calls:
                        msg_obj["tool_calls"] = tool_calls
                    self._send_json(
                        200,
                        {
                            "id": cid,
                            "choices": [
                                {
                                    "index": 0,
                                    "message": msg_obj,
                                    "finish_reason": "tool_calls" if tool_calls else "stop",
                                }
                            ],
                            "usage": {
                                "prompt_tokens": 25,
                                "completion_tokens": 15,
                                "total_tokens": 40,
                            },
                        },
                    )
                panel.record_call(
                    {
                        "kind": "agent",
                        "agent_key": agent_key,
                        "model": model_name,
                        "msg_count": len(msgs),
                        "marker_counts": {
                            marker: full_text.count(marker)
                            for marker in (
                                "PUBLIC-01",
                                "SEC-41",
                                "PERF-82",
                                "BODY-01",
                                "PUBLIC-06",
                                "BODY-06",
                                "LATE-99",
                                "PROGRESS-19",
                                "PRIVATE-77", "FIRST-32", "PUBLIC-15", "BODY-15", "SKIPPED-15",
                                "LATER-64", "NEW-75", "CITY-BODY", "Shanghai",
                                "plan01.txt", "review06.txt", "origin15.txt", "skipped15.txt",
                            )
                        },
                        "offered_tools": [t["function"]["name"] for t in body.get("tools", [])],
                        "tool_call_ids": [
                            m.get("tool_call_id") for m in msgs if m.get("role") == "tool"
                        ],
                        "tool_names": [tc["function"]["name"] for tc in (tool_calls or [])],
                        "tool_results": tool_results,
                        "started_at": started_at,
                        "ended_at": time.time(),
                        "status": 200,
                    }
                )
                return
            self._send_json(404, {"error": "not_found"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _seed_users(dsn: str) -> None:
    store = Store(Settings(dsn, password="owner-password", default_model="fixture-model"))
    try:
        store.initialize()
        with store.connection(True) as db:
            for uid_val, uname, pw in (
                ("u-alice", "alice", "alice-pass"),
                ("u-bob", "bob", "bob-pass"),
                ("u-carol", "carol", "carol-pass"),
            ):
                db.execute(
                    """INSERT INTO users (id, ws, username, password, locale)
                       VALUES (%s, 'workspace', %s, %s, 'en')
                       ON CONFLICT (id) DO NOTHING""",
                    (uid_val, uname, salted_password(pw)),
                )
    finally:
        store.db.close()


def _seed_workspace_via_api(
    base_url: str, model_base_url: str, mat_mcp_base: str
) -> dict[str, Any]:
    with httpx.Client(
        base_url=base_url,
        headers={"X-Workspace-Request": "1"},
        timeout=20.0,
    ) as admin:
        lr = admin.post(
            "/api/login", json={"username": "owner", "password": "owner-password"}
        )
        assert lr.status_code == 200, lr.text

        # Register personal-OAuth Security Policy MCP (`audit_repo_policy`)
        sec_srv = admin.post(
            "/api/mcp/servers",
            json={
                "name": "Security Policy MCP",
                "url": f"{mat_mcp_base}/oauth",
                "auth": "oauth",
                "client_id": "workspace-test",
                "callback": f"{base_url}/api/mcp/callback",
            },
        )
        assert sec_srv.status_code == 200, sec_srv.text
        sec_srv_id = sec_srv.json()["id"]
        owner_auth = admin.post(
            f"/api/mcp/servers/{sec_srv_id}/authorize",
            json={"thread": ""},
        )
        assert owner_auth.status_code == 200, owner_auth.text
        _complete_oauth_consent(admin, owner_auth.json()["url"], "owner")
        sec_ref = admin.post(f"/api/mcp/servers/{sec_srv_id}/refresh")
        assert sec_ref.status_code == 200, sec_ref.text

        # Register non-read-only Perf Marker MCP (`record_perf_marker`)
        perf_srv = admin.post(
            "/api/mcp/servers",
            json={
                "name": "Perf Marker MCP",
                "url": f"{mat_mcp_base}/perf",
                "auth": "anonymous",
            },
        )
        assert perf_srv.status_code == 200, perf_srv.text
        perf_srv_id = perf_srv.json()["id"]
        perf_ref = admin.post(f"/api/mcp/servers/{perf_srv_id}/refresh")
        assert perf_ref.status_code == 200, perf_ref.text

        tool_defs = admin.get("/api/tools").json()["definitions"]
        audit_tool = next(t for t in tool_defs if t["name"] == "audit_repo_policy")
        perf_tool = next(t for t in tool_defs if t["name"] == "record_perf_marker")

        mm_conn = admin.post(
            "/api/model-connections",
            json={
                "name": "Fixture Multimodal",
                "base_url": model_base_url,
                "model": "fixture-mm",
                "input_media": ["image", "pdf_text"],
            },
        )
        assert mm_conn.status_code == 200, mm_conn.text
        mm_id = mm_conn.json()["id"]
        txt_conn = admin.post(
            "/api/model-connections",
            json={
                "name": "Fixture Text",
                "base_url": model_base_url,
                "model": "fixture-text",
                "input_media": [],
            },
        )
        assert txt_conn.status_code == 200, txt_conn.text
        txt_id = txt_conn.json()["id"]
        arch = admin.post(
            "/api/agents",
            json={
                "name": "Architect",
                "instructions": (
                    "Design API contracts, write shared specifications under /shared/, "
                    "and synthesize peer reviews."
                ),
                "model_connection": mm_id,
                "tools": [],
            },
        )
        assert arch.status_code == 200, arch.text
        sec = admin.post(
            "/api/agents",
            json={
                "name": "Security Reviewer",
                "instructions": "Audit authentication, permissions, and secrets.",
                "model_connection": txt_id,
                "visible_system_tools": [
                    "ls",
                    "read_file",
                    "glob",
                    "grep",
                    "ask_user",
                    "current_time",
                    "search_history",
                    "send_update",
                ],
                "tools": [audit_tool["id"]],
            },
        )
        assert sec.status_code == 200, sec.text
        perf = admin.post(
            "/api/agents",
            json={
                "name": "Perf Reviewer",
                "instructions": "Audit latency, query indexes, and lock contention.",
                "model_connection": txt_id,
                "visible_system_tools": [
                    "ls",
                    "read_file",
                    "write_file",
                    "edit_file",
                    "apply_patch",
                    "ask_user",
                    "search_history",
                    "send_update",
                ],
                "tools": [perf_tool["id"]],
            },
        )
        assert perf.status_code == 200, perf.text
        critic = admin.post(
            "/api/agents",
            json={
                "name": "Zero-Tool Critic",
                "instructions": "Provide plain-text critique only.",
                "model_connection": txt_id,
                "visible_system_tools": [],
                "tools": [],
            },
        )
        assert critic.status_code == 200, critic.text
        return {
            "architect": arch.json()["id"],
            "security": sec.json()["id"],
            "perf": perf.json()["id"],
            "critic": critic.json()["id"],
            "multimodal_connection": mm_id,
            "text_connection": txt_id,
            "model_base_url": model_base_url,
            "security_mcp_server": sec_srv_id,
            "perf_mcp_server": perf_srv_id,
            "audit_repo_policy_tool": audit_tool["id"],
            "audit_repo_policy_alias": audit_tool.get("alias") or audit_tool["name"],
            "record_perf_marker_tool": perf_tool["id"],
            "record_perf_marker_alias": perf_tool.get("alias") or perf_tool["name"],
        }


def _wait_ready(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.0)
            if r.status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.15)
    raise RuntimeError(f"Service did not become ready at {url}")


def _poll_thread_until(
    client: httpx.Client,
    thread_id: str,
    predicate: Any,
    *,
    timeout: float = 25.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    detail: dict[str, Any] = {}
    while time.monotonic() < deadline:
        detail = client.get(f"/api/threads/{thread_id}").json()
        if predicate(detail):
            return detail
        time.sleep(0.15)
    raise AssertionError(f"Thread {thread_id} did not satisfy predicate before timeout: {detail}")


def run_acceptance(serve: bool = False) -> None:
    root_dsn = test_database_url()
    assert_test_database_dsn(root_dsn)

    with temporary_test_schema(root_dsn, prefix="test") as (schema, scoped_dsn):
        api_port = _free_port()
        model_port = _free_port()
        mcp_port = _free_port()
        mat_mcp_port = _free_port()
        panel = ControlPanelState()
        model_srv = _start_fixture_model_server(panel, model_port)
        mat_mcp_srv, mat_mcp_state = _start_mat_mcp_server(mat_mcp_port)
        model_base = f"http://127.0.0.1:{model_port}/v1"
        mcp_base = f"http://127.0.0.1:{mcp_port}"
        mat_mcp_base = f"http://127.0.0.1:{mat_mcp_port}"
        _seed_users(scoped_dsn)

        with tempfile.TemporaryDirectory(prefix="agentos-mat-") as tmpdir:
            cmap = Path(tmpdir) / "channel-map.yaml"
            cmap.write_text(
                "users:\n  alice: alice-gh\n  bob: bob-gh\n"
                "repositories:\n  demo/billing:\n    developers: [alice, bob]\n",
                encoding="utf-8",
            )
            env = {
                **os.environ,
                "AGENTOS_DB": scoped_dsn,
                "AGENTOS_DB_SCHEMA": schema,
                "AGENTOS_HOST": "127.0.0.1",
                "AGENTOS_PASSWORD": "owner-password",
                "AGENTOS_CREDENTIAL_KEY": Fernet.generate_key().decode("ascii"),
                "AGENTOS_MODEL": "fixture-model",
                "AGENTOS_MODEL_URL": model_base,
                "AGENTOS_MODEL_KEY": "fixture-key",
                "AGENTOS_TEAM_MAX_HOPS": "3",
                "AGENTOS_WATCHDOG_MODE": "enforce",
                "AGENTOS_CHANNEL_MAP": str(cmap),
            }
            procs: list[subprocess.Popen[bytes]] = []
            try:
                mcp_proc = subprocess.Popen(
                    [
                        sys.executable,
                        str(ROOT / "tests" / "mcp_fixture.py"),
                        "--port",
                        str(mcp_port),
                    ],
                    env=env,
                    cwd=str(ROOT),
                )
                procs.append(mcp_proc)
                api_proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "agentos.main",
                        "serve",
                        "--port",
                        str(api_port),
                    ],
                    env=env,
                    cwd=str(ROOT),
                )
                procs.append(api_proc)

                (Path(tmpdir) / "fault").write_text("released")

                def launch_worker():
                    command = (
                        [sys.executable, str(ROOT / "tests/peer_scenarios.py"), tmpdir, "worker"]
                        if serve
                        else [sys.executable, "-m", "agentos.main", "worker"]
                    )
                    return subprocess.Popen(
                        command,
                        env=env,
                        cwd=str(ROOT),
                    )

                for _w_idx in range(1, 4):
                    procs.append(launch_worker())
                base_url = f"http://127.0.0.1:{api_port}"
                _wait_ready(mcp_base + "/.well-known/oauth-protected-resource")
                _wait_ready(mat_mcp_base + "/.well-known/oauth-protected-resource")
                _wait_ready(base_url + "/api/session")
                seeded = _seed_workspace_via_api(base_url, model_base, mat_mcp_base)

                if serve:
                    os.environ["AGENTOS_CHANNEL_MAP"] = str(cmap)
                panel.scenarios = PeerScenarios(
                    scoped_dsn, seeded, procs, panel, launch_worker, tmpdir,
                    base_url=base_url, callback=_fixture_callback,
                )
                if serve:
                    print(
                        json.dumps(
                            {
                                "schema": schema,
                                "workspace_url": base_url,
                                "control_panel_url": f"http://127.0.0.1:{model_port}/panel/state",
                                "mcp_url": mcp_base,
                                "mat_mcp_url": mat_mcp_base,
                                "channel_map": str(cmap),
                                "agents": seeded,
                                "logins": {
                                    "owner": "owner-password",
                                    "alice": "alice-pass",
                                    "bob": "bob-pass",
                                    "carol": "carol-pass",
                                },
                            },
                            indent=2,
                        ),
                        flush=True,
                    )
                    stop = threading.Event()
                    signal.signal(signal.SIGINT, lambda *_: stop.set())
                    signal.signal(signal.SIGTERM, lambda *_: stop.set())
                    while not stop.is_set():
                        time.sleep(0.5)
                else:
                    evidence: dict[str, Any] = {
                        "schema": schema,
                        "mcp_url": mcp_base,
                        "mat_mcp_url": mat_mcp_base,
                    }
                    with httpx.Client(
                        base_url=base_url,
                        headers={"X-Workspace-Request": "1"},
                        timeout=25.0,
                    ) as client:
                        lr = client.post(
                            "/api/login",
                            json={"username": "alice", "password": "alice-pass"},
                        )
                        assert lr.status_code == 200, lr.text
                        cookie_header = "; ".join(
                            f"{k}={v}" for k, v in client.cookies.items()
                        )

                        # 1. Verify genuine overlapping parallel execution across two Workers
                        panel.update(
                            {
                                "reset_calls": True,
                                "stage_plan_mode": "parallel",
                                "agent_delays": {"security": 0.65, "perf": 0.65},
                                "agent_scripts": {},
                            }
                        )
                        tr1 = client.post(
                            "/api/tasks",
                            json={
                                "text": "@Security Reviewer @Perf Reviewer Independently audit",
                                "request_id": "mat-parallel-1",
                                "agent_ids": [seeded["security"], seeded["perf"]],
                            },
                        )
                        assert tr1.status_code == 200, tr1.text
                        tid1 = tr1.json()["thread_id"]
                        d1 = _poll_thread_until(
                            client, tid1, lambda d: d.get("status") == "completed"
                        )
                        speakers1 = {
                            m["speaker_agent"]
                            for m in d1["messages"]
                            if m["role"] == "assistant"
                        }
                        assert speakers1 == {seeded["security"], seeded["perf"]}
                        calls1 = [
                            c for c in panel.get()["calls"] if c.get("kind") == "agent"
                        ]
                        sec_c = next(c for c in calls1 if c["agent_key"] == "security")
                        perf_c = next(c for c in calls1 if c["agent_key"] == "perf")
                        overlap = min(sec_c["ended_at"], perf_c["ended_at"]) - max(
                            sec_c["started_at"], perf_c["started_at"]
                        )
                        assert overlap > 0.1, (
                            f"Expected overlapping parallel Worker intervals, got {sec_c} vs {perf_c}"
                        )
                        evidence["parallel_overlap_seconds"] = round(overlap, 3)

                        # PW-01. Observe actual inputs and tool messages on separate Worker leases.
                        for mode in ("sequential", "parallel"):
                            trial = (
                                client.post(
                                    "/api/tasks",
                                    json={
                                        "agent_id": seeded["architect"],
                                        "text": "Ready",
                                        "request_id": "peer-setup-" + mode,
                                    },
                                )
                                .raise_for_status()
                                .json()["thread_id"]
                            )
                            _poll_thread_until(
                                client, trial, lambda d: d.get("status") == "completed"
                            )
                            for key in ("security", "perf"):
                                client.post(
                                    f"/api/threads/{trial}/agents", json={"agent_id": seeded[key]}
                                ).raise_for_status()
                            panel.update(
                                {
                                    "reset_calls": True,
                                    "agent_delays": {},
                                    "agent_scripts": {
                                        "architect": [
                                            {
                                                "tool_calls": [
                                                    {
                                                        "id": "consult-1",
                                                        "name": "mention_agent",
                                                        "arguments": {
                                                            "handles": [
                                                                "security-reviewer",
                                                                "perf-reviewer",
                                                            ],
                                                            "prompt": "Review",
                                                            "mode": mode,
                                                            "wait": True,
                                                        },
                                                    }
                                                ]
                                            },
                                            {"content": "Revised plan"},
                                        ],
                                        "security": [{"delay_seconds": 1, "content": "SEC-41"}],
                                        "perf": [{"content": "PERF-82"}],
                                    },
                                }
                            )
                            client.post(
                                f"/api/threads/{trial}/messages",
                                json={
                                    "text": "@architect Review PUBLIC-01",
                                    "request_id": "peer-" + mode,
                                },
                            ).raise_for_status()
                            detail = _poll_thread_until(
                                client, trial, lambda d: d.get("status") == "completed"
                            )
                            calls = [c for c in panel.get()["calls"] if c.get("kind") == "agent"]
                            reviewers = [c for c in calls if c["agent_key"] == "perf"]
                            assert len(reviewers) == 1, (mode, [c["agent_key"] for c in calls])
                            assert bool(reviewers[0]["marker_counts"]["SEC-41"]) == (
                                mode == "sequential"
                            )
                            last = [c for c in calls if c["agent_key"] == "architect"][-1]
                            assert last["tool_call_ids"].count("consult-1") == 1, last[
                                "tool_call_ids"
                            ]
                            result = next(v for v in last["tool_results"] if "SEC-41" in v)
                            assert result.index("SEC-41") < result.index("PERF-82")
                            assert (
                                sum(r["state"] == "continued" for r in detail["execution_log"]) == 1
                            )
                            evidence["peer_wait_" + mode] = "ordered, exactly once"
                            panel.update({"agent_scripts": {}})

                        # 2. Verify /shared/ file write -> ask_user pause/resume -> mention_agent handoff
                        #    -> real read_file tool read-back + personal OAuth audit_repo_policy + record_perf_marker
                        panel.update(
                            {
                                "reset_calls": True,
                                "agent_delays": {},
                                "stage_plan_mode": "sequential",
                                "agent_scripts": {
                                    "architect": [
                                        {
                                            "tool_calls": [
                                                {
                                                    "id": "call-w1",
                                                    "name": "write_file",
                                                    "arguments": {
                                                        "file_path": "/shared/contract.md",
                                                        "content": "CONTRACT-ALPHA-42",
                                                    },
                                                }
                                            ]
                                        },
                                        {
                                            "tool_calls": [
                                                {
                                                    "id": "call-ask1",
                                                    "name": "ask_user",
                                                    "arguments": {
                                                        "text": "Approve contract?",
                                                        "options": ["Approve"],
                                                    },
                                                }
                                            ]
                                        },
                                        {
                                            "tool_calls": [
                                                {
                                                    "id": "call-m1",
                                                    "name": "mention_agent",
                                                    "arguments": {
                                                        "handles": ["security-reviewer"],
                                                        "prompt": "Read /shared/contract.md and audit demo/billing.",
                                                    },
                                                }
                                            ]
                                        },
                                        {"content": "Architect published /shared/contract.md."},
                                    ],
                                    "security": [
                                        {
                                            "tool_calls": [
                                                {
                                                    "id": "call-r1",
                                                    "name": "read_file",
                                                    "arguments": {
                                                        "file_path": "/shared/contract.md",
                                                    },
                                                }
                                            ]
                                        },
                                        {
                                            "tool_calls": [
                                                {
                                                    "id": "call-pol1",
                                                    "name": seeded["audit_repo_policy_tool"],
                                                    "arguments": {"repo": "demo/billing"},
                                                }
                                            ]
                                        },
                                        {
                                            "content": "Security finished read and policy audit",
                                            "echo_last_tool_result": True,
                                        },
                                    ],
                                    "perf": [
                                        {
                                            "tool_calls": [
                                                {
                                                    "id": "call-pm1",
                                                    "name": seeded["record_perf_marker_tool"],
                                                    "arguments": {"label": "mat-bench-1"},
                                                }
                                            ]
                                        },
                                        {
                                            "content": "Perf recorded marker",
                                            "echo_last_tool_result": True,
                                        },
                                    ],
                                },
                            }
                        )
                        tr2 = client.post(
                            "/api/tasks",
                            json={
                                "text": "@Architect Draft /shared/contract.md",
                                "request_id": "mat-handoff-1",
                                "agent_id": seeded["architect"],
                            },
                        )
                        assert tr2.status_code == 200, tr2.text
                        tid2 = tr2.json()["thread_id"]
                        for ag_id in (seeded["security"], seeded["perf"]):
                            inv = client.post(
                                f"/api/threads/{tid2}/agents",
                                json={"agent_id": ag_id},
                            )
                            assert inv.status_code == 200, inv.text
                        d2_wait = _poll_thread_until(
                            client, tid2, lambda d: d.get("status") == "waiting"
                        )
                        qid = d2_wait["pending_questions"][0]["question_id"]
                        ans = client.post(
                            f"/api/threads/{tid2}/messages",
                            json={
                                "text": "Approve",
                                "request_id": "mat-handoff-ans-1",
                                "question_id": qid,
                            },
                        )
                        assert ans.status_code == 200, ans.text

                        # Security Reviewer reads /shared/contract.md, then pauses for alice's personal OAuth
                        # on `audit_repo_policy`!
                        d2_oauth = _poll_thread_until(
                            client,
                            tid2,
                            lambda d: d.get("status") == "waiting"
                            and any(
                                bool(pq.get("mcp_server"))
                                for pq in d.get("pending_questions", [])
                            ),
                        )
                        oauth_pq = next(
                            pq
                            for pq in d2_oauth["pending_questions"]
                            if pq.get("mcp_server")
                        )
                        alice_auth = client.post(
                            f"/api/mcp/servers/{oauth_pq['mcp_server']}/authorize",
                            json={"thread": tid2, "question": oauth_pq["question_id"]},
                        )
                        assert alice_auth.status_code == 200, alice_auth.text
                        _complete_oauth_consent(client, alice_auth.json()["url"], "alice")

                        d2_done = _poll_thread_until(
                            client,
                            tid2,
                            lambda d: d.get("status") == "completed"
                            and any(
                                m.get("speaker_agent") == seeded["security"]
                                for m in d.get("messages", [])
                                if m.get("role") == "assistant"
                            ),
                        )
                        assert d2_done["pending_questions"] == [], d2_done["pending_questions"]
                        # Verify REAL tool read-back in model call history (not hardcoded assistant prose)
                        sec_calls = [
                            c
                            for c in panel.get()["calls"]
                            if c.get("kind") == "agent" and c.get("agent_key") == "security"
                        ]
                        assert any(
                            "CONTRACT-ALPHA-42" in tr
                            for sc in sec_calls
                            for tr in sc.get("tool_results", [])
                        ), f"Security Reviewer never received real read_file result: {sec_calls}"
                        assert any(
                            "policy-ok:demo/billing:by=alice" in tr
                            for sc in sec_calls
                            for tr in sc.get("tool_results", [])
                        ), f"Security Reviewer never received audit_repo_policy result: {sec_calls}"

                        # Also invoke Perf Reviewer's non-read-only `record_perf_marker` tool
                        p_msg = client.post(
                            f"/api/threads/{tid2}/messages",
                            json={
                                "text": "@perf-reviewer Record benchmark marker",
                                "request_id": "mat-perf-mcp-1",
                            },
                        )
                        assert p_msg.status_code == 200, p_msg.text
                        _poll_thread_until(
                            client,
                            tid2,
                            lambda d: d.get("status") == "completed"
                            and any(
                                m.get("speaker_agent") == seeded["perf"]
                                and "marker-recorded:mat-bench-1" in m.get("text", "")
                                for m in d.get("messages", [])
                                if m.get("role") == "assistant"
                            ),
                        )
                        assert any(
                            c["tool"] == "audit_repo_policy" and c["who"] == "alice"
                            for c in mat_mcp_state["calls"]
                        )
                        assert any(
                            c["tool"] == "record_perf_marker"
                            and c["arguments"].get("label") == "mat-bench-1"
                            for c in mat_mcp_state["calls"]
                        )
                        evidence["wait_resume_shared_handoff_and_mcp"] = "passed"

                        # 3. Verify dual-stream concurrent takeover with live WebSocket attempt_reset
                        #    isolation (Architect + Perf Reviewer stream simultaneously; only Perf lease expires)
                        ws_collector = LiveTraceWsCollector("127.0.0.1", api_port, cookie_header)
                        ws_collector.start()
                        try:
                            panel.update(
                                {
                                    "reset_calls": True,
                                    "agent_delays": {},
                                    "stage_plan_mode": "parallel",
                                    "agent_scripts": {
                                        "architect": [
                                            {
                                                "stream_chunks": [
                                                    "ARCH-LIVE-1 ",
                                                    "ARCH-LIVE-2 ",
                                                    "ARCH-LIVE-3",
                                                ],
                                                "chunk_delay_seconds": 0.45,
                                            }
                                        ],
                                        "perf": [
                                            {
                                                "stream_chunks": [
                                                    "PERF-STALE-1 ",
                                                    "PERF-STALE-2 ",
                                                    "PERF-STALE-3",
                                                ],
                                                "chunk_delay_seconds": 0.55,
                                            },
                                            {
                                                "stream_chunks": [
                                                    "PERF-NEW-1 ",
                                                    "PERF-NEW-2",
                                                ],
                                                "chunk_delay_seconds": 0.1,
                                            },
                                        ],
                                    },
                                }
                            )
                            tr3 = client.post(
                                "/api/tasks",
                                json={
                                    "text": "@Architect @Perf Reviewer Stream concurrently and survive peer takeover",
                                    "request_id": "mat-dual-takeover-1",
                                    "agent_ids": [seeded["architect"], seeded["perf"]],
                                },
                            )
                            assert tr3.status_code == 200, tr3.text
                            tid3 = tr3.json()["thread_id"]
                            task3_id = tr3.json()["id"]

                            # Wait until BOTH Architect and Perf Reviewer are concurrently running,
                            # then expire ONLY Perf Reviewer's lease mid-stream!
                            store_check = Store(Settings(scoped_dsn, password="owner-password"))
                            arch_run_id: str | None = None
                            perf_run_id: str | None = None
                            try:
                                t_end = time.monotonic() + 12.0
                                while time.monotonic() < t_end:
                                    with store_check.connection(True) as db:
                                        live_rows = db.execute(
                                            """SELECT id, agent_id, attempts
                                               FROM runs
                                               WHERE task = %s AND state = 'running' AND mode = 'normal'""",
                                            (task3_id,),
                                        ).fetchall()
                                        by_ag = {
                                            str(r["agent_id"]): str(r["id"])
                                            for r in live_rows
                                        }
                                        if (
                                            seeded["architect"] in by_ag
                                            and seeded["perf"] in by_ag
                                        ):
                                            arch_run_id = by_ag[seeded["architect"]]
                                            perf_run_id = by_ag[seeded["perf"]]
                                            # Wait briefly so first SSE chunks emit on both streams
                                            time.sleep(0.25)
                                            db.execute(
                                                "UPDATE runs SET lease_until = %s WHERE id = %s",
                                                (time.time() - 60.0, perf_run_id),
                                            )
                                            break
                                    time.sleep(0.05)
                                assert arch_run_id and perf_run_id, (
                                    "Expected both Architect and Perf Reviewer running concurrently"
                                )
                            finally:
                                store_check.db.close()

                            d3_done = _poll_thread_until(
                                client, tid3, lambda d: d.get("status") == "completed"
                            )
                            time.sleep(0.25)
                        finally:
                            live_frames = ws_collector.stop()

                        # Verify DB/execution_log takeover strictly hit Perf Reviewer only
                        exec_by_run = {
                            r["run"]: r for r in d3_done.get("execution_log", [])
                        }
                        perf_reclaimed = [
                            ev
                            for ev in exec_by_run[perf_run_id]["events"]
                            if ev.get("kind") == "started"
                            and ev.get("data", {}).get("reclaimed")
                        ]
                        arch_reclaimed = [
                            ev
                            for ev in exec_by_run[arch_run_id]["events"]
                            if ev.get("kind") == "started"
                            and ev.get("data", {}).get("reclaimed")
                        ]
                        assert len(perf_reclaimed) == 1, exec_by_run[perf_run_id]
                        assert len(arch_reclaimed) == 0, exec_by_run[arch_run_id]

                        # Verify live WebSocket frames: attempt_reset targeted ONLY perf_run_id
                        t3_frames = [
                            f for f in live_frames if f.get("task") == task3_id
                        ]
                        perf_resets = [
                            f
                            for f in t3_frames
                            if f.get("kind") == "attempt_reset"
                            and f.get("run") == perf_run_id
                        ]
                        arch_resets = [
                            f
                            for f in t3_frames
                            if f.get("kind") == "attempt_reset"
                            and f.get("run") == arch_run_id
                        ]
                        assert len(perf_resets) >= 1, (
                            f"Expected attempt_reset live_trace frame for Perf run {perf_run_id}, got: {t3_frames}"
                        )
                        assert len(arch_resets) == 0, (
                            f"Unexpected attempt_reset live_trace frame for Architect run {arch_run_id}: {arch_resets}"
                        )
                        arch_deltas = [
                            f for f in t3_frames if f.get("run") == arch_run_id
                        ]
                        perf_deltas = [
                            f for f in t3_frames if f.get("run") == perf_run_id
                        ]
                        assert arch_deltas and perf_deltas, (
                            f"Expected live_trace frames on both streams: {t3_frames}"
                        )

                        # Verify final persisted replies for both streams
                        arch_msgs = [
                            m["text"]
                            for m in d3_done["messages"]
                            if m.get("role") == "assistant"
                            and m.get("speaker_agent") == seeded["architect"]
                        ]
                        perf_msgs = [
                            m["text"]
                            for m in d3_done["messages"]
                            if m.get("role") == "assistant"
                            and m.get("speaker_agent") == seeded["perf"]
                        ]
                        assert any(
                            "ARCH-LIVE-1 ARCH-LIVE-2 ARCH-LIVE-3" in txt for txt in arch_msgs
                        ), arch_msgs
                        assert any(
                            "PERF-NEW-1 PERF-NEW-2" in txt and "PERF-STALE-1" not in txt
                            for txt in perf_msgs
                        ), perf_msgs

                        evidence["dual_stream_takeover"] = {
                            "perf_reclaimed_events": len(perf_reclaimed),
                            "arch_reclaimed_events": len(arch_reclaimed),
                            "ws_perf_attempt_resets": len(perf_resets),
                            "ws_arch_attempt_resets": len(arch_resets),
                            "ws_arch_frames": len(arch_deltas),
                            "ws_perf_frames": len(perf_deltas),
                        }

                        # PW-03 runs last, since draining changes this launcher's worker count.
                        scenario = panel.scenarios.control({"peer_case": "PW-03"})
                        assert scenario["active_workers"] == len(scenario["heartbeats"]) == 1
                        trial = scenario["thread"]
                        endpoint = f"/api/threads/{trial}/messages"
                        client.post(
                            endpoint,
                            json={
                                "text": "@architect Review, then @zero-tool-critic summarize.",
                                "request_id": "solo-consult",
                            },
                        ).raise_for_status()
                        paused = _poll_thread_until(
                            client, trial, lambda d: bool(d.get("pending_questions"))
                        )
                        assert any(
                            r["state"] == "awaiting_children" for r in paused["execution_log"]
                        )
                        with httpx.Client(
                            base_url=base_url, headers={"X-Workspace-Request": "1"}
                        ) as bob:
                            bob.post(
                                "/api/login", json={"username": "bob", "password": "bob-pass"}
                            ).raise_for_status()
                            separate = (
                                bob.post(
                                    "/api/tasks",
                                    json={
                                        "text": "Reply OK",
                                        "agent_id": seeded["architect"],
                                        "request_id": "solo-bob",
                                    },
                                )
                                .raise_for_status()
                                .json()
                            )
                            _poll_thread_until(
                                bob, separate["thread_id"], lambda d: d["status"] == "completed"
                            )
                        db = panel.scenarios.db
                        owner = panel.scenarios.owner
                        arch = next(a for a in db.agents(owner) if a["id"] == seeded["architect"])
                        db.save_agent(
                            owner,
                            {
                                "name": arch["name"],
                                "instructions": arch["instructions"],
                                "tools": [],
                                "model_connection": seeded["text_connection"],
                            },
                            arch["id"],
                        )
                        time.sleep(16)
                        client.post(
                            endpoint,
                            json={
                                "text": "Shanghai",
                                "request_id": "solo-answer",
                                "question_id": paused["pending_questions"][0]["question_id"],
                            },
                        ).raise_for_status()
                        _poll_thread_until(client, trial, lambda d: d["status"] == "completed")
                        calls = panel.get()["calls"]
                        assert [c["agent_key"] for c in calls if c.get("kind") == "agent"][
                            -1
                        ] == "critic"
                        segments = panel.scenarios.live()["segments"]
                        (resumed,) = [s for s in segments if s["peer_resume"]]
                        assert resumed["model"] == "fixture-mm" and resumed["requests"] == 1
                        client.post(
                            endpoint,
                            json={
                                "text": "@architect Identify the plan.",
                                "request_id": "solo-post-switch",
                            },
                        ).raise_for_status()
                        _poll_thread_until(client, trial, lambda d: d["status"] == "completed")
                        assert panel.get()["calls"][-1]["model"] == "fixture-text"
                        evidence["one_worker"] = (
                            "outer stage, independent task, budget and model switch passed"
                        )

                        print(
                            "3-Worker multi-Agent acceptance passed:\n"
                            + json.dumps(evidence, indent=2),
                            flush=True,
                        )
            finally:
                if panel.scenarios:
                    panel.scenarios.gate.set()
                    panel.scenarios.fault.write_text("released")
                    panel.scenarios.db.close()
                for p in procs:
                    p.terminate()
                for p in procs:
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                model_srv.shutdown()
                mat_mcp_srv.shutdown()


if __name__ == "__main__":
    run_acceptance(serve=(len(sys.argv) > 1 and sys.argv[1] == "serve"))
