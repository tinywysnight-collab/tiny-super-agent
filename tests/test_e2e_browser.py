"""Deterministic 8-domain full-stack browser E2E smoke suite.

Exercises real Chrome (Playwright) -> Uvicorn FastAPI -> PostgreSQL `agentos_test`
disposable schema -> live stateless Worker -> loopback `tests.protocol_stub` & `tests/mcp_fixture`.
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import mcp_fixture
import pytest
import uvicorn
from conftest import launch_module_playwright_browser, managed_browser_test_contexts
from cryptography.fernet import Fernet
from playwright.sync_api import Page, expect
from protocol_stub import ProtocolStub, create_stub_app

from agentos.api import create_app
from agentos.runtime import Adapter, ChatModel, Worker, WorkerHeartbeatDaemon
from agentos.sandbox_projects import ProfileInput, profile_change
from agentos.store import Settings, Store

pytestmark = [pytest.mark.e2e, pytest.mark.smoke]


@dataclass
class FullStackEnv:
    base_url: str
    stub_url: str
    mcp_url: str
    store: Store
    stub: ProtocolStub
    artifacts_dir: Path | None


@contextmanager
def _ephemeral_uvicorn(asgi_app: Any) -> Iterator[str]:
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(asgi_app, access_log=False, log_level="error"))
        running = pool.submit(server.run, sockets=[listener])
        try:
            while not server.started:
                if running.done():
                    running.result()
                time.sleep(0.01)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            running.result(timeout=10)


@contextmanager
def _background_worker(store: Store) -> Iterator[None]:
    ready = threading.Event()
    holder: dict[str, Any] = {}

    def _runner() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stop_ev = asyncio.Event()
        holder["loop"] = loop
        holder["stop"] = stop_ev

        async def _main() -> None:
            hb = WorkerHeartbeatDaemon(
                store,
                worker_id="",
                instance="",
                managed=False,
                watchdog_mode="enforce",
                interval_seconds=5,
            )
            async with httpx.AsyncClient(timeout=15.0) as http:
                adapter = Adapter(http, None)
                worker = Worker(store, ChatModel(http), adapter.call)
                hb_task = asyncio.create_task(hb.serve(stop_ev))
                ready.set()
                try:
                    while not stop_ev.is_set():
                        if await worker.once(None, heartbeat=hb):
                            continue
                        with suppress(TimeoutError):
                            await asyncio.wait_for(stop_ev.wait(), timeout=0.04)
                finally:
                    stop_ev.set()
                    hb_task.cancel()
                    with suppress(asyncio.CancelledError, Exception):
                        await hb_task

        try:
            loop.run_until_complete(_main())
        finally:
            loop.close()

    thread = threading.Thread(target=_runner, name="e2e-worker", daemon=True)
    thread.start()
    ready.wait(timeout=5.0)
    try:
        yield
    finally:
        loop = holder.get("loop")
        stop_ev = holder.get("stop")
        if loop is not None and stop_ev is not None and not loop.is_closed():
            loop.call_soon_threadsafe(stop_ev.set)
        thread.join(timeout=5.0)


@pytest.fixture(scope="module")
def _module_browser(pytestconfig: pytest.Config) -> Iterator[Any]:
    with launch_module_playwright_browser(pytestconfig) as shared_browser:
        yield shared_browser


@pytest.fixture
def browser(_module_browser: Any, request: pytest.FixtureRequest) -> Iterator[Any]:
    with managed_browser_test_contexts(_module_browser, request):
        yield _module_browser


@pytest.fixture
def stack_env(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Iterator[FullStackEnv]:
    with ExitStack() as es:
        stub = ProtocolStub()
        stub_url = es.enter_context(_ephemeral_uvicorn(create_stub_app(stub)))
        mcp_fixture.reset()
        mcp_url = es.enter_context(_ephemeral_uvicorn(mcp_fixture.app))

        cred_key = Fernet.generate_key().decode()
        monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", cred_key)
        monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
        monkeypatch.setenv("AGENTOS_MODEL_URL", f"{stub_url}/openai/v1")
        monkeypatch.setenv("AGENTOS_MODEL", "gpt-5.4")
        monkeypatch.setenv("AGENTOS_MODEL_KEY", "e2e-local-stub")
        monkeypatch.setenv("AGENTOS_METRICS_TOKEN", "e2e-metrics-secret")
        monkeypatch.setenv("AGENTOS_SANDBOX_ENABLED", "1")
        monkeypatch.setenv("AGENTOS_SANDBOX_IMAGE", "fixture@sha256:" + "a" * 64)
        monkeypatch.setenv("AGENTOS_SANDBOX_CACHE_IP", "10.96.1.2")
        monkeypatch.setenv("AGENTOS_SANDBOX_CERT_SHA256", "b" * 64)
        monkeypatch.setenv("AGENTOS_SANDBOX_HTTPS_PROXY", "http://proxy.invalid:3128")
        monkeypatch.delenv("AGENTOS_DEPLOYMENT_MODE", raising=False)

        store = Store(
            Settings(
                database=pg_dsn,
                password="test-only",
                default_model="gpt-5.4",
            )
        )
        store.initialize()
        base_url = es.enter_context(_ephemeral_uvicorn(create_app(store)))
        es.enter_context(_background_worker(store))

        raw_dir = str(
            request.config.getoption("--qa-artifacts-dir")
            or ""
        )
        artifacts_dir = Path(raw_dir).resolve() if raw_dir else None
        if artifacts_dir is not None:
            artifacts_dir.mkdir(parents=True, exist_ok=True)
        yield FullStackEnv(
            base_url=base_url,
            stub_url=stub_url,
            mcp_url=mcp_url,
            store=store,
            stub=stub,
            artifacts_dir=artifacts_dir,
        )


def _login(page: Page, destination: str = "router", username: str = "owner") -> None:
    page.goto(f"/#{destination}")
    page.locator("[name=username]").fill(username)
    page.locator("[name=password]").fill("test-only")
    page.locator("#login-submit").click()
    expect(page.locator("#logout")).to_be_attached()


def _capture(page: Page, env: FullStackEnv, request: pytest.FixtureRequest, label: str) -> None:
    if env.artifacts_dir is None:
        return
    shot = env.artifacts_dir / f"{label}.png"
    page.screenshot(path=str(shot), full_page=False)
    if shot.exists():
        request.node.user_properties.append(("screenshot", shot.name))


@pytest.mark.workspace
def test_e2e_workspace_auth_sharing_and_bilingual_roundtrip(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    stack_env.store.add_member("teammate", "test-only")
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "text": "WORKSPACE-E2E-OK: shared session ready.",
        }
    )

    owner_page = browser.new_page(base_url=stack_env.base_url)
    _login(owner_page, "agent/general", "owner")
    owner_page.locator("#start-agent").click()
    owner_page.locator("#composer").fill("Verify workspace live worker roundtrip")
    owner_page.locator("#send").click()
    expect(owner_page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=15_000
    )
    expect(owner_page.locator("#messages")).to_contain_text("WORKSPACE-E2E-OK")
    thread_hash = owner_page.url.split("#", 1)[1]

    owner_page.locator("#invite-thread").click()
    owner_page.locator("#invite-member [name=username]").fill("teammate")
    owner_page.locator("#invite-member [name=username]").press("Enter")
    expect(owner_page.locator("#invite-dialog")).to_be_hidden()

    mate_page = browser.new_context(base_url=stack_env.base_url).new_page()
    _login(mate_page, thread_hash, "teammate")
    expect(mate_page.locator("#messages")).to_contain_text("WORKSPACE-E2E-OK")
    mate_page.locator("#composer").fill("保留未发送草稿")
    mate_page.locator("#account-toggle").click()
    mate_page.locator("#locale").select_option("zh-CN")
    expect(mate_page.locator("#composer")).to_have_value("保留未发送草稿")
    _capture(mate_page, stack_env, request, "e2e_01_workspace_shared_zh")


@pytest.mark.models
def test_e2e_models_gemini_protocol_and_image_generation(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "models", "owner")

    # Create Gemini chat connection and Gemini image connection via authenticated browser session
    chat_conn = page.request.post(
        f"{stack_env.base_url}/api/model-connections",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "Gemini Chat Stub",
            "protocol": "gemini",
            "kind": "chat",
            "base_url": f"{stack_env.stub_url}/gemini",
            "model": "gemini-2.5-pro",
            "api_key": "gem-e2e-chat-key",
            "input_media": ["image"],
        },
    )
    assert chat_conn.ok, chat_conn.text()
    img_conn = page.request.post(
        f"{stack_env.base_url}/api/model-connections",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "Nano Banana Stub",
            "protocol": "gemini",
            "kind": "image",
            "base_url": f"{stack_env.stub_url}/gemini-img",
            "model": "gemini-2.5-flash-image",
            "api_key": "gem-e2e-img-key",
            "input_media": ["image"],
        },
    )
    assert img_conn.ok, img_conn.text()

    page.reload()
    expect(page.locator("details.model-card > summary").filter(has_text="Nano Banana Stub")).to_be_visible()

    agent_resp = page.request.post(
        f"{stack_env.base_url}/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "Visual Designer E2E",
            "instructions": "Generate and export requested images.",
            "model_connection": chat_conn.json()["id"],
            "image_model_connection": img_conn.json()["id"],
            "max_image_calls": 4,
            "capability_groups": ["files_read", "files_write", "conversation"],
        },
    )
    assert agent_resp.ok, agent_resp.text()
    agent_id = agent_resp.json()["id"]

    stack_env.stub.add_fault(
        {
            "prefix": "/gemini-img",
            "kind": "gemini_image",
            "image_preset": "1K",
            "count": 1,
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/gemini",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {
                    "id": "gcall_img_1",
                    "name": "generate_image",
                    "args": {"prompt": "Minimal geometric architecture poster", "aspect_ratio": "1:1"},
                }
            ],
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/gemini",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {
                    "id": "gcall_exp_1",
                    "name": "export_file",
                    "args": {"path": "__LAST_GENERATED_PATH__"},
                }
            ],
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/gemini",
            "kind": "response",
            "count": 1,
            "text": "MODELS-E2E-OK: Generated and exported PNG via Gemini.",
        }
    )

    page.goto(f"/#agent/{agent_id}")
    page.locator("#start-agent").click()
    expect(page.locator("#composer")).to_contain_text("@")
    page.locator("#composer").press_sequentially("Create and export poster")
    page.locator("#send").click()
    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=20_000
    )
    expect(page.locator("#messages")).to_contain_text("MODELS-E2E-OK")
    expect(page.locator("[data-zoom-export]")).to_be_visible()
    page.locator("[data-zoom-export]").first.click()
    expect(page.locator("#image-zoom-dialog")).to_be_visible()
    _capture(page, stack_env, request, "e2e_02_models_gemini_image")


@pytest.mark.tools
def test_e2e_tools_capability_groups_patch_and_file_export(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "new", "owner")

    page.locator("#definition [name=name]").fill("File Patcher E2E")
    page.locator("#definition [name=instructions]").fill("Patch and export Markdown deliverables.")
    web_box = page.locator('#definition input[name="capability_groups"][value="web"]')
    if web_box.is_checked():
        web_box.uncheck()
    page.locator("#save-agent").click()
    expect(page.locator("#start-agent")).to_be_visible()

    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {
                    "id": "call_patch_1",
                    "name": "apply_patch",
                    "args": {
                        "operations": [
                            {
                                "op": "add",
                                "path": "/qa-summary.md",
                                "content": "# QA Deliverable\n\nStatus: verified\n",
                            }
                        ]
                    },
                }
            ],
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {
                    "id": "call_exp_md",
                    "name": "export_file",
                    "args": {"path": "/qa-summary.md"},
                }
            ],
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "text": "TOOLS-E2E-OK: Patched and exported qa-summary.md.",
        }
    )

    page.locator("#start-agent").click()
    expect(page.locator("#composer")).to_contain_text("@")
    page.locator("#composer").press_sequentially("Create and export qa-summary.md")
    page.locator("#send").click()
    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=15_000
    )
    expect(page.locator("#messages")).to_contain_text("TOOLS-E2E-OK")
    expect(page.locator("body")).to_contain_text("qa-summary.md")
    _capture(page, stack_env, request, "e2e_03_tools_patch_export")


@pytest.mark.multi_agent
def test_e2e_multi_agent_war_room_parallel_mentions(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "router", "owner")

    arch = page.request.post(
        f"{stack_env.base_url}/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={"name": "Architect", "instructions": "Design APIs."},
    ).json()
    sec = page.request.post(
        f"{stack_env.base_url}/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={"name": "Security Reviewer", "instructions": "Audit auth boundaries."},
    ).json()

    created = page.request.post(
        f"{stack_env.base_url}/api/tasks",
        headers={"X-Workspace-Request": "1"},
        data={
            "text": "@architect @security-reviewer Review token fencing",
            "agent_ids": [arch["id"], sec["id"]],
            "request_id": "e2e-mat-1",
        },
    )
    assert created.ok, created.text()
    tid = created.json()["thread_id"]

    page.goto(f"/#thread/{tid}")
    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=20_000
    )
    expect(page.locator("#messages")).to_contain_text("Architect")
    expect(page.locator("#messages")).to_contain_text("Security Reviewer")
    _capture(page, stack_env, request, "e2e_04_multi_agent_war_room")


@pytest.mark.mcp_channels
def test_e2e_mcp_discovery_and_live_tool_call(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "connections", "owner")

    page.get_by_role("button", name="Add server").click()
    page.locator("#register-mcp [name=name]").fill("Loopback PR Catalog")
    page.locator("#register-mcp [name=url]").fill(f"{stack_env.mcp_url}/anonymous")
    page.locator("#register-mcp [name=auth]").select_option("anonymous")
    with page.expect_response(
        lambda r: "/api/mcp/servers" in r.url and r.request.method == "POST"
    ) as reg_resp:
        page.locator("#register-mcp button[type=submit]").click()
    assert reg_resp.value.ok, reg_resp.value.text()

    page.locator("[data-mcp-action=refresh]").first.click()
    expect(page.locator("[data-discovery-status]").first).to_contain_text("added", timeout=15_000)

    tools_resp = page.request.get(f"{stack_env.base_url}/api/tools").json()
    read_pr_tool = next(t for t in tools_resp["definitions"] if t.get("name") == "read_pr")
    write_pr_tool = next(t for t in tools_resp["definitions"] if t.get("name") == "post_comment")

    # Verify external-write approval advisory in #new (EVR-04): read-only tool stays quiet, write tool warns & 1-click switches
    page.goto("/#new")
    expect(page.locator("[data-approval-write-warning]")).to_be_hidden()
    page.locator('#definition [name="name"]').fill("Draft Write Advisory Check")
    page.locator('#definition [name="instructions"]').fill("Unsaved advisory check instructions.")
    page.locator(f'#definition input[name="tools"][value="{read_pr_tool["id"]}"]').check()
    expect(page.locator("[data-approval-write-warning]")).to_be_hidden()
    page.locator(f'#definition input[name="tools"][value="{write_pr_tool["id"]}"]').check()
    expect(page.locator("[data-approval-write-warning]")).to_be_visible()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("[data-approval-write-warning]")).to_contain_text("外部写能力")
    expect(page.locator('#definition [name="name"]')).to_have_value("Draft Write Advisory Check")
    page.locator("[data-apply-external-writes-approval]").click()
    expect(page.locator('#definition [name="approval_policy"]')).to_have_value("external_writes")
    expect(page.locator("[data-approval-write-warning]")).to_be_hidden()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")

    pr_agent = page.request.post(
        f"{stack_env.base_url}/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "PR Inspector E2E",
            "instructions": "Read pull requests from MCP.",
            "capability_groups": ["conversation"],
            "tools": [read_pr_tool["id"]],
        },
    )
    assert pr_agent.ok, pr_agent.text()

    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {
                    "id": "call_mcp_pr",
                    "name": read_pr_tool["id"],
                    "args": {"repo": "demo/billing", "number": 17},
                }
            ],
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "text": "MCP-E2E-OK: Read demo/billing PR #17 (Fix checkout totals).",
        }
    )

    page.goto(f"/#agent/{pr_agent.json()['id']}")
    page.locator("#start-agent").click()
    expect(page.locator("#composer")).to_contain_text("@")
    page.locator("#composer").press_sequentially("Inspect demo/billing PR 17")
    page.locator("#send").click()
    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=15_000
    )
    expect(page.locator("#messages")).to_contain_text("Fix checkout totals")
    _capture(page, stack_env, request, "e2e_05_mcp_channels_pr_read")


@pytest.mark.sandbox
def test_e2e_sandbox_single_switch_grant_and_shared_confirmation(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    admin = {"id": "owner", "ws": "workspace", "username": "owner"}
    with stack_env.store.connection(True) as db:
        prof = profile_change(db, admin, ProfileInput(expected_revision=0, network="packages"))

    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "new", "owner")

    # Verify single-switch sandbox toggle and files_write dependency gate in Agent editor
    expect(page.locator("#sb-grant-toggle")).to_be_visible()
    fw = page.locator('input[name="capability_groups"][value="files_write"]')
    fw.uncheck()
    expect(page.locator("#sb-grant-toggle")).to_be_disabled()
    fw.check()
    expect(page.locator("#sb-grant-toggle")).to_be_enabled()

    dev = page.request.post(
        f"{stack_env.base_url}/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "Sandbox Dev",
            "instructions": "Build artifacts.",
            "sandbox_profile": prof["id"],
        },
    ).json()
    tester = page.request.post(
        f"{stack_env.base_url}/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "Sandbox Tester",
            "instructions": "Verify artifacts.",
            "sandbox_profile": prof["id"],
        },
    ).json()

    page.goto("/#router")
    composer = page.locator("#composer")
    composer.click()
    composer.press_sequentially(" @sandbox")
    page.locator(f'#suggestions [data-mention="{dev["id"]}"]').click()
    composer.press_sequentially(" @sandbox")
    page.locator(f'#suggestions [data-mention="{tester["id"]}"]').click()
    composer.press_sequentially(" Run project checks")
    expect(page.locator("#sb-picker")).to_contain_text("Dedicated sandbox")
    page.locator("[data-sb-toggle-settings]").click()
    boxes = page.locator("#sb-picker [data-sb-agent]")
    boxes.first.select_option("shared")
    boxes.nth(1).select_option("shared")
    page.locator("#send").click()
    expect(page.locator("[data-sb-confirm-box]")).to_be_visible()
    _capture(page, stack_env, request, "e2e_06_sandbox_controls")


@pytest.mark.observability
def test_e2e_observability_live_worker_traces_and_metrics(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "thinking": "Checking offline Asia/Shanghai clock before answering.",
            "tool_calls": [
                {
                    "id": "call_clock_1",
                    "name": "current_time",
                    "args": {"zone": "Asia/Shanghai"},
                }
            ],
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "text": "OBS-E2E-OK: Verified Shanghai local clock and recorded spans.",
        }
    )

    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "agent/general", "owner")
    page.locator("#start-agent").click()
    page.locator("#composer").fill("Check Shanghai clock for observability smoke")
    page.locator("#send").click()
    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=15_000
    )

    page.goto("/#observability")
    expect(page.locator("body")).to_contain_text("enforce", timeout=10_000)
    obs_json = page.request.get(f"{stack_env.base_url}/api/observability").json()
    assert len(obs_json["workers"]) >= 1
    traces_json = page.request.get(f"{stack_env.base_url}/api/observability/traces").json()
    assert len(traces_json["items"]) >= 1
    metrics_resp = page.request.get(
        f"{stack_env.base_url}/metrics",
        headers={"Authorization": "Bearer e2e-metrics-secret"},
    )
    assert metrics_resp.status == 200
    assert "agentos_workers" in metrics_resp.text()
    _capture(page, stack_env, request, "e2e_07_observability_dashboard")


@pytest.mark.k8s
def test_e2e_k8s_health_probes_and_static_asset_fingerprints(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    anon_ctx = browser.new_context(base_url=stack_env.base_url)
    page = anon_ctx.new_page()

    live_resp = page.request.get(f"{stack_env.base_url}/health/live")
    ready_resp = page.request.get(f"{stack_env.base_url}/health/ready")
    me_resp = page.request.get(f"{stack_env.base_url}/api/me")
    assert live_resp.status == 200 and live_resp.json()["status"] == "ok"
    assert ready_resp.status == 200 and ready_resp.json()["status"] == "ok"
    assert me_resp.status == 401

    page.goto("/")
    expect(page.locator("#login [name=username]")).to_be_visible()
    css_href = page.locator('link[rel="stylesheet"]').first.get_attribute("href")
    assert css_href is not None and re.search(r"\?v=[0-9a-f]{12}$", css_href)
    asset_resp = page.request.get(f"{stack_env.base_url}{css_href}")
    assert asset_resp.status == 200
    assert "text/css" in (asset_resp.headers.get("content-type") or "")
    _capture(page, stack_env, request, "e2e_08_k8s_probes_and_assets")


@pytest.mark.tools
def test_e2e_hitl_tool_approval_and_plan_mode(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    # Turn 1 (Plan mode): model returns read-only rollout plan prose
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "text": "PLAN-E2E-OK:\n1. Write /shared/plan_out.md\n2. Confirm file contents.",
        }
    )
    # Turn 2 (Act mode after Approve & Execute Plan): model proposes write_file, gated by sandbox_and_writes
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {
                    "id": "call_e2e_hitl_wf",
                    "name": "write_file",
                    "args": {
                        "file_path": "/shared/plan_out.md",
                        "content": "unreviewed-v1",
                    },
                }
            ],
        }
    )
    # Turn 3 (Resumed after reviewer JSON edit): model reads /shared/plan_out.md to confirm edited content
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {
                    "id": "call_e2e_hitl_rf",
                    "name": "read_file",
                    "args": {"file_path": "/shared/plan_out.md"},
                }
            ],
        }
    )
    # Turn 4: final answer confirming completion
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "text": "HITL-E2E-DONE: Executed approved & edited write_file cleanly.",
        }
    )

    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "new", "owner")
    page.locator('#definition [name="name"]').fill("Guarded Planner")
    page.locator('#definition [name="instructions"]').fill("Plan first, then write carefully.")
    page.locator('#definition [name="approval_policy"]').select_option("sandbox_and_writes")
    page.locator("#save-agent").click()

    expect(page.locator("[data-agent-approval-policy]")).to_contain_text(
        "Approve sandbox, file & external writes"
    )
    page.locator("#start-agent").click()
    expect(page.locator("#composer")).to_contain_text("@")
    page.locator("#turn-execution-mode").select_option("plan")
    page.locator("#composer").evaluate(
        "el => { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }"
    )
    page.locator("#composer").press_sequentially("Draft a plan for /shared/plan_out.md")
    page.locator("#send").click()

    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=15_000
    )
    expect(page.locator("[data-plan-badge]")).to_be_visible()
    expect(page.locator("[data-approve-plan]")).to_contain_text("Approve & Execute Plan")

    # Switch to zh-CN and verify localized Plan approval button
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("[data-approve-plan]")).to_contain_text("批准并执行计划")

    # Click Approve & Execute Plan -> pauses on HITL tool_approval card
    page.locator("[data-approve-plan]").click()
    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "waiting", timeout=15_000
    )
    ta_form = page.locator("[data-tool-approval-form]")
    expect(ta_form).to_be_visible()
    expect(ta_form).to_contain_text("待人工审批工具调用")

    # Select Edit arguments, edit JSON, and verify draft survives locale switch back to English!
    ta_form.locator('input[data-ta-choice="0"][value="edit"]').check()
    ta_args = ta_form.locator('textarea[data-ta-args="0"]')
    expect(ta_args).to_be_visible()
    ta_args.fill('{"file_path": "/shared/plan_out.md", "content": "reviewer-edited-v2"}')

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    expect(page.locator('textarea[data-ta-args="0"]')).to_have_value(
        '{"file_path": "/shared/plan_out.md", "content": "reviewer-edited-v2"}'
    )
    page.locator(".tool-approval-submit").click()

    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed", timeout=15_000
    )
    expect(page.locator("#messages")).to_contain_text("HITL-E2E-DONE")
    thread_id = page.url.split("#thread/", 1)[1].split("?", 1)[0]
    detail_json = page.request.get(f"{stack_env.base_url}/api/threads/{thread_id}").json()
    assert [c["name"] for c in detail_json["calls"]] == ["write_file", "read_file"]
    assert "reviewer-edited-v2" in json.dumps(stack_env.stub.requests[-1])
    _capture(page, stack_env, request, "e2e_09_hitl_and_plan_mode")


@pytest.mark.observability
def test_e2e_model_error_diagnostics_in_trace_and_failed_turn_shortcut(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    # Turn 1: Attempt 1 fails HTTP 400 rejecting reasoning_effort -> auto-downgrades & calls current_time
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "http_error",
            "count": 1,
            "status": 400,
            "headers": {"x-request-id": "req_e2e_dg_01"},
            "body": {
                "error": {
                    "type": "invalid_request_error",
                    "code": "unsupported_parameter",
                    "message": "Unknown parameter: 'reasoning_effort' is not supported.",
                }
            },
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "response",
            "count": 1,
            "tool_calls": [
                {"id": "call_e2e_med_ct", "name": "current_time", "args": {"zone": "UTC"}}
            ],
        }
    )
    # Turn 2: Attempt 1 fails HTTP 503 (with leaked gateway host & ?api_key= query string) -> retries -> Attempt 2 fails HTTP 400
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "http_error",
            "count": 1,
            "status": 503,
            "headers": {"x-request-id": "req_e2e_503_02"},
            "body": {
                "error": {
                    "type": "server_error",
                    "code": "service_unavailable",
                    "message": (
                        f"Upstream overloaded at {stack_env.stub_url}/openai/v1/chat/completions"
                        "?api_key=AIzaSyE2ELeakSecretKey1234567890"
                    ),
                }
            },
        }
    )
    stack_env.stub.add_fault(
        {
            "prefix": "/openai/v1",
            "kind": "http_error",
            "count": 1,
            "status": 400,
            "headers": {"x-request-id": "req_e2e_400_03"},
            "body": {
                "error": {
                    "type": "invalid_request_error",
                    "code": "context_length_exceeded",
                    "message": (
                        f"Maximum context length is 128000 tokens on {stack_env.stub_url}/openai/v1. "
                        'Request body: {"messages":[{"role":"user","content":"CONFIDENTIAL_E2E_ECHO"}]}'
                    ),
                    "param": "messages",
                }
            },
        }
    )

    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "new", "owner")
    page.locator('#definition [name="name"]').fill("Trace Diag Agent")
    page.locator('#definition [name="instructions"]').fill("Check clock and summarize.")
    page.locator("#definition details.panel > summary").first.click()
    page.locator('#definition [name="reasoning_enabled"]').check()
    page.locator("#save-agent").click()

    page.locator("#start-agent").click()
    expect(page.locator("#composer")).to_contain_text("@")
    page.locator("#composer").evaluate(
        "el => { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }"
    )
    page.locator("#composer").press_sequentially("Trigger diagnostic trace journey")
    page.locator("#send").click()

    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "failed", timeout=15_000
    )
    # Main chat bubble stays concise and offers one-click jump to failed span
    expect(page.locator("#messages")).not_to_contain_text("context_length_exceeded")
    jump_btn = page.locator("[data-open-failed-trace]")
    expect(jump_btn).to_be_visible()
    expect(jump_btn).to_contain_text("View error details in Trace")
    jump_btn.click()

    inspector = page.locator("#turn-trace-inspector")
    expect(inspector).to_have_attribute("open", "")
    err_card = inspector.locator(".trace-span-row[data-span-op='chat'] [data-error-diagnostic]")
    expect(err_card).to_be_visible()
    expect(err_card).to_contain_text("400")
    expect(err_card).to_contain_text("context_length_exceeded")
    expect(err_card).to_contain_text("req_e2e_400_03")
    expect(err_card).to_contain_text("Maximum context length is 128000 tokens on [endpoint]")

    rec_timeline = inspector.locator(
        ".trace-span-row[data-span-op='chat'][data-span-id] [data-recovery-timeline]"
    ).last
    expect(rec_timeline).to_be_visible()
    expect(rec_timeline).to_contain_text("HTTP 503")
    expect(rec_timeline).to_contain_text("service_unavailable")

    # Step report shows Step 1 downgrade chip and Step 2 HTTP 400 · context_length_exceeded jump chip
    step_table = inspector.locator(".step-report")
    expect(step_table.locator('[data-step-row="1"] [data-step-downgrade="1"]')).to_contain_text(
        "Downgraded ×1"
    )
    expect(step_table.locator('[data-step-row="2"] [data-jump-span]')).to_contain_text(
        "HTTP 400 · context_length_exceeded"
    )
    # Click Step 1 jump button -> expands Step 1 recovery timeline showing reasoning downgrade
    step_table.locator('[data-step-row="1"] [data-jump-span]').click()
    step1_timeline = inspector.locator(".trace-span-row[data-span-op='chat'] [data-recovery-timeline]").first
    expect(step1_timeline).to_be_visible()
    expect(step1_timeline).to_contain_text("Auto-downgraded reasoning and retried")

    # Verify zero leaks of gateway host, query key, or echoed prompt anywhere in page HTML
    full_html = page.content()
    stub_host_port = stack_env.stub_url.split("://", 1)[-1]
    for forbidden in (
        stub_host_port,
        "AIzaSyE2ELeakSecretKey1234567890",
        "CONFIDENTIAL_E2E_ECHO",
    ):
        assert forbidden not in full_html, f"Leaked {forbidden!r} in browser DOM"

    # Switch to zh-CN with an unsent composer draft -> labels localize in place & expanded state + draft survive
    page.locator("#composer").fill("Shrink prompt and retry")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("[data-open-failed-trace]")).to_contain_text("在追踪详情中查看报错原因")
    expect(err_card).to_be_visible()
    expect(err_card).to_contain_text("报错诊断")
    expect(step_table.locator('[data-step-row="1"] [data-step-downgrade="1"]')).to_contain_text(
        "自动降级 ×1"
    )
    expect(step1_timeline).to_contain_text("自动降级关闭 reasoning 后重试")
    expect(page.locator("#composer")).to_have_value("Shrink prompt and retry")
    _capture(page, stack_env, request, "e2e_10_model_error_diagnostics_trace")


@pytest.mark.tools
def test_e2e_long_term_memory_and_embedding_bilingual_governance(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "models", "owner")

    # 1. Open Add model connection, select Purpose=Embedding, verify UI constraints & unsaved draft across EN <-> zh-CN
    add_card = page.locator("details.model-card").last
    if add_card.get_attribute("open") is None:
        add_card.locator("summary").click()
    add_form = add_card.locator("form.model-connection")
    add_form.locator('[name="kind"]').select_option("embedding")
    expect(add_form.locator("[data-embedding-kind-note]")).to_be_visible()
    expect(add_form.locator("[data-context-window-row]")).to_be_hidden()
    expect(add_form.locator("[data-media-fieldset]")).to_be_hidden()
    assert add_form.locator('[name="protocol"] option[value="anthropic"]').is_disabled()

    add_form.locator('[name="name"]').fill("Corp Embed")
    add_form.locator('[name="base_url"]').fill(f"{stack_env.stub_url}/openai/v1")
    add_form.locator('[name="model"]').fill("text-embedding-3-small")
    add_form.locator('[name="api_key"]').fill("e2e-embed-key")
    add_form.locator('[name="default"]').check()

    # Toggle EN -> zh-CN -> EN while #models form is unsaved
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    add_form_zh = page.locator("details.model-card").last.locator("form.model-connection")
    expect(add_form_zh.locator("[data-default-model-label]")).to_contain_text("工作区默认向量模型")
    expect(add_form_zh.locator('[name="name"]')).to_have_value("Corp Embed")
    expect(add_form_zh.locator('[name="model"]')).to_have_value("text-embedding-3-small")

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    add_form_en = page.locator("details.model-card").last.locator("form.model-connection")
    expect(add_form_en.locator("[data-default-model-label]")).to_contain_text("Workspace embedding default")
    add_form_en.locator("button.primary-action").click()

    saved_card = page.locator('details.model-card[data-connection-kind="embedding"]')
    expect(saved_card).to_be_visible()
    expect(saved_card.locator(".model-default")).to_contain_text("Workspace embedding default")

    # 2. Navigate to #memory from sidebar, edit unsaved Markdown & search query, and switch EN -> zh-CN
    page.locator("#memory-link").click()
    expect(page.locator("[data-memory-page]")).to_be_visible()
    expect(page.locator("[data-memory-mode-badge]")).to_contain_text("Hybrid 768d + GIN")
    expect(page.locator('[data-memory-scope-tab="user"]')).to_contain_text("My Memory")
    expect(page.locator('[data-memory-scope-tab="agent"]')).to_contain_text("Agent Memory")
    expect(page.locator('[data-memory-scope-tab="workspace"]')).to_contain_text("Workspace Memory")

    draft_md = (
        "# Personal Preferences\n"
        "- Concise Chinese summaries\n"
        "- Shared file writes enforce CAS revision and ABA conflict fencing\n"
    )
    page.locator("#memory-editor-textarea").fill(draft_md)
    page.locator("#memory-search-input").fill("同时写同一个文件互相覆盖")

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator('[data-memory-scope-tab="user"]')).to_contain_text("我的记忆")
    expect(page.locator('[data-memory-scope-tab="agent"]')).to_contain_text("Agent 记忆")
    expect(page.locator('[data-memory-scope-tab="workspace"]')).to_contain_text("工作区记忆")
    expect(page.locator("[data-memory-mode-badge]")).to_contain_text("768维向量 + GIN 混合检索")
    expect(page.locator("[data-memory-unsaved]")).to_contain_text("未保存草稿")
    expect(page.locator("#memory-editor-textarea")).to_have_value(draft_md)
    expect(page.locator("#memory-search-input")).to_have_value("同时写同一个文件互相覆盖")

    # 3. Save /memory/user/AGENTS.md, run cross-lingual hybrid 768d search, and test deletion
    page.locator("#memory-save-btn").click()
    expect(page.locator("[data-memory-unsaved]")).to_have_count(0)
    expect(page.locator("#memory-delete-btn")).to_be_visible()

    page.locator("#memory-search-btn").click()
    match_card = page.locator('[data-memory-match="/memory/user/AGENTS.md"]')
    expect(match_card).to_be_visible()
    expect(match_card).to_contain_text("RRF 得分")
    expect(match_card).to_contain_text("语义余弦相似度")
    _capture(page, stack_env, request, "e2e_11_long_term_memory_zh")

    page.locator("#memory-delete-btn").click()
    expect(page.locator("#memory-editor-textarea")).to_have_value("")


@pytest.mark.observability
def test_e2e_evals_and_canary_rollouts_bilingual_flywheel(
    browser: Any, stack_env: FullStackEnv, request: pytest.FixtureRequest
) -> None:
    page = browser.new_page(base_url=stack_env.base_url)
    _login(page, "models", "owner")

    # 1. Configure workspace default Gemini Decision model on local protocol_stub (/v1beta/decisions)
    add_card = page.locator("details.model-card").last
    if add_card.get_attribute("open") is None:
        add_card.locator("summary").click()
    add_form = add_card.locator("form.model-connection")
    add_form.locator('[name="kind"]').select_option("decision")
    add_form.locator('[name="name"]').fill("E2E Gemini Decision")
    add_form.locator('[name="base_url"]').fill(f"{stack_env.stub_url}")
    add_form.locator('[name="model"]').fill("gemini-2.5-flash")
    add_form.locator('[name="api_key"]').fill("e2e-decision-key")
    add_form.locator('[name="default"]').check()
    add_form.locator("button.primary-action").click()
    expect(page.locator('details.model-card[data-connection-kind="decision"]')).to_be_visible()

    # 2. Create an Agent v1, then stage v2 as a 0% candidate draft while toggling EN <-> zh-CN with unsaved edits
    page.locator("#agents-link").click()
    page.locator("#new-agent").click()
    page.locator('#definition [name="name"]').fill("Rollout Bench Agent")
    page.locator('#definition [name="instructions"]').fill("Stable v1 baseline instructions.")
    page.locator("#save-agent").click()
    expect(page.locator("[data-agent-rollout-panel]")).to_be_visible()
    expect(page.locator("[data-rollout-split-summary]")).to_contain_text("100% Stable v1")
    agent_id = page.url.split("#agent/", 1)[1]

    page.locator(f'a[href="#edit/{agent_id}"]').click()
    expect(page.locator("[data-rollout-release-box]")).to_be_visible()
    page.locator('#definition [name="instructions"]').fill("Candidate v2 improved instructions.")
    page.locator("#agent-release-choice").select_option("draft")

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("[data-rollout-release-box] legend")).to_have_text("版本发布与灰度策略")
    expect(page.locator('#definition [name="instructions"]')).to_have_value(
        "Candidate v2 improved instructions."
    )
    expect(page.locator("#agent-release-choice")).to_have_value("draft")

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    expect(page.locator("[data-rollout-release-box] legend")).to_have_text(
        "Release & Canary Rollout Mode"
    )
    expect(page.locator('#definition [name="instructions"]')).to_have_value(
        "Candidate v2 improved instructions."
    )
    expect(page.locator("#agent-release-choice")).to_have_value("draft")
    page.locator("#save-agent").click()

    expect(page.locator("[data-rollout-split-summary]")).to_contain_text(
        "100% Stable v1 · Candidate v2 staged at 0%"
    )

    # 3. Run a thread containing a bearer secret and harvest it in 1 click via #harvest-thread-eval
    page.locator("#start-agent").click()
    page.locator("#composer").fill(
        "Audit status with key sk-proj-E2EHARVESTSECRET9876543210123456"
    )
    page.locator("#send").click()
    expect(page.locator('[data-thread-status="completed"]')).to_be_visible(timeout=15000)
    page.locator("#harvest-thread-eval").click()

    expect(page.locator("[data-evals-page]")).to_be_visible()
    expect(page.locator("[data-eval-flash]")).to_contain_text(
        "Saved redacted conversation trace to evaluation suite."
    )
    evals_html = page.locator("[data-evals-page]").inner_html()
    assert "sk-proj-E2EHARVESTSECRET" not in evals_html
    expect(page.locator(".eval-case-prompt").first).to_contain_text("[REDACTED]")

    # 4. Import cold-start seed packs, edit a seeded case without losing seed_files/assertions (EVFIX-05),
    #    author a custom A/B suite & unsaved case, and toggle EN -> zh-CN
    page.locator("#eval-import-seeds-btn").click()
    expect(page.locator("[data-eval-select-suite]")).to_have_count(6)

    # Select built-in Memory & RAG suite (`memory-rag`), edit its seeded case title, save, and verify seed_files survive!
    mem_suite_tab = page.locator('[data-eval-select-suite]').filter(has_text="Memory")
    mem_suite_tab.first.click()
    expect(mem_suite_tab.first).to_have_attribute("aria-selected", "true")
    first_edit_btn = page.locator("[data-eval-edit-case]").first
    expect(first_edit_btn).to_be_visible()
    edited_case_id = first_edit_btn.get_attribute("data-eval-edit-case")
    assert edited_case_id
    first_edit_btn.click()
    page.locator("#eval-case-title").fill("Edited Memory Seed Case")
    page.locator("#eval-save-case-btn").click()
    expect(page.locator(f'[data-eval-case="{edited_case_id}"]')).to_contain_text(
        "Edited Memory Seed Case"
    )
    saved_suite_json = page.evaluate(
        """async () => {
            const ov = await (await fetch('/api/evals')).json();
            const ms = ov.suites.find((s) => s.slug === 'memory-rag');
            return await (await fetch('/api/evals/suites/' + encodeURIComponent(ms.id))).json();
        }"""
    )
    edited_case_obj = next(c for c in saved_suite_json["cases"] if c["id"] == edited_case_id)
    assert len(edited_case_obj["seed_files"]) >= 1, edited_case_obj

    page.locator("#eval-new-suite-name").fill("E2E Canary Gate Suite")
    page.locator("#eval-create-suite-btn").click()
    expect(page.locator('[data-eval-select-suite].is-active')).to_contain_text(
        "E2E Canary Gate Suite"
    )

    page.locator("#eval-case-title").fill("Baseline vs Candidate v2 Smoke")
    page.locator("#eval-case-prompt").fill("Summarize current status cleanly.")
    page.locator("#eval-case-rubric").fill("Respond accurately without errors.")
    page.locator("#eval-case-must-contain").fill("Stub OpenAI response")

    page.locator("#eval-run-trials-k").select_option("2")
    page.locator('[data-eval-runner-field="a_agent_id"]').select_option(agent_id)
    page.locator('[data-eval-runner-field="a_version"]').select_option("1")
    page.locator("#eval-enable-target-b").check()
    page.locator('[data-eval-runner-field="b_agent_id"]').select_option(agent_id)
    page.locator('[data-eval-runner-field="b_version"]').select_option("2")

    # Switch EN -> zh-CN while case draft and A/B target selections are unsaved
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#evals-link")).to_have_text("评测与灰度")
    expect(page.locator("[data-evals-page] h1")).to_have_text("评测与灰度")
    expect(page.locator("#eval-case-title")).to_have_value("Baseline vs Candidate v2 Smoke")
    expect(page.locator("#eval-case-prompt")).to_have_value("Summarize current status cleanly.")
    expect(page.locator("#eval-case-rubric")).to_have_value("Respond accurately without errors.")
    expect(page.locator('[data-eval-runner-field="a_version"]')).to_have_value("1")
    expect(page.locator('[data-eval-runner-field="b_version"]')).to_have_value("2")

    # 5. Save case, launch k=2 A/B evaluation run, inspect pass^2 & Gemini Decision badge, and roll out / promote / rollback
    page.locator("#eval-save-case-btn").click()
    expect(page.locator(".eval-case-card")).to_have_count(1)
    page.locator("#eval-start-run-btn").click()

    expect(page.locator('[data-eval-run-status="completed"]')).to_be_visible(timeout=20000)
    expect(page.locator("[data-eval-suite-digest]")).to_be_visible()
    expect(page.locator('[data-eval-pass-pow-k="a"]')).to_have_text("100%")
    expect(page.locator('[data-eval-pass-pow-k="b"]')).to_have_text("100%")
    expect(page.locator('[data-judge-source="gemini_decision"]').first).to_contain_text(
        "Gemini Decision（零输出 token）"
    )
    _capture(page, stack_env, request, "e2e_12_evals_and_canary_rollouts_zh")

    # Click 10% canary rollout from #evals report -> jumps to #agent/<id> at 90% v1 / 10% v2
    page.locator("#eval-rollout-b-10").click()
    expect(page.locator("[data-rollout-split-summary]")).to_contain_text(
        "90% 稳定版 v1 · 10% 灰度版 v2"
    )

    # Promote Candidate v2 to 100%, then roll back Stable to v1 in 1 click without minting v3!
    page.locator('[data-rollout-set="promote"]').click()
    expect(page.locator("[data-rollout-split-summary]")).to_contain_text("100% 稳定版 v2")
    expect(page.locator("[data-rollout-version]")).to_have_count(2)

    page.locator("#rollout-history-select").select_option("1")
    page.locator("#rollout-switch-stable-btn").click()
    expect(page.locator("[data-rollout-split-summary]")).to_contain_text("100% 稳定版 v1")
    expect(page.locator("[data-rollout-version]")).to_have_count(2)

    # Stage v3 as 0% draft, then reopen #edit/<id> and click Save WITHOUT editing fields to verify 1-click promote (EVFIX-05)!
    page.locator(f'a[href="#edit/{agent_id}"]').click()
    page.locator('#definition [name="instructions"]').fill("Candidate v3 staged draft instructions.")
    page.locator("#agent-release-choice").select_option("draft")
    page.locator("#save-agent").click()
    expect(page.locator("[data-rollout-split-summary]")).to_contain_text("v3")

    page.locator(f'a[href="#edit/{agent_id}"]').click()
    expect(page.locator("[data-rollout-edit-active-hint]")).to_be_visible()
    expect(page.locator("#agent-release-choice")).to_have_value("promote")
    page.locator("#save-agent").click()
    expect(page.locator("[data-rollout-split-summary]")).to_contain_text("100% 稳定版 v3")



