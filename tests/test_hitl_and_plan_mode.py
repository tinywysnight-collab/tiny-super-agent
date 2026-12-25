"""TDD coverage for native HumanInTheLoopMiddleware tool approval, Plan/Act execution mode, and bilingual UI contracts."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


def _chat_completion(
    content: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    finish = "stop"
    if tool_calls:
        msg["tool_calls"] = [
            {
                "id": tc["id"],
                "type": "function",
                "function": {
                    "name": tc["name"],
                    "arguments": json.dumps(tc.get("args") or {}, ensure_ascii=False),
                },
            }
            for tc in tool_calls
        ]
        finish = "tool_calls"
    return {
        "id": "chatcmpl_hitl_1",
        "object": "chat.completion",
        "model": "gpt-5.4-mini",
        "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
        "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
    }


@pytest.mark.tools
@pytest.mark.asyncio
async def test_shp02_and_shp03_agent_approval_policy_and_batched_hitl_approve_edit_reject(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_MODEL_URL", "http://127.0.0.1:18291/v1")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "sk-hitl-test")

    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        with TestClient(
            create_app(store), headers={"X-Workspace-Request": "1"}
        ) as client:
            client.post(
                "/api/login", json={"username": "owner", "password": "pw"}
            ).raise_for_status()

            default_agents = client.get("/api/agents").raise_for_status().json()
            general = next(a for a in default_agents if a["id"] == "general")
            assert general["approval_policy"] == "none"

            created = client.post(
                "/api/agents",
                json={
                    "name": "Safe Deployer",
                    "instructions": "Write files carefully.",
                    "approval_policy": "sandbox_and_writes",
                    "capability_groups": ["files_read", "files_write", "conversation"],
                    "tools": [],
                },
            ).raise_for_status().json()
            assert created["approval_policy"] == "sandbox_and_writes"

            turn_idx = 0

            def _handler(req: httpx.Request) -> httpx.Response:
                nonlocal turn_idx
                turn_idx += 1
                body = json.loads(req.content.decode("utf-8"))
                msgs = body.get("messages") or []
                tool_msgs = [m for m in msgs if m.get("role") == "tool"]
                if not tool_msgs:
                    return httpx.Response(
                        200,
                        json=_chat_completion(
                            tool_calls=[
                                {
                                    "id": "call_wf_1",
                                    "name": "write_file",
                                    "args": {
                                        "file_path": "/shared/draft.md",
                                        "content": "v1-unreviewed",
                                    },
                                },
                                {
                                    "id": "call_del_2",
                                    "name": "delete",
                                    "args": {"file_path": "/shared/keep.md"},
                                },
                            ]
                        ),
                        request=req,
                    )
                if len(tool_msgs) == 2:
                    # Confirm delete was rejected and now read /shared/draft.md back to verify edited content!
                    joined_tool_out = "\n".join(str(m.get("content") or "") for m in tool_msgs)
                    assert "Keep /shared/keep.md" in joined_tool_out
                    return httpx.Response(
                        200,
                        json=_chat_completion(
                            tool_calls=[
                                {
                                    "id": "call_rf_3",
                                    "name": "read_file",
                                    "args": {"file_path": "/shared/draft.md"},
                                }
                            ]
                        ),
                        request=req,
                    )
                last_tool_text = str(tool_msgs[-1].get("content") or "")
                return httpx.Response(
                    200,
                    json=_chat_completion(content=f"Completed with: {last_tool_text}"),
                    request=req,
                )

            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_c:
                worker = Worker(store, ChatModel(http_c), None)
                sub = client.post(
                    "/api/tasks",
                    json={
                        "text": "Draft /shared/draft.md and clean /shared/keep.md",
                        "request_id": "req-hitl-1",
                        "agent_id": created["id"],
                    },
                ).raise_for_status().json()

                while await worker.once():
                    pass

                waiting = client.get(
                    f"/api/threads/{sub['thread_id']}"
                ).raise_for_status().json()
                assert waiting["status"] == "waiting"
                assert len(waiting["pending_questions"]) == 1
                pq = waiting["pending_questions"][0]
                assert pq["kind"] == "tool_approval"
                actions = pq["action_requests"]
                assert [a["wire_name"] for a in actions] == ["write_file", "delete"]
                # Neither write_file nor delete executed before human approval!
                assert waiting["calls"] == []

                # Mismatched decision count -> 422
                bad_len = client.post(
                    f"/api/threads/{sub['thread_id']}/tool-approval",
                    json={
                        "question_id": pq["question_id"],
                        "request_id": "req-hitl-bad-len",
                        "decisions": [{"type": "approve"}],
                    },
                )
                assert bad_len.status_code == 422

                # Submit edit on write_file + reject on delete
                res_ok = client.post(
                    f"/api/threads/{sub['thread_id']}/tool-approval",
                    json={
                        "question_id": pq["question_id"],
                        "request_id": "req-hitl-approve-1",
                        "decisions": [
                            {
                                "type": "edit",
                                "args": {
                                    "file_path": "/shared/draft.md",
                                    "content": "v2-approved-read_back",
                                },
                            },
                            {
                                "type": "reject",
                                "message": "Keep /shared/keep.md untouched.",
                            },
                        ],
                    },
                )
                assert res_ok.status_code == 200

                # Stale replay with new request_id -> 409
                stale = client.post(
                    f"/api/threads/{sub['thread_id']}/tool-approval",
                    json={
                        "question_id": pq["question_id"],
                        "request_id": "req-hitl-stale",
                        "decisions": [{"type": "approve"}, {"type": "approve"}],
                    },
                )
                assert stale.status_code == 409

                while await worker.once():
                    pass

                done = client.get(
                    f"/api/threads/{sub['thread_id']}"
                ).raise_for_status().json()
                assert done["status"] == "completed"
                assert done["pending_questions"] == []
                executed_names = [c["name"] for c in done["calls"]]
                assert "write_file" in executed_names
                assert "read_file" in executed_names
                assert "delete" not in executed_names
                assert "v2-approved-read_back" in done["messages"][-1]["text"]
    finally:
        store.close()


@pytest.mark.tools
@pytest.mark.asyncio
async def test_shp04_plan_mode_read_only_barrier_and_act_continuation(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_MODEL_URL", "http://127.0.0.1:18292/v1")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "sk-plan-test")

    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        with TestClient(
            create_app(store), headers={"X-Workspace-Request": "1"}
        ) as client:
            client.post(
                "/api/login", json={"username": "owner", "password": "pw"}
            ).raise_for_status()

            offered_by_call: list[list[str]] = []

            def _plan_act_handler(req: httpx.Request) -> httpx.Response:
                body = json.loads(req.content.decode("utf-8"))
                tools = [
                    t["function"]["name"]
                    for t in (body.get("tools") or [])
                    if isinstance(t, dict) and "function" in t
                ]
                offered_by_call.append(tools)
                msgs = body.get("messages") or []
                last_user = next(
                    (str(m.get("content") or "") for m in reversed(msgs) if m.get("role") == "user"),
                    "",
                )
                has_write_tool_msg = any(
                    m.get("role") == "tool" and "/shared/rollout.md" in str(m.get("content") or "")
                    for m in msgs
                )
                if "Approved. Proceed" not in last_user:
                    return httpx.Response(
                        200,
                        json=_chat_completion(
                            content="1. Create /shared/rollout.md\n2. Verify contents."
                        ),
                        request=req,
                    )
                if not has_write_tool_msg:
                    return httpx.Response(
                        200,
                        json=_chat_completion(
                            tool_calls=[
                                {
                                    "id": "call_act_wf",
                                    "name": "write_file",
                                    "args": {
                                        "file_path": "/shared/rollout.md",
                                        "content": "Rollout executed in Act mode.",
                                    },
                                }
                            ]
                        ),
                        request=req,
                    )
                return httpx.Response(
                    200,
                    json=_chat_completion(content="Rollout plan executed cleanly."),
                    request=req,
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_plan_act_handler)
            ) as http_c:
                worker = Worker(store, ChatModel(http_c), None)
                sub = client.post(
                    "/api/tasks",
                    json={
                        "text": "Draft a rollout plan for /shared/rollout.md",
                        "request_id": "req-plan-1",
                        "agent_id": "general",
                        "execution_mode": "plan",
                    },
                ).raise_for_status().json()
                while await worker.once():
                    pass

                plan_tools = offered_by_call[0]
                assert "read_file" in plan_tools
                assert "write_todos" in plan_tools
                assert "ask_user" in plan_tools
                for forbidden in ("write_file", "edit_file", "delete", "apply_patch", "export_file"):
                    assert forbidden not in plan_tools

                after_plan = client.get(
                    f"/api/threads/{sub['thread_id']}"
                ).raise_for_status().json()
                assert after_plan["status"] == "completed"
                assert after_plan["messages"][-1]["run_execution_mode"] == "plan"

                # Now continue in Act mode on the same thread!
                client.post(
                    f"/api/threads/{sub['thread_id']}/messages",
                    json={
                        "text": "Approved. Proceed with executing the plan.",
                        "request_id": "req-act-2",
                        "execution_mode": "act",
                    },
                ).raise_for_status()
                while await worker.once():
                    pass

                act_tools = offered_by_call[1]
                assert "write_file" in act_tools
                after_act = client.get(
                    f"/api/threads/{sub['thread_id']}"
                ).raise_for_status().json()
                assert after_act["status"] == "completed"
                assert after_act["messages"][-1]["run_execution_mode"] == "act"
                assert any(c["name"] == "write_file" for c in after_act["calls"])
    finally:
        store.close()


@pytest.mark.workspace
def test_shp05_bilingual_ui_contracts_and_asset_hashes() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "src" / "agentos" / "static"
    ws_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    str_js = (static_dir / "strings.js").read_text(encoding="utf-8")
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")

    required_keys = (
        "approvalPolicyLabel",
        "approvalPolicyNone",
        "approvalPolicyExternalWrites",
        "approvalPolicySandboxAndWrites",
        "toolApprovalBadge",
        "toolApprovalApprove",
        "toolApprovalEdit",
        "toolApprovalReject",
        "toolApprovalSubmit",
        "executionModeAct",
        "executionModePlan",
        "approveAndExecutePlan",
    )
    for key in required_keys:
        assert key in str_js, f"Missing localization key {key} in strings.js"
        assert key in ws_js, f"Unused localization key {key} in workspace.js"

    assert "live-tool-pills" in ws_js
    assert "turn-execution-mode" in ws_js
    assert "/tool-approval" in ws_js

    # Verify static SHA-256 ?v= asset hashes match current file bytes
    for asset_name in ("workspace.css", "workspace.js"):
        digest12 = hashlib.sha256((static_dir / asset_name).read_bytes()).hexdigest()[:12]
        assert f"{asset_name}?v={digest12}" in index_html
    for mod_name in ("strings.js", "models.js", "observability.js"):
        digest12 = hashlib.sha256((static_dir / mod_name).read_bytes()).hexdigest()[:12]
        assert re.search(rf"\./{re.escape(mod_name)}\?v={digest12}", ws_js) is not None
