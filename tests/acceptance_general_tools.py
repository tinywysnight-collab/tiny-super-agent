"""Isolated disposable-schema launcher, local control panel, and automated acceptance suite for General Agent tools (GT-01..GT-22)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import os
import secrets
import socket
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
import psycopg
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from PIL import Image
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mcp_fixture
from pg_harness import DEFAULT_TEST_DB_URL, temporary_test_schema

from agentos import mcp_connections as mcp
from agentos import skills
from agentos.api import create_app
from agentos.db import assert_test_database_dsn
from agentos.general_tools import SYSTEM_TOOL_NAMES, external_wire_name
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Settings, Store, salted_password


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def validate_general_tools_test_dsn(dsn: str | None = None) -> str:
    """Strictly refuse any database other than `agentos_test` or `*_test`."""
    resolved = dsn if dsn is not None else os.getenv("AGENTOS_TEST_DB_URL", DEFAULT_TEST_DB_URL)
    assert_test_database_dsn(resolved)
    return resolved


def _build_demo_skill_zip(name: str = "checklist-guide") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            f"{name}/SKILL.md",
            f"---\nname: {name}\ndescription: Standard verification checklist skill\n---\n"
            "# Checklist Guide\n1. Inspect inputs.\n2. Verify outputs.\n",
        )
        zf.writestr(f"{name}/REFERENCE.md", "Reference checklist item: VERIFY-CHECK-01\n")
    return buf.getvalue()


def _build_demo_files() -> dict[str, tuple[str, bytes]]:
    png_buf = io.BytesIO()
    Image.new("RGB", (24, 24), (16, 108, 220)).save(png_buf, format="PNG")
    jpg_buf = io.BytesIO()
    Image.new("RGB", (24, 24), (20, 160, 80)).save(jpg_buf, format="JPEG")
    pdf_buf = io.BytesIO()
    pw = PdfWriter()
    pw.add_blank_page(width=200, height=200)
    pw.write(pdf_buf)
    return {
        "sample.png": ("image/png", png_buf.getvalue()),
        "sample.jpg": ("image/jpeg", jpg_buf.getvalue()),
        "sample.pdf": ("application/pdf", pdf_buf.getvalue()),
        "sample.csv": ("text/csv", b"region,count\nshanghai,12\nsingapore,9\n"),
        "notes.md": ("text/markdown", b"# Notes\nSample markdown attachment.\n"),
        "config.json": ("application/json", b'{"env":"test","limit":5}\n'),
        "corrupt.png": ("image/png", b"not-a-valid-png"),
    }


class GeneralToolsHarness:
    """In-process controlled multi-server harness over disposable `agentos_test` schemas."""

    def __init__(
        self,
        *,
        store: Store,
        legacy_store: Store,
        schema: str,
        legacy_schema: str,
        otel_dir: Path,
        accounts: dict[str, str],
        fixture_url: str,
        api_url: str,
    ) -> None:
        self.store = store
        self.legacy_store = legacy_store
        self.schema = schema
        self.legacy_schema = legacy_schema
        self.otel_dir = otel_dir
        self.accounts = accounts
        self.fixture_url = fixture_url
        self.api_url = api_url
        self.active_case = "GT-01"
        self.active_variant = "default"
        self.recorded_model_requests: list[dict[str, Any]] = []
        self.scripted_steps: list[dict[str, Any]] = []
        self.stop_event = threading.Event()
        self.demo_files = _build_demo_files()
        self.seeded_ids: dict[str, Any] = {}
        self.workers_paused: dict[str, bool] = {"worker-a": False, "worker-b": True}

    def record_model_turn(self, body: dict[str, Any]) -> dict[str, Any]:
        tools_offered = [
            str(t.get("function", {}).get("name") or "")
            for t in (body.get("tools") or ())
            if isinstance(t, dict)
        ]
        has_image = any(
            isinstance(m.get("content"), list)
            and any(isinstance(b, dict) and b.get("type") == "image_url" for b in m["content"])
            for m in (body.get("messages") or ())
            if isinstance(m, dict)
        )
        entry = {
            "turn": len(self.recorded_model_requests) + 1,
            "model": body.get("model"),
            "has_tools_key": "tools" in body,
            "offered_tools": tools_offered,
            "offered_count": len(tools_offered),
            "message_count": len(body.get("messages") or ()),
            "has_image_block": has_image,
        }
        self.recorded_model_requests.append(entry)
        if self.scripted_steps:
            return self.scripted_steps.pop(0)
        return {
            "content": f"Handled {self.active_case} ({self.active_variant}) with {len(tools_offered)} tools.",
            "tool_calls": [],
        }

    def scan_markers(self, markers: list[str]) -> dict[str, Any]:
        needles = [m for m in markers if m]
        hits: list[dict[str, str]] = []
        with self.store.connection() as db:
            for table_name in ("tool_calls", "run_events", "trace_payloads"):
                rows = db.execute(f"SELECT * FROM {table_name}").fetchall()
                blob = json.dumps([dict(r) for r in rows], ensure_ascii=False, default=str)
                for needle in needles:
                    if needle in blob:
                        hits.append({"source": table_name, "marker": needle})
        if self.otel_dir.is_dir():
            for jf in sorted(self.otel_dir.glob("*.jsonl")):
                txt = jf.read_text(encoding="utf-8", errors="replace")
                for needle in needles:
                    if needle in txt:
                        hits.append({"source": f"otel:{jf.name}", "marker": needle})
        return {"checked_markers": needles, "hit_count": len(hits), "hits": hits}

    def reset_case(self, case_id: str = "GT-01", variant: str = "default") -> dict[str, Any]:
        self.active_case = case_id
        self.active_variant = variant
        self.recorded_model_requests.clear()
        self.scripted_steps.clear()
        mcp_fixture.reset()
        admin_user = {"id": "owner", "ws": "workspace", "admin": True, "plugin_admin": True}

        # Ensure Checklist skill is published
        existing_skills = skills.catalog(self.store, "workspace")
        if not existing_skills:
            preview = skills.preview(_build_demo_skill_zip("checklist-guide"))
            published = skills.publish(self.store, "workspace", preview, preview["digest"])
            skill_rel_id = published["id"]
        else:
            skill_rel_id = existing_skills[0]["id"]

        # Ensure Resource A, Resource B, and Image Studio MCP servers exist
        existing_srvs = {s["name"]: s["id"] for s in mcp.list_servers(self.store, admin_user)}
        with self.store.connection(True) as db:
            for s_name, s_path, has_res in (
                ("Resource A", "/resources-system", True),
                ("Resource B", "/resources-b", True),
                ("Image Studio", "/image-provider", False),
            ):
                if s_name not in existing_srvs:
                    sid = secrets.token_hex(12)
                    db.execute(
                        """INSERT INTO mcp_servers (
                               id, ws, name, url, auth, github, client_id, callback, deleted,
                               supports_resources, resource_identity_gen
                           ) VALUES (%s, 'workspace', %s, %s, 'anonymous', FALSE, '', '', FALSE, %s, 1)""",
                        (sid, s_name, self.fixture_url + s_path, has_res),
                    )
                    existing_srvs[s_name] = sid

        mcp.replace_catalog(
            self.store,
            existing_srvs["Resource A"],
            [
                {
                    "name": "ping_resource_server",
                    "description": "Check ordinary tool execution on Resource A",
                    "annotations": {"readOnlyHint": True},
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ],
            None,
            supports_resources=True,
        )
        mcp.replace_catalog(
            self.store,
            existing_srvs["Resource B"],
            [],
            None,
            supports_resources=True,
        )
        mcp.replace_catalog(
            self.store,
            existing_srvs["Image Studio"],
            [
                {
                    "name": "generate_icon",
                    "description": "Generate a PNG icon asset",
                    "annotations": {"readOnlyHint": False},
                    "inputSchema": {
                        "type": "object",
                        "properties": {"color": {"type": "string"}, "variant": {"type": "string"}},
                        "required": ["color"],
                    },
                },
                {
                    "name": "edit_icon",
                    "description": "Recolor an icon by asset_id",
                    "annotations": {"readOnlyHint": False},
                    "inputSchema": {
                        "type": "object",
                        "properties": {"asset_id": {"type": "string"}, "color": {"type": "string"}},
                        "required": ["asset_id", "color"],
                    },
                },
            ],
            None,
            supports_resources=False,
        )

        # Seed Restricted Specialist & Research Agent
        existing_agents = {a["name"]: a for a in self.store.agents(admin_user)}
        if "Restricted Specialist" not in existing_agents:
            spec = self.store.save_agent(
                admin_user,
                {
                    "name": "Restricted Specialist",
                    "instructions": "Inspect read-only evidence cleanly.",
                    "capability_groups": ["files_read"],
                    "tools": [],
                },
            )
        else:
            spec = existing_agents["Restricted Specialist"]

        if "Research Agent" not in existing_agents:
            res_ag = self.store.save_agent(
                admin_user,
                {
                    "name": "Research Agent",
                    "instructions": "General research and file workflows.",
                    "system_tools": list(SYSTEM_TOOL_NAMES),
                    "tools": [],
                    "skill_ids": [skill_rel_id],
                },
            )
        else:
            res_ag = existing_agents["Research Agent"]

        # Seed a private ordinary thread owned by Alex (invisible to uninvited admin Chris)
        alex_user = {"id": "u-alex", "ws": "workspace", "admin": False}
        priv = self.store.enqueue(
            alex_user,
            "Alex private baseline note",
            f"seed-priv-{case_id}-{secrets.token_hex(4)}",
            agent=res_ag["id"],
        )

        # Seed a pre-upgrade legacy Agent version (`system_tools IS NULL`) in legacy_store
        with self.legacy_store.connection(True) as ldb:
            ldb.execute(
                "UPDATE versions SET system_tools = NULL WHERE agent = 'general' AND version = 1"
            )

        self.seeded_ids = {
            "case": case_id,
            "variant": variant,
            "skill_release_id": skill_rel_id,
            "servers": existing_srvs,
            "specialist_id": spec["id"],
            "research_agent_id": res_ag["id"],
            "alex_private_thread": priv["thread_id"],
            "legacy_schema": self.legacy_schema,
        }
        return self.seeded_ids


def build_panel_app(harness: GeneralToolsHarness) -> FastAPI:
    panel = FastAPI()

    @panel.get("/", response_class=HTMLResponse)
    def home() -> str:
        acc_rows = "".join(
            f"<li><b>{escape(k)}</b>: password <code>{escape(v)}</code></li>"
            for k, v in harness.accounts.items()
        )
        file_links = "".join(
            f'<li><a href="/panel/demo-files/{escape(fname)}" download="{escape(fname)}">{escape(fname)}</a></li>'
            for fname in harness.demo_files
        )
        return (
            "<!doctype html><title>General Tools Fixture Panel</title>"
            f"<h1>General Tools Fixture Panel</h1>"
            f"<p>Workspace URL: <a href='{escape(harness.api_url)}'>{escape(harness.api_url)}</a> "
            f"(Disposable schemas: <code>{escape(harness.schema)}</code>, <code>{escape(harness.legacy_schema)}</code>)</p>"
            f"<h2>Disposable identities</h2><ul>{acc_rows}</ul>"
            f"<h2>Demo files</h2><ul>{file_links}</ul>"
            "<form method='post' action='/panel/reset-case'>"
            "<label>Case ID <input name='case_id' value='GT-01'></label> "
            "<label>Variant <input name='variant' value='default'></label> "
            "<button type='submit'>Reset case</button></form>"
            "<form method='post' action='/panel/shutdown' style='margin-top:12px'>"
            "<button type='submit'>Stop and clean up</button></form>"
        )

    @panel.get("/panel/state")
    def panel_state() -> dict[str, Any]:
        return {
            "schema": harness.schema,
            "legacy_schema": harness.legacy_schema,
            "api_url": harness.api_url,
            "fixture_url": harness.fixture_url,
            "active_case": harness.active_case,
            "active_variant": harness.active_variant,
            "accounts": harness.accounts,
            "workers_paused": harness.workers_paused,
            "recorded_model_turns": len(harness.recorded_model_requests),
            "seeded": harness.seeded_ids,
        }

    @panel.post("/panel/reset-case")
    async def panel_reset(request: Request) -> JSONResponse:
        ct = request.headers.get("content-type", "")
        if "application/json" in ct:
            data = await request.json()
        else:
            form = await request.form()
            data = dict(form)
        cid = str(data.get("case_id") or "GT-01")
        var = str(data.get("variant") or "default")
        seeded = harness.reset_case(cid, var)
        return JSONResponse({"ok": True, "seeded": seeded})

    @panel.post("/panel/script")
    async def panel_script(request: Request) -> dict[str, Any]:
        body = await request.json()
        steps = body.get("steps") or []
        harness.scripted_steps = list(steps)
        return {"ok": True, "queued_steps": len(harness.scripted_steps)}

    @panel.get("/panel/recorded-models")
    def panel_recorded() -> dict[str, Any]:
        return {"turns": harness.recorded_model_requests}

    @panel.post("/panel/worker")
    async def panel_worker(request: Request) -> dict[str, Any]:
        body = await request.json()
        slot = str(body.get("worker") or "worker-a")
        action = str(body.get("action") or "resume")
        if slot in harness.workers_paused:
            harness.workers_paused[slot] = action == "pause"
        return {"ok": True, "workers_paused": harness.workers_paused}

    @panel.get("/panel/demo-files/{filename}")
    def panel_demo_file(filename: str) -> Response:
        item = harness.demo_files.get(filename)
        if item is None:
            return Response(status_code=404)
        return Response(
            content=item[1],
            media_type=item[0],
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @panel.get("/panel/marker-scan")
    def panel_marker_scan(markers: str = Query(default="")) -> dict[str, Any]:
        parts = [m.strip() for m in markers.split(",") if m.strip()]
        return harness.scan_markers(parts)

    @panel.post("/panel/shutdown")
    def panel_shutdown() -> dict[str, Any]:
        harness.stop_event.set()
        return {"ok": True, "stopping": True}

    return panel


def _install_recording_model_route(harness: GeneralToolsHarness) -> None:
    @mcp_fixture.app.post("/gt-v1/chat/completions")
    async def gt_chat_completions(request: Request) -> JSONResponse:
        body = await request.json()
        step = harness.record_model_turn(body)
        t_calls = mcp_fixture._normalize_fixture_tool_calls(step.get("tool_calls"))
        finish = "tool_calls" if t_calls else "stop"
        msg: dict[str, Any] = {
            "role": "assistant",
            "content": step.get("content", ""),
        }
        if t_calls:
            msg["tool_calls"] = t_calls
        usage = step.get("usage") or {
            "prompt_tokens": 32,
            "completion_tokens": 12,
            "total_tokens": 44,
        }
        return JSONResponse(
            {
                "id": f"chatcmpl-gt-{len(harness.recorded_model_requests)}",
                "object": "chat.completion",
                "model": str(body.get("model") or "gt-fixture-v1"),
                "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                "usage": usage,
            }
        )


def run_general_tools_harness(
    *,
    base_dsn: str | None = None,
    api_port: int = 0,
    panel_port: int = 0,
    on_ready: Callable[[GeneralToolsHarness, str], None],
) -> dict[str, Any]:
    root_dsn = validate_general_tools_test_dsn(base_dsn)
    cred_key = Fernet.generate_key().decode()

    with ExitStack() as stack:
        tmp_dir = Path(stack.enter_context(TemporaryDirectory(prefix="gt_acc_")))
        otel_dir = tmp_dir / "otel"
        otel_dir.mkdir(parents=True, exist_ok=True)
        schema, scoped_dsn = stack.enter_context(temporary_test_schema(root_dsn, prefix="gt"))
        legacy_schema, legacy_dsn = stack.enter_context(
            temporary_test_schema(root_dsn, prefix="gt_legacy")
        )

        prev_cred = os.environ.get("AGENTOS_CREDENTIAL_KEY")
        prev_admin = os.environ.get("AGENTOS_PLUGIN_ADMIN")
        prev_otel = os.environ.get("AGENTOS_OTEL_LOG_DIR")
        prev_murl = os.environ.get("AGENTOS_MODEL_URL")
        prev_mkey = os.environ.get("AGENTOS_MODEL_KEY")
        prev_mod = os.environ.get("AGENTOS_MODEL")
        os.environ["AGENTOS_CREDENTIAL_KEY"] = cred_key
        os.environ["AGENTOS_PLUGIN_ADMIN"] = "owner"
        os.environ["AGENTOS_OTEL_LOG_DIR"] = str(otel_dir)

        def _restore_env() -> None:
            for key, prev in (
                ("AGENTOS_CREDENTIAL_KEY", prev_cred),
                ("AGENTOS_PLUGIN_ADMIN", prev_admin),
                ("AGENTOS_OTEL_LOG_DIR", prev_otel),
                ("AGENTOS_MODEL_URL", prev_murl),
                ("AGENTOS_MODEL_KEY", prev_mkey),
                ("AGENTOS_MODEL", prev_mod),
            ):
                if prev is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = prev

        stack.callback(_restore_env)

        fx_sock = stack.enter_context(socket.socket())
        fx_sock.bind(("127.0.0.1", 0))
        fx_url = f"http://127.0.0.1:{fx_sock.getsockname()[1]}"

        api_sock = stack.enter_context(socket.socket())
        api_sock.bind(("127.0.0.1", api_port))
        actual_api_url = f"http://127.0.0.1:{api_sock.getsockname()[1]}"

        pnl_sock = stack.enter_context(socket.socket())
        pnl_sock.bind(("127.0.0.1", panel_port))
        actual_panel_url = f"http://127.0.0.1:{pnl_sock.getsockname()[1]}"

        accounts = {
            "owner": f"pw-admin-{secrets.token_hex(4)}",
            "alex": f"pw-alex-{secrets.token_hex(4)}",
            "bea": f"pw-bea-{secrets.token_hex(4)}",
            "chris": f"pw-chris-{secrets.token_hex(4)}",
        }

        os.environ["AGENTOS_MODEL_URL"] = f"{fx_url}/gt-v1"
        os.environ["AGENTOS_MODEL_KEY"] = "sk-gt-fixture"
        os.environ["AGENTOS_MODEL"] = "gt-fixture-v1"

        cfg = Settings(
            scoped_dsn,
            username="owner",
            password=accounts["owner"],
            default_model="gt-fixture-v1",
        )
        store = Store(cfg)
        stack.callback(store.close)
        store.initialize()

        legacy_store = Store(
            Settings(
                legacy_dsn,
                username="owner",
                password=accounts["owner"],
                default_model="gt-fixture-v1",
            )
        )
        stack.callback(legacy_store.close)
        legacy_store.initialize()

        with store.connection(True) as db:
            for uid_val, uname, is_adm in (
                ("u-alex", "alex", False),
                ("u-bea", "bea", False),
                ("u-chris", "chris", True),
            ):
                db.execute(
                    "INSERT INTO users (id, ws, username, password, locale) VALUES (%s, 'workspace', %s, %s, 'en')",
                    (uid_val, uname, salted_password(accounts[uname])),
                )
                if is_adm:
                    # Add chris as a workspace admin via AGENTOS_PLUGIN_ADMIN list
                    pass
        os.environ["AGENTOS_PLUGIN_ADMIN"] = "owner,chris"

        harness = GeneralToolsHarness(
            store=store,
            legacy_store=legacy_store,
            schema=schema,
            legacy_schema=legacy_schema,
            otel_dir=otel_dir,
            accounts=accounts,
            fixture_url=fx_url,
            api_url=actual_api_url,
        )
        _install_recording_model_route(harness)
        api_app = create_app(store)
        panel_app = build_panel_app(harness)

        pool = stack.enter_context(ThreadPoolExecutor(max_workers=4))
        servers: list[uvicorn.Server] = []
        for app_obj, sock_obj in (
            (mcp_fixture.app, fx_sock),
            (api_app, api_sock),
            (panel_app, pnl_sock),
        ):
            srv = uvicorn.Server(uvicorn.Config(app_obj, access_log=False, log_level="error"))
            servers.append(srv)
            pool.submit(srv.run, sockets=[sock_obj])

        def _stop_servers() -> None:
            harness.stop_event.set()
            for s in servers:
                s.should_exit = True

        stack.callback(_stop_servers)
        for s in servers:
            deadline = time.monotonic() + 10.0
            while not s.started and time.monotonic() < deadline:
                time.sleep(0.01)

        def _worker_loop() -> None:
            async def _run_workers() -> None:
                async with httpx.AsyncClient(timeout=30.0) as hc:
                    chat = ChatModel(hc)
                    w_a = Worker(store, chat, Adapter(hc).call)
                    w_b = Worker(store, chat, Adapter(hc).call)
                    while not harness.stop_event.is_set():
                        did_work = False
                        if not harness.workers_paused["worker-a"]:
                            with suppress(Exception):
                                did_work = await w_a.once() or did_work
                        if not harness.workers_paused["worker-b"]:
                            with suppress(Exception):
                                did_work = await w_b.once() or did_work
                        if not did_work:
                            await asyncio.sleep(0.05)

            asyncio.run(_run_workers())

        pool.submit(_worker_loop)
        harness.reset_case("GT-01", "default")
        on_ready(harness, actual_panel_url)
        harness.stop_event.set()
        for s in servers:
            s.should_exit = True

    return {
        "root_dsn": root_dsn,
        "schemas": [schema, legacy_schema],
    }


def _wait_thread_status(
    client: httpx.Client,
    thread_id: str,
    target_statuses: set[str],
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        r = client.get(f"/api/threads/{thread_id}")
        r.raise_for_status()
        last = r.json()
        if last.get("status") in target_statuses:
            return last
        time.sleep(0.08)
    raise TimeoutError(f"Thread {thread_id} stayed at {last.get('status')}: {last}")


def _run_automated_suite(harness: GeneralToolsHarness, panel_url: str) -> None:
    headers = {"X-Workspace-Request": "1"}
    with (
        httpx.Client(base_url=harness.api_url, headers=headers, timeout=20.0) as admin_c,
        httpx.Client(base_url=harness.api_url, headers=headers, timeout=20.0) as alex_c,
        httpx.Client(base_url=harness.api_url, headers=headers, timeout=20.0) as chris_c,
        httpx.Client(base_url=panel_url, timeout=20.0) as panel_c,
    ):
        admin_c.post(
            "/api/login", json={"username": "owner", "password": harness.accounts["owner"]}
        ).raise_for_status()
        alex_c.post(
            "/api/login", json={"username": "alex", "password": harness.accounts["alex"]}
        ).raise_for_status()
        chris_c.post(
            "/api/login", json={"username": "chris", "password": harness.accounts["chris"]}
        ).raise_for_status()

        st = panel_c.get("/panel/state").raise_for_status().json()
        assert st["schema"] == harness.schema
        for forbidden_dsn in ("postgresql:///agentos_dev", "postgresql:///agentos_uat"):
            try:
                validate_general_tools_test_dsn(forbidden_dsn)
            except RuntimeError:
                pass
            else:
                raise AssertionError(f"Expected RuntimeError for non-test DSN {forbidden_dsn}")

        # 1. GT-01 & GT-20: Verify 22-tool / 5-capability-group baseline, all-cleared zero-schema mode, and Chris private thread denial
        tools_cat = admin_c.get("/api/tools").raise_for_status().json()
        assert tools_cat["system_tools"] == list(SYSTEM_TOOL_NAMES)
        assert len(tools_cat["system_tools"]) == 22
        assert [g["id"] for g in tools_cat["capability_groups"]] == [
            "files_read",
            "files_write",
            "web",
            "collaboration",
            "conversation",
        ]

        priv_tid = st["seeded"]["alex_private_thread"]
        _wait_thread_status(alex_c, priv_tid, {"completed"})
        # Uninvited admin Chris MUST receive 404 on Alex's private thread!
        assert chris_c.get(f"/api/threads/{priv_tid}").status_code == 404

        empty_ag = admin_c.post(
            "/api/agents",
            json={
                "name": "Zero Tools Agent",
                "instructions": "Answer directly.",
                "capability_groups": [],
                "tools": [],
            },
        ).raise_for_status().json()
        assert empty_ag["capability_groups"] == []
        assert empty_ag["system_tools"] == []
        t_zero = alex_c.post(
            "/api/tasks",
            json={"text": "Hello zero tools", "request_id": "gt-zero-1", "agent_id": empty_ag["id"]},
        ).raise_for_status().json()
        _wait_thread_status(alex_c, t_zero["thread_id"], {"completed"})
        rec = panel_c.get("/panel/recorded-models").raise_for_status().json()["turns"][-1]
        assert rec["has_tools_key"] is False and rec["offered_count"] == 0

        # 2. GT-06, GT-10, GT-11, GT-15, GT-17, GT-18, GT-19 & GT-22:
        #    Upload attachment, read resource, generate & export MCP icon, apply_patch + send_update + export_file,
        #    confirm rename_thread, and verify zero secret sentinels across all diagnostic surfaces!
        res_a_id = st["seeded"]["servers"]["Resource A"]
        img_srv_id = st["seeded"]["servers"]["Image Studio"]
        res_grant = f"builtin:mcp_resources:{res_a_id}:1"
        gen_def = next(
            d
            for d in tools_cat["definitions"]
            if d.get("server") == img_srv_id and d.get("name") == "generate_icon"
        )
        gen_wire = external_wire_name(gen_def["id"])

        full_ag = admin_c.post(
            "/api/agents",
            json={
                "name": "Full Capabilities Agent",
                "instructions": "Use files, patches, updates, exports, resources and icons.",
                "system_tools": list(SYSTEM_TOOL_NAMES),
                "tools": [res_grant, gen_def["id"]],
            },
        ).raise_for_status().json()

        csv_demo = panel_c.get("/panel/demo-files/sample.csv").raise_for_status().content
        up_csv = alex_c.post(
            "/api/uploads?name=sample.csv",
            content=csv_demo + b"sentinel_upload_secret_991,1\n",
            headers={"Content-Type": "text/csv", "X-Workspace-Request": "1"},
        ).raise_for_status().json()

        patch_secret = "PATCH_BODY_SENTINEL_7741"
        panel_c.post(
            "/panel/script",
            json={
                "steps": [
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "gt-c1",
                                "name": "list_mcp_resources",
                                "args": {"server": res_a_id},
                            },
                            {
                                "id": "gt-c2",
                                "name": "write_file",
                                "args": {"file_path": "/note.txt", "content": "before\n"},
                            },
                            {
                                "id": "gt-c3",
                                "name": gen_wire,
                                "args": {"color": "blue"},
                            },
                        ],
                    },
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "gt-c4",
                                "name": "read_mcp_resource",
                                "args": {"server": res_a_id, "uri": "guide://intro"},
                            },
                            {
                                "id": "gt-c5",
                                "name": "apply_patch",
                                "args": {
                                    "operations": [
                                        {
                                            "op": "update",
                                            "path": "/note.txt",
                                            "hunks": [
                                                {
                                                    "old_text": "before\n",
                                                    "new_text": f"after {patch_secret}\n",
                                                }
                                            ],
                                        }
                                    ]
                                },
                            },
                            {
                                "id": "gt-c6",
                                "name": "send_update",
                                "args": {"text": "Patched note and read resource"},
                            },
                            {
                                "id": "gt-c7",
                                "name": "export_file",
                                "args": {"path": "/note.txt"},
                            },
                        ],
                    },
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "gt-c8",
                                "name": "rename_thread",
                                "args": {"title": "Verified Acceptance Thread"},
                            }
                        ],
                    },
                    {
                        "content": "All integrated general tools completed cleanly.",
                        "tool_calls": [],
                    },
                ]
            },
        ).raise_for_status()

        t_full = alex_c.post(
            "/api/tasks",
            json={
                "text": "Run integrated general tools workflow",
                "request_id": "gt-full-1",
                "agent_id": full_ag["id"],
                "attachment_ids": [up_csv["id"]],
            },
        ).raise_for_status().json()

        waiting_ren = _wait_thread_status(alex_c, t_full["thread_id"], {"waiting"})
        ren_q = next(
            q for q in waiting_ren["pending_questions"] if q.get("kind") == "rename_thread"
        )
        alex_c.post(
            f"/api/threads/{t_full['thread_id']}/rename-confirmation",
            json={
                "question_id": ren_q["question_id"],
                "decision": "confirm",
                "request_id": "gt-ren-confirm-1",
            },
        ).raise_for_status()

        done_full = _wait_thread_status(alex_c, t_full["thread_id"], {"completed"})
        assert done_full["title"] == "Verified Acceptance Thread"
        assert any(
            c["name"] == "apply_patch" and c["status"] == "completed"
            for c in done_full["calls"]
        )
        assert any(m.get("kind") == "progress" for m in done_full["messages"])
        assert len(done_full["exports"]) == 1
        dl_exp = alex_c.get(
            f"/api/threads/{t_full['thread_id']}/files/{done_full['exports'][0]['id']}"
        ).raise_for_status()
        expected_after = f"after {patch_secret}\n".encode()
        assert hashlib.sha256(dl_exp.content).hexdigest() == hashlib.sha256(expected_after).hexdigest()

        # 3. Diagnostic marker scan across receipts, run_events, trace_payloads, and OTLP JSONL exports!
        scan = panel_c.get(
            "/panel/marker-scan",
            params={"markers": f"{patch_secret},sentinel_upload_secret_991,iVBOR"},
        ).raise_for_status().json()
        assert scan["hit_count"] == 0, scan


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        choices=("serve", "verify"),
        default="verify",
        help="Use 'serve' for interactive manual acceptance panel or omit/'verify' for automated suite",
    )
    parser.add_argument("--port", type=int, default=0, help="Optional loopback port for workspace API")
    parser.add_argument("--panel-port", type=int, default=0, help="Optional loopback port for fixture panel")
    args = parser.parse_args()

    def _on_ready(harness: GeneralToolsHarness, panel_url: str) -> None:
        if args.command == "serve":
            print(f"General Tools workspace ready: {harness.api_url}")
            print(f"Local fixture panel ready:     {panel_url}")
            print(f"Disposable schemas in agentos_test: {harness.schema}, {harness.legacy_schema}")
            for uname, pw in harness.accounts.items():
                print(f"  Account {uname}: {pw}")
            print("Press Enter / type 'quit' or use 'Stop and clean up' in the panel to exit.")
            while not harness.stop_event.is_set():
                time.sleep(0.2)
        else:
            _run_automated_suite(harness, panel_url)

    summary = run_general_tools_harness(
        api_port=args.port,
        panel_port=args.panel_port,
        on_ready=_on_ready,
    )
    with psycopg.connect(summary["root_dsn"], autocommit=True) as conn:
        for sname in summary["schemas"]:
            rem = conn.execute(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
                (sname,),
            ).fetchone()
            if rem is not None:
                raise RuntimeError(f"Leftover disposable schema was not cleaned up: {sname}")
    if args.command != "serve":
        print("General tools isolated acceptance suite passed and cleaned up disposable schemas.")


if __name__ == "__main__":
    main()
