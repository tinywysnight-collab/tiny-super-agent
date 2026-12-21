"""Tests for Tasks 3.1–3.7: staged uploads, attachment binding, input_media hydration, apply_patch, and export_file."""

from __future__ import annotations

import io
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from legacy_delegation import historical_task
from PIL import Image
from pypdf import PdfWriter

from agentos.api import create_app
from agentos.db import jsonb
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Settings, Store, salted_password
from agentos.thread_files import (
    MAX_UPLOAD_BYTES,
    prune_expired_staged_uploads,
    validate_and_stage_upload,
)


def _make_png_bytes(width: int = 32, height: int = 24, color: tuple[int, int, int] = (20, 140, 60)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_pdf_bytes(pages: int = 1, *, encrypt_password: str | None = None) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    if encrypt_password:
        writer.encrypt(encrypt_password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _add_user(store: Store, uid_val: str, username: str, password: str = "testing-secret") -> None:
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO users (id, ws, username, password, locale) VALUES (%s, 'workspace', %s, %s, 'en')",
            (uid_val, username, salted_password(password)),
        )


def _login_client(store: Store, username: str, password: str = "testing-secret") -> TestClient:
    client = TestClient(create_app(store), headers={"X-Workspace-Request": "1"})
    resp = client.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return client


async def test_upload_staging_validation_binding_retry_conflict_and_download_visibility(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "chris")
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    _add_user(store, "u-alex", "alex")
    _add_user(store, "u-bea", "bea")
    _add_user(store, "u-chris", "chris")

    alex_c = _login_client(store, "alex")
    bea_c = _login_client(store, "bea")
    chris_c = _login_client(store, "chris")

    _login_client(store, "owner").post("/api/model-connections", json={
        "name": "Media", "model": "media", "base_url": "https://media.example/v1",
        "input_media": ["image", "pdf"], "default": True,
    }).raise_for_status()
    png_bytes = _make_png_bytes()
    pdf_bytes = _make_pdf_bytes(pages=2)
    enc_pdf = _make_pdf_bytes(pages=1, encrypt_password="secret")

    # Reject disguised PNG-as-PDF, encrypted PDF, archive zip, NUL text, >5 MiB
    assert (
        alex_c.post(
            "/api/uploads?name=fake.pdf",
            content=png_bytes,
            headers={"Content-Type": "application/pdf"},
        ).status_code
        == 422
    )
    assert (
        alex_c.post(
            "/api/uploads?name=locked.pdf",
            content=enc_pdf,
            headers={"Content-Type": "application/pdf"},
        ).status_code
        == 422
    )
    assert (
        alex_c.post(
            "/api/uploads?name=bundle.zip",
            content=b"PK\x03\x04fakezip",
            headers={"Content-Type": "application/zip"},
        ).status_code
        == 422
    )
    assert (
        alex_c.post(
            "/api/uploads?name=bad.txt",
            content=b"hello\x00world",
            headers={"Content-Type": "text/plain"},
        ).status_code
        == 422
    )
    assert (
        alex_c.post(
            "/api/uploads?name=huge.txt",
            content=b"a" * (MAX_UPLOAD_BYTES + 1),
            headers={"Content-Type": "text/plain"},
        ).status_code
        == 413
    )

    # Valid stage + discard + re-stage
    to_discard = alex_c.post(
        "/api/uploads?name=temp.txt",
        content=b"discard me",
        headers={"Content-Type": "text/plain"},
    )
    assert to_discard.status_code == 200
    discard_id = to_discard.json()["id"]
    assert bea_c.delete(f"/api/uploads/{discard_id}").status_code == 404
    assert alex_c.delete(f"/api/uploads/{discard_id}").status_code == 200

    up_img = alex_c.post(
        "/api/uploads?name=screen.png",
        content=png_bytes,
        headers={"Content-Type": "image/png"},
    ).json()
    up_pdf = alex_c.post(
        "/api/uploads?name=spec.pdf",
        content=pdf_bytes,
        headers={"Content-Type": "application/pdf"},
    ).json()
    bea_up = bea_c.post(
        "/api/uploads?name=bea.txt",
        content=b"bea private",
        headers={"Content-Type": "text/plain"},
    ).json()

    # Cross-account / duplicate / >2 attachments rejected atomically with zero partial tasks
    bad_foreign = alex_c.post(
        "/api/tasks",
        json={
            "text": "Try foreign upload",
            "request_id": "req-foreign-att",
            "agent_id": "general",
            "attachment_ids": [bea_up["id"]],
        },
    )
    assert bad_foreign.status_code in (404, 422)
    bad_dup = alex_c.post(
        "/api/tasks",
        json={
            "text": "Try duplicate upload",
            "request_id": "req-dup-att",
            "agent_id": "general",
            "attachment_ids": [up_img["id"], up_img["id"]],
        },
    )
    assert bad_dup.status_code == 422
    assert alex_c.get("/api/tasks").json() == []

    # Submit ordered [up_img, up_pdf], retry same request_id -> 200, reversed manifest -> 409 request_conflict!
    ok_submit = alex_c.post(
        "/api/tasks",
        json={
            "text": "Inspect screenshot and PDF",
            "request_id": "req-bind-1",
            "agent_id": "general",
            "attachment_ids": [up_img["id"], up_pdf["id"]],
        },
    )
    assert ok_submit.status_code == 200
    created_task = ok_submit.json()
    retry_same = alex_c.post(
        "/api/tasks",
        json={
            "text": "Inspect screenshot and PDF",
            "request_id": "req-bind-1",
            "agent_id": "general",
            "attachment_ids": [up_img["id"], up_pdf["id"]],
        },
    )
    assert retry_same.status_code == 200
    assert retry_same.json()["id"] == created_task["id"]

    retry_reversed = alex_c.post(
        "/api/tasks",
        json={
            "text": "Inspect screenshot and PDF",
            "request_id": "req-bind-1",
            "agent_id": "general",
            "attachment_ids": [up_pdf["id"], up_img["id"]],
        },
    )
    assert retry_reversed.status_code == 409
    assert retry_reversed.json()["error"] == "request_conflict"

    # Reusing already-bound ID under a NEW request_id fails cleanly
    reuse_new = alex_c.post(
        "/api/tasks",
        json={
            "text": "Reuse bound upload",
            "request_id": "req-bind-2",
            "agent_id": "general",
            "attachment_ids": [up_img["id"]],
        },
    )
    assert reuse_new.status_code in (409, 422)

    # Expiry pruning touches ONLY unbound (task IS NULL) rows, never bound attachments!
    with store.connection(True) as db:
        db.execute("UPDATE thread_files SET expires_at = 1.0 WHERE id = %s", (bea_up["id"],))
    pruned = prune_expired_staged_uploads(store, now=100.0)
    assert pruned == 1

    # Visibility on GET /api/threads/{thread}/files/{id}: uninvited admin Chris denied (404), invited Bea allowed (200)
    tid = created_task["thread_id"]
    assert chris_c.get(f"/api/threads/{tid}/files/{up_img['id']}").status_code == 404
    assert bea_c.get(f"/api/threads/{tid}/files/{up_img['id']}").status_code == 404
    assert alex_c.post(f"/api/threads/{tid}/members", json={"username": "bea"}).status_code == 200

    dl = bea_c.get(f"/api/threads/{tid}/files/{up_img['id']}")
    assert dl.status_code == 200
    assert dl.content == png_bytes
    assert "attachment" in dl.headers["content-disposition"]
    assert dl.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in dl.headers["cache-control"]
    assert "sandbox" in dl.headers["content-security-policy"]
    assert validate_and_stage_upload is not None


async def test_ask_user_attachment_reply_and_input_media_hydration_failover_and_format_recovery(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")

    # Configure Primary connection with input_media=["image", "pdf"] and Fallback connection text-only ([])
    prim = admin_c.post(
        "/api/model-connections",
        json={
            "name": "Multimodal Primary",
            "base_url": "https://primary.model.local/v1",
            "model": "mm-primary",
            "api_key": "sk-prim123",
            "input_media": ["image", "pdf"],
            "default": True,
        },
    )
    assert prim.status_code == 200
    assert prim.json()["input_media"] == ["image", "pdf"]

    # Omitted input_media on PUT preserves ["image", "pdf"]
    prim_edit = admin_c.put(
        f"/api/model-connections/{prim.json()['id']}",
        json={
            "name": "Multimodal Primary v2",
            "base_url": "https://primary.model.local/v1",
            "model": "mm-primary",
            "default": True,
        },
    )
    assert prim_edit.status_code == 200
    assert prim_edit.json()["input_media"] == ["image", "pdf"]

    fb = admin_c.post(
        "/api/model-connections",
        json={
            "name": "Text Fallback",
            "base_url": "https://fallback.model.local/v1",
            "model": "txt-fallback",
            "api_key": "sk-fb123",
        },
    )
    assert fb.status_code == 200
    assert fb.json()["input_media"] == []

    # Agent with ONLY read_file and ask_user (ls/glob/grep OFF!) + fallback connection
    minimal_agent = admin_c.post(
        "/api/agents",
        json={
            "name": "Minimal Media Reader",
            "instructions": "Ask for files and read them.",
            "system_tools": ["read_file", "ask_user"],
            "tools": [],
            "model_connection": prim.json()["id"],
            "fallback_model_connection": fb.json()["id"],
        },
    ).json()

    t1 = admin_c.post(
        "/api/tasks",
        json={
            "text": "Start audit",
            "request_id": "req-mm-start",
            "agent_id": minimal_agent["id"],
        },
    ).json()

    # Step A: Agent calls ask_user("Please upload the screenshot and PDF") -> pauses waiting
    def ask_turn_model(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "cmpl-ask-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call-ask-u1",
                                    "type": "function",
                                    "function": {
                                        "name": "ask_user",
                                        "arguments": json.dumps({"text": "Upload screenshot and PDF"}),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ask_turn_model)) as http1:
        w1 = Worker(store, ChatModel(http1), Adapter(http1).call)
        assert await w1.once()

    waiting_detail = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert waiting_detail["status"] == "waiting"
    qid = waiting_detail["question_id"]

    # Member replies to waiting ask_user WITH PNG and PDF attachments!
    up_png = admin_c.post(
        "/api/uploads?name=badge.png",
        content=_make_png_bytes(48, 32),
        headers={"Content-Type": "image/png"},
    ).json()
    up_pdf = admin_c.post(
        "/api/uploads?name=manual.pdf",
        content=_make_pdf_bytes(pages=2),
        headers={"Content-Type": "application/pdf"},
    ).json()

    ans_resp = admin_c.post(
        f"/api/threads/{t1['thread_id']}/messages",
        json={
            "text": "Here are both files",
            "request_id": "req-mm-ans",
            "question_id": qid,
            "attachment_ids": [up_png["id"], up_pdf["id"]],
        },
    )
    assert ans_resp.status_code == 200

    # Fresh Worker B resumes after "Worker restart":
    # 1) Sees exact virtual paths in ask_user ToolMessage despite ls/glob/grep being OFF!
    # 2) Calls read_file on PNG and PDF
    # 3) On next model call: Primary receives ephemeral image_url + file blocks; first rejects PDF format with 400 ->
    #    MeteredChatModel retries once without the rejected PDF binary block (keeping image_url + limitation note)!
    model_payloads: list[tuple[str, dict[str, Any]]] = []
    pdf_rejected_once = False

    def resume_model(request: httpx.Request) -> httpx.Response:
        nonlocal pdf_rejected_once
        body = json.loads(request.content)
        host = request.url.host or ""
        model_payloads.append((host, body))
        dumped_msgs = json.dumps(body["messages"])
        if len(model_payloads) == 1:
            # Verify attachment paths were delivered inside ask_user's resumed ToolMessage!
            png_path = f"/attachments/{up_png['id']}/source.png"
            pdf_path = f"/attachments/{up_pdf['id']}/source.pdf"
            assert png_path in dumped_msgs
            assert pdf_path in dumped_msgs
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-read-mm",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call-rf-png",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"file_path": png_path}),
                                        },
                                    },
                                    {
                                        "id": "call-rf-pdf",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"file_path": pdf_path}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 15, "total_tokens": 55},
                },
            )
        if not pdf_rejected_once:
            # Assert both image_url and PDF file blocks reached multimodal Primary on first attempt
            assert "data:image/png;base64," in dumped_msgs
            assert "data:application/pdf;base64," in dumped_msgs
            pdf_rejected_once = True
            return httpx.Response(
                400,
                json={"error": {"message": "Invalid content block type 'file' for application/pdf"}},
            )
        # Second attempt after 400 format rejection: single text-only retry with zero binary resent!
        assert "data:application/pdf;base64," not in dumped_msgs
        assert "data:image/png;base64," not in dumped_msgs
        assert dumped_msgs.count("[Media input unavailable") == 2
        return httpx.Response(
            200,
            json={
                "id": "cmpl-mm-done",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "Screenshot read (GREEN-17); PDF requires text alternative.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 12, "total_tokens": 132},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(resume_model)) as http2:
        w2 = Worker(store, ChatModel(http2), Adapter(http2).call)
        assert await w2.once()

    done_detail = admin_c.get(f"/api/threads/{t1['thread_id']}").json()
    assert done_detail["status"] == "completed"
    assert pdf_rejected_once is True
    # Zero base64 bytes persisted in checkpoints or trace_payloads!
    with store.connection() as db:
        tp_rows = db.execute("SELECT input_delta, tool_result FROM trace_payloads").fetchall()
        assert "base64," not in json.dumps([dict(r) for r in tp_rows])
        blob_rows = db.execute("SELECT encode(blob, 'escape') AS txt FROM checkpoint_blobs").fetchall()
        assert "data:image/png;base64," not in json.dumps([dict(r) for r in blob_rows])


async def test_apply_patch_atomicity_batch_conflict_and_export_file_takeover_immutability(
    pg_dsn: str,
) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    admin_c = _login_client(store, "owner")

    csv_up = admin_c.post(
        "/api/uploads?name=totals.csv",
        content=b"item,val\nA,7\nB,11\n",
        headers={"Content-Type": "text/csv"},
    ).json()

    t_resp = admin_c.post(
        "/api/tasks",
        json={
            "text": "Read CSV, patch working files, export report, then mutate working copy",
            "request_id": "req-patch-export-1",
            "agent_id": "general",
            "attachment_ids": [csv_up["id"]],
        },
    )
    assert t_resp.status_code == 200
    task = t_resp.json()
    tid = task["thread_id"]
    csv_vpath = f"/attachments/{csv_up['id']}/source.csv"

    turn_no = 0
    seen_tool_outputs: list[str] = []

    def patch_export_model(request: httpx.Request) -> httpx.Response:
        nonlocal turn_no
        turn_no += 1
        body = json.loads(request.content)
        for m in body["messages"]:
            if m.get("role") == "tool":
                seen_tool_outputs.append(str(m.get("content") or ""))

        if turn_no == 1:
            # 1) Read CSV attachment + seed /draft.md and /obsolete.txt
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-pe-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-rf-csv",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"file_path": csv_vpath}),
                                        },
                                    },
                                    {
                                        "id": "c-wf-1",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {"file_path": "/draft.md", "content": "Total: pending\n"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-wf-2",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {"file_path": "/obsolete.txt", "content": "remove me\n"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-wf-3",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {"file_path": "/rename_me.txt", "content": "old name\n"}
                                            ),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
                },
            )
        if turn_no == 2:
            # 2) Test sibling batch_conflict: apply_patch touches /draft.md while write_file touches /draft.md AND another write_file touches /independent.txt
            #    PLUS test protected export rejection on /attachments/...!
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-pe-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-patch-conflict",
                                        "type": "function",
                                        "function": {
                                            "name": "apply_patch",
                                            "arguments": json.dumps(
                                                {
                                                    "operations": [
                                                        {
                                                            "op": "update",
                                                            "path": "/draft.md",
                                                            "hunks": [
                                                                {
                                                                    "old_text": "Total: pending",
                                                                    "new_text": "SHOULD_NOT_APPLY",
                                                                }
                                                            ],
                                                        }
                                                    ]
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-wf-overlap",
                                        "type": "function",
                                        "function": {
                                            "name": "edit_file",
                                            "arguments": json.dumps(
                                                {
                                                    "file_path": "/draft.md",
                                                    "old_string": "Total: pending",
                                                    "new_string": "Total: still pending",
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-wf-indep",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {"file_path": "/independent.txt", "content": "kept\n"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-exp-denied",
                                        "type": "function",
                                        "function": {
                                            "name": "export_file",
                                            "arguments": json.dumps({"path": csv_vpath}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75},
                },
            )
        if turn_no == 3:
            # 3) Clean atomic 4-op apply_patch (add /summary.md, update /draft.md -> 18, move /rename_me.txt -> /renamed.txt, delete /obsolete.txt)
            #    followed in the SAME batch by export_file("/draft.md")!
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-pe-3",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-patch-4op",
                                        "type": "function",
                                        "function": {
                                            "name": "apply_patch",
                                            "arguments": json.dumps(
                                                {
                                                    "operations": [
                                                        {
                                                            "op": "add",
                                                            "path": "/summary.md",
                                                            "content": "# Summary\nSum = 18\n",
                                                        },
                                                        {
                                                            "op": "update",
                                                            "path": "/draft.md",
                                                            "hunks": [
                                                                {
                                                                    "old_text": "Total: still pending",
                                                                    "new_text": "Total: 18",
                                                                }
                                                            ],
                                                        },
                                                        {
                                                            "op": "move",
                                                            "source": "/rename_me.txt",
                                                            "destination": "/renamed.txt",
                                                            "hunks": [
                                                                {
                                                                    "old_text": "old name",
                                                                    "new_text": "new name",
                                                                }
                                                            ],
                                                        },
                                                        {
                                                            "op": "delete",
                                                            "path": "/obsolete.txt",
                                                        },
                                                    ]
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-exp-valid",
                                        "type": "function",
                                        "function": {
                                            "name": "export_file",
                                            "arguments": json.dumps({"path": "/draft.md"}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 70, "completion_tokens": 30, "total_tokens": 100},
                },
            )
        if turn_no == 4:
            # 4) Mutate working /draft.md AFTER export_file to prove exported snapshot remains immutable ("Total: 18")!
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-pe-4",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c-edit-after",
                                        "type": "function",
                                        "function": {
                                            "name": "edit_file",
                                            "arguments": json.dumps(
                                                {
                                                    "file_path": "/draft.md",
                                                    "old_string": "Total: 18",
                                                    "new_string": "Total: 999 (working copy changed)",
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "c-ls-verify",
                                        "type": "function",
                                        "function": {
                                            "name": "ls",
                                            "arguments": json.dumps({"path": "/"}),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 20, "total_tokens": 110},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmpl-pe-5",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Report exported with 18!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(patch_export_model)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once()

    detail = admin_c.get(f"/api/threads/{tid}").json()
    assert detail["status"] == "completed"
    joined_tools = "\n".join(seen_tool_outputs)
    assert "batch_conflict" in joined_tools
    assert "/obsolete.txt" not in seen_tool_outputs[-1]
    assert "/renamed.txt" in seen_tool_outputs[-1]
    assert "/summary.md" in seen_tool_outputs[-1]
    assert "/independent.txt" in seen_tool_outputs[-1]

    # Verify exactly ONE export_file delivery exists and its downloaded content is still "Total: 18\n"!
    exports = detail.get("exports") or [
        f for f in detail.get("files", ()) if f.get("role") == "export"
    ]
    assert len(exports) == 1
    exp_id = exports[0]["id"]
    dl_exp = admin_c.get(f"/api/threads/{tid}/files/{exp_id}")
    assert dl_exp.status_code == 200
    assert dl_exp.text.strip() == "Total: 18"

    # Also verify pre-upgrade collision-free mount prefix resolution when state["files"] occupies /attachments/legacy.txt
    with store.connection(True) as db:
        t2 = store.enqueue(
            {"id": "owner", "ws": "workspace"},
            "Legacy prefix test",
            "req-legacy-prefix",
            agent="general",
            transaction=db,
        )
    from agentos.thread_files import resolve_task_mount_prefixes

    att_root, gen_root = resolve_task_mount_prefixes(
        store,
        t2["id"],
        existing_state_paths={"/attachments/legacy.txt", "/generated/old.png"},
    )
    assert att_root != "/attachments" and att_root.startswith("/__agentos_attachments_")
    assert gen_root != "/generated" and gen_root.startswith("/__agentos_generated_")
    # Subsequent call returns the exact persisted prefixes!
    assert resolve_task_mount_prefixes(store, t2["id"]) == (att_root, gen_root)
    assert jsonb is not None


@pytest.mark.asyncio
async def test_parallel_delegation_and_main_interrupt_attachment_manifest_permissions(
    pg_dsn: str,
) -> None:
    """GT-C3: Parallel delegates and simultaneous main ask_user resolve each interrupt's own pinned read_file permission."""
    store = Store(Settings(pg_dsn, "owner", "testing-secret"))
    store.initialize()
    app = create_app(store)
    headers = {"X-Workspace-Request": "1"}
    admin_c = TestClient(app, headers=headers)
    admin_c.post("/api/login", json={"username": "owner", "password": "testing-secret"})

    async def _run_case(
        *,
        case_tag: str,
        main_read: bool,
        alpha_read: bool,
        beta_read: bool,
        asking_sub: str,
        also_main_ask: bool,
    ) -> tuple[list[str], list[str]]:
        alpha = admin_c.post(
            "/api/agents",
            json={
                "name": f"Alpha {case_tag}",
                "instructions": f"ROLE_ALPHA_{case_tag}",
                "system_tools": (["read_file", "ask_user"] if alpha_read else ["ask_user"]),
                "tools": [],
            },
        ).json()
        beta = admin_c.post(
            "/api/agents",
            json={
                "name": f"Beta {case_tag}",
                "instructions": f"ROLE_BETA_{case_tag}",
                "system_tools": (["read_file", "ask_user"] if beta_read else ["ask_user"]),
                "tools": [],
            },
        ).json()
        parent = admin_c.post(
            "/api/agents",
            json={
                "name": f"Parent {case_tag}",
                "instructions": f"ROLE_PARENT_{case_tag}",
                "system_tools": (
                    ["read_file", "task", "ask_user"] if main_read else ["task", "ask_user"]
                ),
                "tools": [],
            },
        ).json()

        from agentos.deep_graph import specialist_subagent_names

        sub_names = specialist_subagent_names([alpha, beta])
        alpha_sub = sub_names[alpha["id"]]
        beta_sub = sub_names[beta["id"]]

        sub_resumed_tools: list[str] = []
        main_resumed_tools: list[str] = []

        def model_fn(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            msgs = body["messages"]
            sys_txt = " ".join(
                str(m.get("content") or "") for m in msgs if m.get("role") == "system"
            )
            is_alpha = f"ROLE_ALPHA_{case_tag}" in sys_txt
            is_beta = f"ROLE_BETA_{case_tag}" in sys_txt
            if is_alpha or is_beta:
                who = "alpha" if is_alpha else "beta"
                if who != asking_sub:
                    return httpx.Response(
                        200,
                        json={
                            "id": f"sub-ok-{who}",
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", "content": f"{who} finished"},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
                        },
                    )
                tool_msgs = [m for m in msgs if m.get("role") == "tool"]
                if not tool_msgs:
                    return httpx.Response(
                        200,
                        json={
                            "id": f"sub-ask-{who}",
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {
                                        "role": "assistant",
                                        "content": "",
                                        "tool_calls": [
                                            {
                                                "id": f"ask-{who}-1",
                                                "type": "function",
                                                "function": {
                                                    "name": "ask_user",
                                                    "arguments": json.dumps({"text": f"Question from {who}?"}),
                                                },
                                            }
                                        ],
                                    },
                                    "finish_reason": "tool_calls",
                                }
                            ],
                            "usage": {"prompt_tokens": 10, "completion_tokens": 6, "total_tokens": 16},
                        },
                    )
                raw_tm = str(tool_msgs[-1].get("content") or "").split(
                    "\n\n[Remaining budget:", 1
                )[0]
                sub_resumed_tools.append(raw_tm)
                return httpx.Response(
                    200,
                    json={
                        "id": f"sub-done-{who}",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": f"{who} resumed done"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 15, "completion_tokens": 5, "total_tokens": 20},
                    },
                )

            # Parent scope
            parent_tools = [m for m in msgs if m.get("role") == "tool"]
            if not parent_tools:
                tcs: list[dict[str, Any]] = [
                    {
                        "id": "call-t-alpha",
                        "type": "function",
                        "function": {
                            "name": "task",
                            "arguments": json.dumps(
                                {"subagent_type": alpha_sub, "description": "run alpha"}
                            ),
                        },
                    },
                    {
                        "id": "call-t-beta",
                        "type": "function",
                        "function": {
                            "name": "task",
                            "arguments": json.dumps(
                                {"subagent_type": beta_sub, "description": "run beta"}
                            ),
                        },
                    },
                ]
                if also_main_ask:
                    tcs.append(
                        {
                            "id": "call-main-ask",
                            "type": "function",
                            "function": {
                                "name": "ask_user",
                                "arguments": json.dumps({"text": "Question from main?"}),
                            },
                        }
                    )
                return httpx.Response(
                    200,
                    json={
                        "id": "parent-t1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "", "tool_calls": tcs},
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                    },
                )
            for tm in parent_tools:
                if tm.get("tool_call_id") == "call-main-ask":
                    raw_pm = str(tm.get("content") or "").split("\n\n[Remaining budget:", 1)[0]
                    main_resumed_tools.append(raw_pm)
            return httpx.Response(
                200,
                json={
                    "id": "parent-t2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "All delegated work complete."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 6, "total_tokens": 36},
                },
            )

        t_resp = admin_c.post(
            "/api/tasks",
            json={"text": f"Start {case_tag}", "request_id": f"req-{case_tag}-1", "agent_id": parent["id"]},
        ).json()
        historical_task(store, t_resp, parent, [alpha, beta])
        tid = t_resp["thread_id"]

        async with httpx.AsyncClient(transport=httpx.MockTransport(model_fn)) as h1:
            assert await Worker(store, ChatModel(h1), Adapter(h1).call).once()

        d_wait = admin_c.get(f"/api/threads/{tid}").json()
        assert d_wait["status"] == "waiting"

        if also_main_ask:
            main_q = next(q for q in d_wait["pending_questions"] if "main" in q["text"])
            up_main = admin_c.post(
                f"/api/uploads?name=main_{case_tag}.txt",
                content=b"main attachment text\n",
                headers={**headers, "Content-Type": "text/plain"},
            ).json()
            admin_c.post(
                f"/api/threads/{tid}/messages",
                json={
                    "text": "Answer for main",
                    "question_id": main_q["question_id"],
                    "request_id": f"req-{case_tag}-main-ans",
                    "attachment_ids": [up_main["id"]],
                },
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(model_fn)) as h_m:
                assert await Worker(store, ChatModel(h_m), Adapter(h_m).call).once()
            d_wait = admin_c.get(f"/api/threads/{tid}").json()
            assert d_wait["status"] == "waiting"

        sub_q = next(q for q in d_wait["pending_questions"] if asking_sub in q["text"])
        up_sub = admin_c.post(
            f"/api/uploads?name=sub_{case_tag}.txt",
            content=b"sub attachment text\n",
            headers={**headers, "Content-Type": "text/plain"},
        ).json()
        admin_c.post(
            f"/api/threads/{tid}/messages",
            json={
                "text": f"Answer for {asking_sub}",
                "question_id": sub_q["question_id"],
                "request_id": f"req-{case_tag}-sub-ans",
                "attachment_ids": [up_sub["id"]],
            },
        )
        # Fresh Worker instance resumes the checkpoint
        async with httpx.AsyncClient(transport=httpx.MockTransport(model_fn)) as h2:
            assert await Worker(store, ChatModel(h2), Adapter(h2).call).once()

        d_done = admin_c.get(f"/api/threads/{tid}").json()
        assert d_done["status"] == "completed"
        return sub_resumed_tools, main_resumed_tools

    # Case 1: Only Alpha has read_file; Alpha finishes, Beta asks -> Beta MUST NOT receive manifest/filename!
    sub_1, _ = await _run_case(
        case_tag="c1",
        main_read=True,
        alpha_read=True,
        beta_read=False,
        asking_sub="beta",
        also_main_ask=False,
    )
    assert sub_1 == ["Answer for beta"]

    # Case 2: Only Beta has read_file; Alpha finishes, Beta asks -> Beta MUST receive attachment manifest!
    sub_2, _ = await _run_case(
        case_tag="c2",
        main_read=False,
        alpha_read=False,
        beta_read=True,
        asking_sub="beta",
        also_main_ask=False,
    )
    assert len(sub_2) == 1
    assert "[Attached files:" in sub_2[0] and "sub_c2.txt" in sub_2[0]

    # Case 3: Swapped completion order + simultaneous main ask_user (main read_file=False, Alpha read_file=True, Beta read_file=False)
    sub_3, main_3 = await _run_case(
        case_tag="c3",
        main_read=False,
        alpha_read=True,
        beta_read=False,
        asking_sub="alpha",
        also_main_ask=True,
    )
    assert main_3 == ["Answer for main"]
    assert len(sub_3) == 1
    assert "[Attached files:" in sub_3[0] and "sub_c3.txt" in sub_3[0]


@pytest.mark.asyncio
async def test_media_hydration_with_live_supplement_and_text_only_error_recovery(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GT-C4 & GT-C7:
    - GT-C4: Live supplement appended after ToolMessage still hydrates pending media once and does not replay on subsequent turns.
    - GT-C7: Mixed PNG + PDF HTTP 400/415/422 format rejection retries once pure text-only (no PNG resend), while subsequent independent reads still obey connection input_media."""
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(pg_dsn, "owner", "testing-secret"))
    store.initialize()
    app = create_app(store)
    headers = {"X-Workspace-Request": "1"}
    admin_c = TestClient(app, headers=headers)
    admin_c.post("/api/login", json={"username": "owner", "password": "testing-secret"})

    conn_resp = admin_c.post(
        "/api/model-connections",
        json={
            "name": "Vision & PDF Primary",
            "base_url": "https://mm-gtc47.model.local/v1",
            "api_key": "sk-mm-gtc47",
            "model": "mm-v1",
            "default": True,
            "context_window": 128000,
            "input_media": ["image", "pdf"],
        },
    )
    assert conn_resp.status_code in (200, 201)
    ag = admin_c.post(
        "/api/agents",
        json={
            "name": "Media Supplement Agent",
            "instructions": "Inspect media and time.",
            "system_tools": ["read_file", "current_time"],
            "tools": [],
        },
    ).json()

    # --- Part A: GT-C4 (live supplement during read_file) ---
    up_png = admin_c.post(
        "/api/uploads?name=diagram.png",
        content=_make_png_bytes(32, 32),
        headers={**headers, "Content-Type": "image/png"},
    ).json()
    png_vpath = f"/attachments/{up_png['id']}/source.png"
    t_supp = admin_c.post(
        "/api/tasks",
        json={
            "text": "Read diagram",
            "request_id": "req-gtc4-1",
            "agent_id": ag["id"],
            "attachment_ids": [up_png["id"]],
        },
    ).json()
    tid_supp = t_supp["thread_id"]
    c4_requests: list[str] = []

    def c4_model(req: httpx.Request) -> httpx.Response:
        dumped = json.dumps(json.loads(req.content)["messages"])
        c4_requests.append(dumped)
        step = len(c4_requests)
        if step == 1:
            # Enqueue same-author supplement BEFORE read_file executes so ConversationMiddleware appends HumanMessage after ToolMessage!
            store.enqueue(
                {"id": "owner", "ws": "workspace"},
                "SUPPLEMENT_CHECK_BADGE_99",
                "req-gtc4-supp",
                thread=tid_supp,
            )
            return httpx.Response(
                200,
                json={
                    "id": "c4-1",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c4-rf",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"file_path": png_vpath}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                },
            )
        if step == 2:
            return httpx.Response(
                200,
                json={
                    "id": "c4-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c4-ct",
                                        "type": "function",
                                        "function": {
                                            "name": "current_time",
                                            "arguments": json.dumps({"zone": "UTC"}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 8, "total_tokens": 88},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "c4-3",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Inspected diagram and checked UTC."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 40, "completion_tokens": 6, "total_tokens": 46},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(c4_model)) as hc4:
        assert await Worker(store, ChatModel(hc4), Adapter(hc4).call).once()

    assert len(c4_requests) == 3
    # Turn 2 received Loaded image reference, supplement once, AND hydrated PNG once!
    assert "Loaded image reference" in c4_requests[1]
    assert c4_requests[1].count("SUPPLEMENT_CHECK_BADGE_99") == 1
    assert c4_requests[1].count("data:image/png;base64,") == 1
    # Turn 3 (subsequent ordinary turn) retains supplement once in history and does NOT replay old image!
    assert c4_requests[2].count("SUPPLEMENT_CHECK_BADGE_99") == 1
    assert "data:image/png;base64," not in c4_requests[2]

    # --- Part B: GT-C7 (mixed PNG + PDF rejection across 400, 415, 422 + subsequent independent PNG read) ---
    for status_code in (400, 415, 422):
        p_up = admin_c.post(
            f"/api/uploads?name=img_{status_code}.png",
            content=_make_png_bytes(28, 28),
            headers={**headers, "Content-Type": "image/png"},
        ).json()
        d_up = admin_c.post(
            f"/api/uploads?name=doc_{status_code}.pdf",
            content=_make_pdf_bytes(pages=1),
            headers={**headers, "Content-Type": "application/pdf"},
        ).json()
        p_path = f"/attachments/{p_up['id']}/source.png"
        d_path = f"/attachments/{d_up['id']}/source.pdf"

        t_c7 = admin_c.post(
            "/api/tasks",
            json={
                "text": f"Mixed media {status_code}",
                "request_id": f"req-gtc7-{status_code}",
                "agent_id": ag["id"],
                "attachment_ids": [p_up["id"], d_up["id"]],
            },
        ).json()
        c7_reqs: list[str] = []

        def c7_model(
            req: httpx.Request,
            _code: int = status_code,
            _p: str = p_path,
            _d: str = d_path,
            _reqs: list[str] = c7_reqs,
        ) -> httpx.Response:
            dumped = json.dumps(json.loads(req.content)["messages"])
            _reqs.append(dumped)
            n = len(_reqs)
            if n == 1:
                return httpx.Response(
                    200,
                    json={
                        "id": f"c7-{_code}-1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "rf-both-1",
                                            "type": "function",
                                            "function": {
                                                "name": "read_file",
                                                "arguments": json.dumps({"file_path": _p}),
                                            },
                                        },
                                        {
                                            "id": "rf-both-2",
                                            "type": "function",
                                            "function": {
                                                "name": "read_file",
                                                "arguments": json.dumps({"file_path": _d}),
                                            },
                                        },
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32},
                    },
                )
            if n == 2:
                # First dispatch of Turn 2: both PNG and PDF binary blocks present -> reject PDF!
                assert "data:image/png;base64," in dumped
                assert "data:application/pdf;base64," in dumped
                return httpx.Response(
                    _code,
                    json={"error": {"message": "Unsupported content block type 'file' for pdf"}},
                )
            if n == 3:
                # Single recovery retry of Turn 2: strictly pure text-only (NEITHER PDF NOR PNG resent!), then request independent PNG read!
                assert "data:application/pdf;base64," not in dumped
                assert "data:image/png;base64," not in dumped
                assert dumped.count("[Media input unavailable") == 2
                return httpx.Response(
                    200,
                    json={
                        "id": f"c7-{_code}-2",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "rf-png-again",
                                            "type": "function",
                                            "function": {
                                                "name": "read_file",
                                                "arguments": json.dumps({"file_path": _p}),
                                            },
                                        }
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 8, "total_tokens": 58},
                    },
                )
            # Turn 3 after independent PNG read: connection supports image, so PNG IS hydrated!
            assert dumped.count("data:image/png;base64,") == 1
            return httpx.Response(
                200,
                json={
                    "id": f"c7-{_code}-3",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": f"Recovered cleanly after {_code}."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 6, "total_tokens": 96},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(c7_model)) as hc7:
            assert await Worker(store, ChatModel(hc7), Adapter(hc7).call).once()

        assert len(c7_reqs) == 4
        assert admin_c.get(f"/api/threads/{t_c7['thread_id']}").json()["status"] == "completed"


