"""Isolated disposable-schema manual and scripted acceptance launcher for Watchdog V1."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
import psycopg
import uvicorn
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pg_harness import DEFAULT_TEST_DB_URL, temporary_test_schema
from watchdog_acceptance_controls import WatchdogController, run_fixture_worker_async
from watchdog_acceptance_support import (
    WatchdogFixtureServer,
    build_skill_zip,
    provision_eve_workspace,
    register_fixture_plugin_catalog,
)

from agentos.db import assert_test_database_dsn
from agentos.store import Settings, Store


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def validate_launcher_dsn(dsn: str | None = None) -> str:
    """Refuse any database DSN other than `agentos_test` or `*_test`."""
    resolved = dsn if dsn is not None else os.getenv("AGENTOS_TEST_DB_URL", DEFAULT_TEST_DB_URL)
    assert_test_database_dsn(resolved)
    return resolved


def run_watchdog_harness(
    *,
    mode: str | None = None,
    base_dsn: str | None = None,
    fast_wd02: bool = False,
    on_ready: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Launch isolated API + Worker + scripted fixture against a disposable `wd_<hex>` schema."""
    root_dsn = validate_launcher_dsn(base_dsn)
    script_path = Path(__file__).resolve()
    with ExitStack() as stack:
        tmp_dir = Path(stack.enter_context(TemporaryDirectory(prefix="wd_acc_")))
        channel_map_path = tmp_dir / "channel-map.yaml"
        channel_map_path.write_text(
            "users:\n  alice: gh-alice\n  bob: gh-bob\nrepositories:\n  demo/shop:\n    developers: [bob]\n",
            encoding="utf-8",
        )

        schema, scoped_dsn = stack.enter_context(
            temporary_test_schema(root_dsn, prefix="wd")
        )
        fixture = WatchdogFixtureServer(fast_wd02=fast_wd02)
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        provider_port = int(listener.getsockname()[1])
        provider_url = f"http://127.0.0.1:{provider_port}"
        api_port = _free_port()
        api_base = f"http://127.0.0.1:{api_port}"

        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        uv_srv = uvicorn.Server(
            uvicorn.Config(fixture.app, access_log=False, log_level="error")
        )
        fut = pool.submit(uv_srv.run, sockets=[listener])
        stack.callback(setattr, uv_srv, "should_exit", True)
        stack.callback(fixture.shutdown)

        owner_pw = f"pw-{secrets.token_hex(6)}"
        alice_pw = f"pw-{secrets.token_hex(6)}"
        bob_pw = f"pw-{secrets.token_hex(6)}"
        eve_pw = f"pw-{secrets.token_hex(6)}"

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(
                ("AGENTOS_MODEL", "AGENTOS_OPENAI", "OPENAI_", "ANTHROPIC_", "ZAI_")
            )
            and k != "AGENTOS_WATCHDOG_MODE"
        }
        clean_env.update(
            {
                "AGENTOS_DB": scoped_dsn,
                "AGENTOS_USER": "owner",
                "AGENTOS_PASSWORD": owner_pw,
                "AGENTOS_PLUGIN_ADMIN": "owner",
                "AGENTOS_HTTPS": "0",
                "AGENTOS_HOST": "127.0.0.1",
                "AGENTOS_MODEL": "wd-fixture-v1",
                "AGENTOS_MODEL_URL": provider_url + "/v1",
                "AGENTOS_MODEL_KEY": "wd-local-fixture",
                "AGENTOS_CREDENTIAL_KEY": Fernet.generate_key().decode(),
                "AGENTOS_GITHUB_TEST_API": provider_url,
                "AGENTOS_CHANNEL_MAP": str(channel_map_path),
                "AGENTOS_TRACE_SPAN_RETENTION_DAYS": "3650",
                "AGENTOS_WORKER_ID": "",
                "AGENTOS_WORKER_TOKEN": "",
            }
        )
        if mode is not None:
            clean_env["AGENTOS_WATCHDOG_MODE"] = mode

        def _stop_proc(proc: subprocess.Popen[bytes]) -> None:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

        api_proc = subprocess.Popen(
            [sys.executable, "-m", "agentos.main", "serve", "--port", str(api_port)],
            env=clean_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        stack.callback(_stop_proc, api_proc)

        client = stack.enter_context(
            httpx.Client(base_url=api_base, headers={"X-Workspace-Request": "1"}, timeout=30.0)
        )
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            if api_proc.poll() is not None or fut.done():
                raise RuntimeError("Watchdog fixture API exited prematurely")
            try:
                if uv_srv.started and client.get("/").is_success:
                    break
            except httpx.ConnectError:
                pass
            time.sleep(0.1)
        else:
            raise TimeoutError("Timed out waiting for Watchdog fixture API")

        setup_store = Store(Settings(scoped_dsn, "owner", owner_pw))
        try:
            setup_store.add_member("alice", alice_pw)
            setup_store.add_member("bob", bob_pw)
            register_fixture_plugin_catalog(setup_store)
            provision_eve_workspace(setup_store, eve_pw)
        finally:
            setup_store.close()

        client.post("/api/login", json={"username": "owner", "password": owner_pw}).raise_for_status()

        # Publish main and specialist skills
        main_zip = build_skill_zip("main-guide", "Reviewer guidelines", "Follow evidence checklist.")
        prev_main = client.post("/api/skills/preview", content=main_zip).raise_for_status().json()
        main_skill = (
            client.post(f"/api/skills/publish?digest={prev_main['digest']}", content=main_zip)
            .raise_for_status()
            .json()
        )
        spec_zip = build_skill_zip("spec-guide", "Specialist private guide", "Specialist-only reference.")
        prev_spec = client.post("/api/skills/preview", content=spec_zip).raise_for_status().json()
        spec_skill = (
            client.post(f"/api/skills/publish?digest={prev_spec['digest']}", content=spec_zip)
            .raise_for_status()
            .json()
        )

        # Register fallback model connection
        fb_conn = (
            client.post(
                "/api/model-connections",
                json={
                    "name": "Fixture Fallback",
                    "base_url": provider_url + "/v1/fallback",
                    "model": "wd-fallback-v1",
                    "api_key": "wd-local-fallback",
                },
            )
            .raise_for_status()
            .json()
        )

        # Register local MCP servers (`large-catalog` for /mcp-tools/main/ and `oauth` for WD-10)
        mcp_large = (
            client.post(
                "/api/mcp/servers",
                json={
                    "name": "LargeCatalog",
                    "url": provider_url + "/mcp/large-catalog",
                    "auth": "anonymous",
                },
            )
            .raise_for_status()
            .json()
        )
        client.post(f"/api/mcp/servers/{mcp_large['id']}/refresh").raise_for_status()

        mcp_oauth = (
            client.post(
                "/api/mcp/servers",
                json={
                    "name": "OAuthVault",
                    "url": provider_url + "/mcp/oauth",
                    "auth": "oauth",
                    "client_id": "wd-oauth",
                    "client_secret": "wd-oauth-secret",
                    "callback": api_base + "/api/mcp/callback",
                    "issuer": provider_url,
                    "scope": "read",
                },
            )
            .raise_for_status()
            .json()
        )
        # Seed one authorized owner token so `POST /api/mcp/servers/{id}/refresh` discovers `oauth_read`
        with fixture.lock:
            fixture._oauth_grants["owner-seed-tok"] = "owner"
        setup_store2 = Store(Settings(scoped_dsn, "owner", owner_pw))
        try:
            local_fernet = Fernet(clean_env["AGENTOS_CREDENTIAL_KEY"].encode())
            owner_row = setup_store2.login("owner", owner_pw, None)[1]
            with setup_store2.connection(True) as db:
                db.execute(
                    """INSERT INTO mcp_credentials (server, member, secret, revision)
                       VALUES (%s, %s, %s, 'rev-seed')""",
                    (
                        mcp_oauth["id"],
                        owner_row["id"],
                        local_fernet.encrypt(b'{"access_token":"owner-seed-tok"}'),
                    ),
                )
        finally:
            setup_store2.close()
        client.post(f"/api/mcp/servers/{mcp_oauth['id']}/refresh").raise_for_status()

        tool_defs = client.get("/api/tools").raise_for_status().json()["definitions"]
        large_mcp_ids = [t["id"] for t in tool_defs if str(t["name"]).startswith("catalog_lookup_")]
        oauth_tool_id = next(t["id"] for t in tool_defs if t["name"] == "oauth_read")

        # Create fixture Agents
        qa_spec = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Specialist",
                    "instructions": "Inspect assigned evidence.",
                    "tools": ["read_repo_file", "poll_ci_status"],
                    "skill_ids": [spec_skill["id"]],
                    "watchdog_mode": "inherit",
                },
            )
            .raise_for_status()
            .json()
        )
        qa_poll_spec = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Polling Specialist",
                    "instructions": "Poll assigned status checks.",
                    "tools": ["read_repo_file", "poll_ci_status"],
                    "watchdog_mode": "observe",
                },
            )
            .raise_for_status()
            .json()
        )
        qa_oauth_sib = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA OAuth Sibling",
                    "instructions": "Read OAuth protected checklist.",
                    "tools": [oauth_tool_id],
                    "watchdog_mode": "inherit",
                },
            )
            .raise_for_status()
            .json()
        )
        qa_rev = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Reviewer",
                    "instructions": "Review assigned changes carefully.",
                    "tools": [
                        "read_repo_file",
                        "slow_local_read",
                        "poll_ci_status",
                        "local_write",
                        *large_mcp_ids,
                    ],
                    "skill_ids": [main_skill["id"]],
                    "fallback_model_connection": fb_conn["id"],
                    "watchdog_mode": "inherit",
                },
            )
            .raise_for_status()
            .json()
        )
        qa_obs_parent = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Observer Parent",
                    "instructions": "Coordinate specialists in observe mode.",
                    "tools": ["read_repo_file"],
                    "watchdog_mode": "observe",
                },
            )
            .raise_for_status()
            .json()
        )
        qa_lim = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Limited",
                    "instructions": "Review with limited virtual tools only.",
                    "tools": [],
                    "watchdog_mode": "inherit",
                },
            )
            .raise_for_status()
            .json()
        )
        qa_lim3 = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Call Limit 3",
                    "instructions": "Hard call limit 3.",
                    "tools": ["read_repo_file"],
                    "harness_limits": {"max_model_calls": 3},
                },
            )
            .raise_for_status()
            .json()
        )
        qa_lim5 = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Call Limit 5",
                    "instructions": "Hard call limit 5.",
                    "tools": ["read_repo_file"],
                    "harness_limits": {"max_model_calls": 5},
                },
            )
            .raise_for_status()
            .json()
        )
        qa_lim6 = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Call Limit 6",
                    "instructions": "Hard call limit 6.",
                    "tools": ["read_repo_file"],
                    "harness_limits": {"max_model_calls": 6},
                },
            )
            .raise_for_status()
            .json()
        )
        qa_deadline = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Deadline",
                    "instructions": "Short configured run deadline.",
                    "tools": ["read_repo_file"],
                    "harness_limits": {"max_run_seconds": 2},
                },
            )
            .raise_for_status()
            .json()
        )
        qa_inp_lim = (
            client.post(
                "/api/agents",
                json={
                    "name": "QA Input Limit",
                    "instructions": "Small input token budget.",
                    "tools": ["read_repo_file"],
                    "harness_limits": {"max_input_tokens": 1500},
                },
            )
            .raise_for_status()
            .json()
        )

        # Register inbound GitHub Channel for demo/shop
        channel = (
            client.post(
                "/api/channels",
                json={
                    "provider": "github",
                    "name": "Demo Shop PRs",
                    "agent_id": qa_rev["id"],
                    "trigger_handle": "agent",
                    "events": ["pr_mention", "issue_mention"],
                    "repositories": ["demo/shop"],
                    "token": "ghp_localfixturevalidtoken123456",
                    "interval_seconds": 15,
                    "enabled": True,
                },
            )
            .raise_for_status()
            .json()
        )

        # Recreate old definition rows without granting new tasks specialist access.
        from legacy_delegation import historical_definition

        legacy_store = Store(Settings(scoped_dsn, "owner", owner_pw))
        try:
            historical_definition(legacy_store, qa_rev, [qa_spec, qa_poll_spec, qa_oauth_sib])
            historical_definition(legacy_store, qa_obs_parent, [qa_spec])
        finally:
            legacy_store.close()

        accounts = {"owner": owner_pw, "alice": alice_pw, "bob": bob_pw, "eve": eve_pw}
        agents = {
            "qa_reviewer": qa_rev["id"],
            "qa_specialist": qa_spec["id"],
            "qa_polling_specialist": qa_poll_spec["id"],
            "qa_observer_parent": qa_obs_parent["id"],
            "qa_limited": qa_lim["id"],
            "qa_call_limit_3": qa_lim3["id"],
            "qa_call_limit_5": qa_lim5["id"],
            "qa_call_limit_6": qa_lim6["id"],
            "qa_deadline": qa_deadline["id"],
            "qa_input_limit": qa_inp_lim["id"],
        }

        controller = WatchdogController(
            script_path=script_path,
            scoped_dsn=scoped_dsn,
            api_base=api_base,
            provider_url=provider_url,
            clean_env=clean_env,
            initial_mode=mode,
            accounts=accounts,
            agents=agents,
            fixture=fixture,
            channel_map_path=channel_map_path,
            channel_id=channel["id"],
            oauth_server_id=mcp_oauth["id"],
        )
        stack.callback(controller.close_workers)
        controller.spawn_worker("worker-a", mode)

        # Wait for worker-a heartbeat to register
        w_deadline = time.monotonic() + 12.0
        while time.monotonic() < w_deadline:
            if controller.worker_a is not None and controller.worker_a.poll() is not None:
                raise RuntimeError("Watchdog fixture Worker exited prematurely")
            obs = client.get("/api/observability").raise_for_status().json()
            if obs["workers"]["items"]:
                break
            time.sleep(0.1)

        info: dict[str, Any] = {
            "schema": schema,
            "scoped_dsn": scoped_dsn,
            "root_dsn": root_dsn,
            "api_url": api_base,
            "provider_url": provider_url,
            "mode": mode or "observe (default unset)",
            "accounts": accounts,
            "agents": agents,
            "channel_id": channel["id"],
            "oauth_server_id": mcp_oauth["id"],
            "fixture": fixture,
            "controller": controller,
            "client": client,
        }
        if on_ready is not None:
            on_ready(info)
        return {
            "schema": schema,
            "root_dsn": root_dsn,
            "mode": info["mode"],
            "ledger_count": len(fixture.sanitized_ledger()),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true", help="Run interactive Watchdog fixture")
    parser.add_argument(
        "--mode",
        choices=("observe", "nudge", "enforce"),
        default=None,
        help="Optional AGENTOS_WATCHDOG_MODE; omit to test unset default",
    )
    parser.add_argument("--smoke", action="store_true", help="Run automated smoke turn and exit")
    parser.add_argument("--worker-subproc", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--provider-url", default="", help=argparse.SUPPRESS)
    parser.add_argument("--worker-slot", default="worker-a", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.worker_subproc:
        asyncio.run(run_fixture_worker_async(args.provider_url, args.worker_slot))
        return

    def _interactive(info: dict[str, Any]) -> None:
        client: httpx.Client = info["client"]
        controller: WatchdogController = info["controller"]
        if args.smoke:
            client.post(
                "/api/login",
                json={"username": "alice", "password": info["accounts"]["alice"]},
            ).raise_for_status()
            dispatched = (
                client.post(
                    "/api/tasks",
                    json={
                        "text": "WD writing summarize the supplied paragraph",
                        "request_id": f"smoke-{secrets.token_hex(6)}",
                        "agent_id": info["agents"]["qa_reviewer"],
                    },
                )
                .raise_for_status()
                .json()
            )
            thread_id = dispatched["thread_id"]
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                detail = client.get(f"/api/threads/{thread_id}").raise_for_status().json()
                if detail["status"] == "completed":
                    return
                if detail["status"] == "failed":
                    raise RuntimeError(f"Smoke task failed: {detail}")
                time.sleep(0.15)
            raise TimeoutError("Smoke task did not complete")

        print(
            f"Watchdog fixture ready: url={info['api_url']} schema={info['schema']} mode={info['mode']}"
        )
        print(f"Temporary accounts provisioned: {', '.join(info['accounts'])}")
        for uname, pw in info["accounts"].items():
            print(f"  account {uname}: {pw}")
        for raw_line in sys.stdin:
            cmd = raw_line.strip()
            if not cmd:
                continue
            if cmd in ("quit", "exit"):
                break
            out = controller.execute(cmd)
            print(json.dumps(out, indent=2, sort_keys=True, default=str))

    summary = run_watchdog_harness(mode=args.mode, on_ready=_interactive)
    with psycopg.connect(summary["root_dsn"], autocommit=True) as conn:
        rem = conn.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            (summary["schema"],),
        ).fetchone()
        if rem is not None:
            raise RuntimeError(f"Leftover schema was not dropped: {summary['schema']}")


if __name__ == "__main__":
    main()
