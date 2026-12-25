from __future__ import annotations

import time

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from agentos import model_connections
from agentos.api import create_app
from agentos.general_tools import (
    RESERVED_MODEL_NAMES,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
    external_wire_name,
)
from agentos.store import Problem, Settings, Store
from agentos.store_types import salted_password, uid


def _login(client: TestClient, username: str = "owner", password: str = "testing-secret") -> dict:
    resp = client.post("/api/login", json={"username": username, "password": password})
    resp.raise_for_status()
    return resp.json()


@pytest.fixture
def ig_workspace(pg_dsn: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    master = Fernet.generate_key()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", master.decode())
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    store.add_member("alice", "alice-secret")
    store.add_member("bob", "bob-secret")
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces (id) VALUES ('ws_other') ON CONFLICT DO NOTHING")
        db.execute(
            "INSERT INTO users (id, ws, username, password) VALUES (%s, 'ws_other', 'foreign_owner', %s)",
            ("foreign_owner", salted_password("foreign-secret")),
        )
    try:
        with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as owner_api:
            _login(owner_api, "owner", "testing-secret")
            yield store, owner_api, master
    finally:
        store.close()


def test_schema_migration_role_aware_thread_files_and_additive_columns(
    ig_workspace,
) -> None:
    store, _api, _master = ig_workspace
    now = time.time()
    # Downgrade thread_files check constraint to the pre-change flat 5 MiB check and seed 3 rows
    with store.connection(True) as db:
        for row in db.execute(
            """SELECT c.conname
               FROM pg_constraint c
               JOIN pg_attribute a
                 ON a.attrelid = c.conrelid
                AND a.attname = 'size_bytes'
                AND NOT a.attisdropped
               WHERE c.conrelid = to_regclass(format('%I.thread_files', current_schema()))
                 AND c.contype = 'c'
                 AND a.attnum = ANY(c.conkey)"""
        ).fetchall():
            conname = str(row["conname"])
            db.execute(f'ALTER TABLE thread_files DROP CONSTRAINT "{conname}"')
        db.execute(
            "ALTER TABLE thread_files ADD CONSTRAINT legacy_size_check CHECK (size_bytes >= 0 AND size_bytes <= 5242880)"
        )
        for role, size_b in (("upload", 1024), ("generated", 2048), ("export", 2048)):
            db.execute(
                """INSERT INTO thread_files (
                       id, ws, creator, role, scope, digest, display_name, mime_type, suffix,
                       size_bytes, created, content
                   ) VALUES (%s, 'workspace', 'owner', %s, 'main', 'd', 'f.png', 'image/png', '.png', %s, %s, %s)""",
                (uid(), role, size_b, now, b"x" * 16),
            )

    # Run initialize_schema() twice idempotently
    store.initialize_schema()
    store.initialize_schema()

    with store.connection() as db:
        cols = {
            (str(r["table_name"]), str(r["column_name"]))
            for r in db.execute(
                """SELECT table_name, column_name
                   FROM information_schema.columns
                   WHERE table_schema = current_schema()
                     AND (
                         (table_name = 'model_connection_revisions' AND column_name = 'kind')
                         OR (table_name = 'version_reasoning_policy' AND column_name IN ('image_connection', 'max_image_calls'))
                         OR (table_name = 'runs' AND column_name = 'image_calls_reserved')
                     )"""
            ).fetchall()
        }
        assert cols == {
            ("model_connection_revisions", "kind"),
            ("version_reasoning_policy", "image_connection"),
            ("version_reasoning_policy", "max_image_calls"),
            ("runs", "image_calls_reserved"),
        }

    # Verify role-aware size constraint: upload <= 5 MiB, generated/export <= 15 MiB
    with pytest.raises(psycopg.errors.CheckViolation), store.connection(True) as db:
        db.execute(
            """INSERT INTO thread_files (
                   id, ws, creator, role, scope, digest, display_name, mime_type, suffix,
                   size_bytes, created, content
               ) VALUES (%s, 'workspace', 'owner', 'upload', 'main', 'd', 'big.png', 'image/png', '.png', %s, %s, %s)""",
            (uid(), 5_242_881, now, b"x"),
        )

    with store.connection(True) as db:
        for role in ("generated", "export"):
            db.execute(
                """INSERT INTO thread_files (
                       id, ws, creator, role, scope, digest, display_name, mime_type, suffix,
                       size_bytes, created, content
                   ) VALUES (%s, 'workspace', 'owner', %s, 'main', 'd', 'ok15.png', 'image/png', '.png', %s, %s, %s)""",
                (uid(), role, 15_728_640, now, b"x"),
            )

    with pytest.raises(psycopg.errors.CheckViolation), store.connection(True) as db:
        db.execute(
            """INSERT INTO thread_files (
                   id, ws, creator, role, scope, digest, display_name, mime_type, suffix,
                   size_bytes, created, content
               ) VALUES (%s, 'workspace', 'owner', 'generated', 'main', 'd', 'too_big.png', 'image/png', '.png', %s, %s, %s)""",
            (uid(), 15_728_641, now, b"x"),
        )


def test_image_connection_kind_validation_historical_lock_and_pinning(
    ig_workspace,
) -> None:
    store, api, _master = ig_workspace

    # Exact 22 system tools & reserved generate_image wire name
    assert len(SYSTEM_TOOL_NAMES) == 22
    assert len(SYSTEM_TOOL_DEFINITIONS) == 22
    assert "generate_image" not in SYSTEM_TOOL_NAMES
    assert "generate_image" in RESERVED_MODEL_NAMES
    assert external_wire_name("generate_image").startswith("agentos_wheel_")
    assert external_wire_name("mcp_123456abcdef") == "mcp_123456abcdef"

    # Seed foreign workspace image connection
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO model_connections (id, ws, current_revision) VALUES ('foreign_nano', 'ws_other', 0)"
        )
        rev_f = db.execute(
            """INSERT INTO model_connection_revisions (
                   connection, name, kind, protocol, base_url, model, context_window, input_media
               ) VALUES ('foreign_nano', 'Foreign Nano', 'image', 'gemini', 'http://127.0.0.1:18980/gemini-f', 'gemini-2.5-flash-image', 128000, '[]'::jsonb)
               RETURNING revision"""
        ).fetchone()
        assert rev_f is not None
        db.execute(
            "UPDATE model_connections SET current_revision = %s WHERE id = 'foreign_nano'",
            (rev_f["revision"],),
        )

    # Create Local Chat (default=True), Backup Chat, and Nano Banana Studio (kind="image")
    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image", "pdf_text"],
            "default": True,
        },
    )
    assert local_chat.status_code == 200
    local_chat_id = local_chat.json()["id"]
    assert local_chat.json()["kind"] == "chat"

    backup_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Backup Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai-backup/v1",
            "model": "gpt-5.4-mini",
            "input_media": [],
            "default": False,
        },
    )
    assert backup_chat.status_code == 200
    backup_chat_id = backup_chat.json()["id"]

    nano_resp = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Banana",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": [],
            "input_rate": 0.30,
            "cached_rate": 0.075,
            "output_rate": 30.0,
            "api_key": "SYNTHETIC_IG_KEY_1",
        },
    )
    assert nano_resp.status_code == 200
    nano = nano_resp.json()
    nano_id = nano["id"]
    assert nano["kind"] == "image"
    assert nano["input_media"] == []
    assert "SYNTHETIC_IG_KEY_1" not in nano_resp.text

    # Rename Nano Banana without resending kind or protocol -> preserves kind="image" and secret
    renamed = api.put(
        f"/api/model-connections/{nano_id}",
        json={
            "name": "Nano Banana Studio",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
        },
    )
    assert renamed.status_code == 200
    assert renamed.json()["kind"] == "image"
    assert renamed.json()["protocol"] == "gemini"
    assert renamed.json()["configured"] is True

    # Invalid kind="image" creation/update attempts -> HTTP 422
    for bad_body in (
        {
            "name": "Bad OpenAI Img",
            "kind": "image",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-image",
        },
        {
            "name": "Bad Anthropic Img",
            "kind": "image",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "model": "claude",
        },
        {
            "name": "Bad Default Img",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "default": True,
        },
        {
            "name": "Bad PDF Img",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": ["pdf"],
        },
        {
            "name": "Bad PDFText Img",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": ["pdf_text"],
        },
        {
            "name": "Bad Video Kind",
            "kind": "video",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "veo",
        },
    ):
        assert api.post("/api/model-connections", json=bad_body).status_code == 422

    # Cannot flip workspace default Local Chat to kind="image"
    flip_default = api.put(
        f"/api/model-connections/{local_chat_id}",
        json={
            "name": "Local Chat",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "default": False,
        },
    )
    assert flip_default.status_code == 422
    assert flip_default.json()["error"] == "connection_in_use_for_chat"

    # Cannot bind kind="image" connection as conversational primary or fallback, or chat/foreign/unknown as image
    for bad_agent in (
        {"name": "Bad1", "instructions": "hi", "model_connection": nano_id},
        {"name": "Bad2", "instructions": "hi", "fallback_model_connection": nano_id},
        {"name": "Bad3", "instructions": "hi", "image_model_connection": local_chat_id},
        {"name": "Bad4", "instructions": "hi", "image_model_connection": "unknown_conn"},
        {"name": "Bad5", "instructions": "hi", "image_model_connection": "foreign_nano"},
        {
            "name": "Bad6",
            "instructions": "hi",
            "image_model_connection": nano_id,
            "capability_groups": ["files_read", "conversation"],
        },
        {
            "name": "Bad7",
            "instructions": "hi",
            "image_model_connection": nano_id,
            "capability_groups": ["conversation"],
        },
        {"name": "Bad8", "instructions": "hi", "image_model_connection": nano_id, "max_image_calls": 0},
        {"name": "Bad9", "instructions": "hi", "image_model_connection": nano_id, "max_image_calls": 99},
    ):
        assert api.post("/api/agents", json=bad_agent).status_code == 422

    # Create Visual Designer v1 -> partial update v2 (preserves image_model_connection & max_image_calls=6) -> clear on v3
    v1_resp = api.post(
        "/api/agents",
        json={
            "name": "Visual Designer",
            "instructions": "Design visuals v1",
            "model_connection": local_chat_id,
            "fallback_model_connection": backup_chat_id,
            "image_model_connection": nano_id,
            "max_image_calls": 6,
        },
    )
    assert v1_resp.status_code == 200
    vd = v1_resp.json()
    vd_id = vd["id"]
    assert vd["version"] == 1
    assert vd["image_model_connection"] == nano_id
    assert vd["max_image_calls"] == 6

    # Start v1 task and confirm run_model_bindings pins stage='image_gen'
    t_v1 = api.post(
        "/api/tasks",
        json={"text": "Draw skyline", "request_id": "req-ig01-v1", "agent_id": vd_id},
    )
    assert t_v1.status_code == 200
    v1_task_id = t_v1.json()["id"]

    # Partial update v2 (only instructions) -> preserves image_model_connection & max_image_calls=6
    v2_resp = api.put(
        f"/api/agents/{vd_id}",
        json={"name": "Visual Designer", "instructions": "Design visuals v2"},
    )
    assert v2_resp.status_code == 200
    assert v2_resp.json()["version"] == 2
    assert v2_resp.json()["image_model_connection"] == nano_id
    assert v2_resp.json()["fallback_model_connection"] == backup_chat_id
    assert v2_resp.json()["max_image_calls"] == 6

    # Unchanged save does NOT bump version
    v2_same = api.put(
        f"/api/agents/{vd_id}",
        json={"name": "Visual Designer", "instructions": "Design visuals v2"},
    )
    assert v2_same.status_code == 200
    assert v2_same.json()["version"] == 2

    # Clear both fallback_model_connection and image_model_connection on v3
    v3_resp = api.put(
        f"/api/agents/{vd_id}",
        json={
            "name": "Visual Designer",
            "instructions": "Design visuals v3",
            "fallback_model_connection": None,
            "image_model_connection": None,
        },
    )
    assert v3_resp.status_code == 200
    assert v3_resp.json()["version"] == 3
    assert v3_resp.json()["image_model_connection"] is None
    assert v3_resp.json()["fallback_model_connection"] is None

    # Historical version protection: v1/v2 STILL reference Backup Chat and Nano Banana Studio!
    flip_backup = api.put(
        f"/api/model-connections/{backup_chat_id}",
        json={
            "name": "Backup Chat",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
        },
    )
    assert flip_backup.status_code == 422
    assert flip_backup.json()["error"] == "connection_in_use_for_chat"

    flip_nano = api.put(
        f"/api/model-connections/{nano_id}",
        json={
            "name": "Nano Banana Studio",
            "kind": "chat",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
        },
    )
    assert flip_nano.status_code == 422
    assert flip_nano.json()["error"] == "connection_in_use_for_image"

    # Non-admin alice can read GET /api/models (with kind="image" and 0 secrets) but gets 403 on mutations
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as alice_api:
        _login(alice_api, "alice", "alice-secret")
        models_alice = alice_api.get("/api/models")
        assert models_alice.status_code == 200
        assert "SYNTHETIC_IG_KEY_1" not in models_alice.text
        nano_alice = next(m for m in models_alice.json() if m["id"] == nano_id)
        assert nano_alice["kind"] == "image"
        assert (
            alice_api.put(
                f"/api/model-connections/{nano_id}",
                json={
                    "name": "Hack",
                    "base_url": "http://127.0.0.1:18980/gemini-img",
                    "model": "gemini-2.5-flash-image",
                },
            ).status_code
            == 403
        )
        assert (
            alice_api.put(
                f"/api/agents/{vd_id}",
                json={"name": "Visual Designer", "instructions": "hack"},
            ).status_code
            == 403
        )

    # Re-bind image_model_connection on v4 and verify Router bind_route ALSO pins stage='image_gen'
    v4_resp = api.put(
        f"/api/agents/{vd_id}",
        json={
            "name": "Visual Designer",
            "instructions": "Design visuals v4",
            "image_model_connection": nano_id,
            "max_image_calls": 8,
        },
    )
    assert v4_resp.status_code == 200
    assert v4_resp.json()["version"] == 4

    # Edit Nano Banana Studio output_rate to 45.0 -> confirm v1 task's Run keeps pre-edit revision!
    with store.connection() as db:
        v1_run = db.execute("SELECT id FROM runs WHERE task = %s", (v1_task_id,)).fetchone()
        assert v1_run is not None
        pinned_before = model_connections.binding(db, str(v1_run["id"]), "image_gen")
        assert pinned_before["revision"] is not None
        assert pinned_before["model"] == "gemini-2.5-flash-image"

    rate_edit = api.put(
        f"/api/model-connections/{nano_id}",
        json={
            "name": "Nano Banana Studio",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "output_rate": 45.0,
        },
    )
    assert rate_edit.status_code == 200

    with store.connection() as db:
        pinned_after = model_connections.binding(db, str(v1_run["id"]), "image_gen")
        assert pinned_after["revision"] == pinned_before["revision"]

    # Unassigned task routed via Store.bind_route -> pins latest Nano revision on stage='image_gen'
    routed_task = api.post(
        "/api/tasks",
        json={"text": "Route me to designer", "request_id": "req-ig01-route"},
    )
    assert routed_task.status_code == 200
    claimed = None
    while True:
        c = store.claim()
        assert c is not None
        if c["task"] == routed_task.json()["id"]:
            claimed = c
            break
    cand = next(c for c in claimed["candidates"] if c["id"] == vd_id)
    assert store.bind_route(claimed, cand) is True
    assert claimed["image_model_connection"] == nano_id
    assert claimed["max_image_calls"] == 8
    with store.connection() as db:
        routed_img_bind = model_connections.binding(db, str(claimed["id"]), "image_gen")
        assert routed_img_bind["revision"] is not None
        assert routed_img_bind["revision"] != pinned_before["revision"]

    # Defense-in-depth: corrupting kind on an explicitly bound connection fails closed in resolve/bind
    with store.connection(True) as db:
        db.execute(
            "UPDATE model_connection_revisions SET kind = 'chat' WHERE revision = %s",
            (routed_img_bind["revision"],),
        )
        with pytest.raises(Problem) as exc_info:
            model_connections.bind(
                db,
                str(claimed["id"]),
                "agent",
                {"revision": None, "model": "gpt-5.4"},
                agent=vd_id,
                version=4,
            )
        assert exc_info.value.status == 422
        assert exc_info.value.code == "invalid_model_connection_kind"


def _make_png_bytes(
    width: int = 8,
    height: int = 8,
    color: tuple[int, int, int] = (40, 120, 200),
    exact_size: int | None = None,
) -> bytes:
    import io
    import struct
    import zlib

    from PIL import Image

    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="PNG")
    base = buf.getvalue()
    if exact_size is None:
        return base
    assert exact_size >= len(base) + 12
    pad_len = exact_size - len(base) - 12
    chunk_type = b"prIv"
    chunk_data = b"A" * pad_len
    crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
    ancillary = struct.pack(">I", len(chunk_data)) + chunk_type + chunk_data + struct.pack(">I", crc)
    # Insert ancillary chunk right before trailing 12-byte IEND chunk
    out = base[:-12] + ancillary + base[-12:]
    assert len(out) == exact_size
    return out


def _parse_tool_json(raw_content: object) -> dict:
    import json

    if hasattr(raw_content, "content"):
        raw_content = raw_content.content
    if isinstance(raw_content, list):
        txt = "".join(
            str(b.get("text", ""))
            for b in raw_content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    else:
        txt = str(raw_content)
    txt = txt.split("\n\n[Remaining budget:", 1)[0].strip()
    return dict(json.loads(txt))


def _openai_chat_reply(content: str = "Done.", tool_calls: list[dict] | None = None) -> dict:
    msg: dict = {"role": "assistant", "content": content}
    finish = "stop"
    if tool_calls:
        msg["tool_calls"] = [
            {
                "id": tc["id"],
                "type": "function",
                "function": {
                    "name": tc["name"],
                    "arguments": __import__("json").dumps(tc["args"]),
                },
            }
            for tc in tool_calls
        ]
        finish = "tool_calls"
    return {
        "id": f"chatcmpl-{uid()}",
        "object": "chat.completion",
        "model": "gpt-5.4",
        "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
        "usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42},
    }


def _gemini_img_reply(
    img_bytes: bytes | None,
    *,
    mime_type: str = "image/png",
    text_note: str | None = "Synthesized raster output.",
    finish_reason: str = "STOP",
    usage: dict | None = None,
) -> dict:
    import base64

    parts: list[dict] = []
    if text_note:
        parts.append({"text": text_note})
    if img_bytes is not None:
        parts.append(
            {
                "inlineData": {
                    "mimeType": mime_type,
                    "data": base64.b64encode(img_bytes).decode("ascii"),
                }
            }
        )
    cand: dict = {"finishReason": finish_reason}
    if parts:
        cand["content"] = {"role": "model", "parts": parts}
    out: dict = {"candidates": [cand]}
    if usage is not None:
        out["usageMetadata"] = usage
    else:
        out["usageMetadata"] = {
            "promptTokenCount": 64,
            "candidatesTokenCount": 1290,
            "totalTokenCount": 1354,
        }
    return out


async def test_dynamic_tool_exposure_forged_rejection_wheel_mcp_coexistence_and_context(
    ig_workspace,
) -> None:
    import hashlib
    import json

    import httpx

    from agentos import image_generation
    from agentos.runtime import ChatModel, Worker

    assert image_generation is not None
    store, api, _master = ig_workspace

    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image", "pdf_text"],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Banana Studio",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": [],
            "api_key": "SYNTHETIC_IG_KEY_CTX",
        },
    ).json()

    # Seed 8 MCP operations (one with name="generate_image", id="mcp_genimg1") to activate lazy MCP
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_servers (id, ws, name, url, auth, deleted)
               VALUES ('srv_design', 'workspace', 'Design MCP', 'http://127.0.0.1:18980/mcp', 'none', FALSE)"""
        )
        mcp_ids: list[str] = []
        for idx in range(8):
            tid = "mcp_genimg1" if idx == 0 else f"mcp_op_{idx}"
            rname = "generate_image" if idx == 0 else f"design_op_{idx}"
            mcp_ids.append(tid)
            db.execute(
                """INSERT INTO mcp_tools (id, server, name, description, schema, read_only, active)
                   VALUES (%s, 'srv_design', %s, %s, %s, TRUE, TRUE)""",
                (
                    tid,
                    rname,
                    f"Remote MCP operation {rname}",
                    psycopg.types.json.Jsonb({"type": "object", "properties": {}}),
                ),
            )

    wheel_plugins = {
        "generate_image": {
            "name": "generate_image",
            "package": "custom-wheel-img",
            "version": "1.0.0",
            "description": "Custom Python wheel named generate_image",
            "parameters": {
                "type": "object",
                "properties": {"label": {"type": "string"}},
                "required": ["label"],
            },
            "read_only": True,
        }
    }
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO plugin_wheels (digest, name, version, filename, content, published)
               VALUES ('whl_digest_genimg', 'custom-wheel-img', '1.0.0', 'custom_wheel_img-1.0.0-py3-none-any.whl', %s, TRUE)""",
            (b"PK",),
        )
        db.execute(
            """INSERT INTO plugin_tools (id, digest, definition)
               VALUES ('generate_image', 'whl_digest_genimg', %s)""",
            (psycopg.types.json.Jsonb(wheel_plugins["generate_image"]),),
        )
        db.execute(
            """INSERT INTO plugin_workers (worker_id, instance, phase, last_seen)
               VALUES ('w1', 'inst1', 'active', %s)""",
            (time.time(),),
        )
        db.execute(
            "INSERT INTO plugin_instances (worker_id, instance) VALUES ('w1', 'inst1')"
        )
        db.execute(
            """INSERT INTO plugin_installs (digest, worker_id, instance, target, status)
               VALUES ('whl_digest_genimg', 'w1', 'inst1', TRUE, 'ready')"""
        )
    wheel_wire = "agentos_wheel_" + hashlib.sha256(b"generate_image").hexdigest()[:48]
    wheel_calls: list[tuple[str, dict]] = []

    async def run_plugin_tool(name: str, args: dict) -> object:
        wheel_calls.append((name, dict(args)))
        return {"wheel_executed": True, "label": args.get("label")}

    # Create Visual Designer v2 (bound to Nano, max_image_calls=6, wheel + 8 MCP tools) and peer Security Reviewer (unbound)
    sec_peer = api.post(
        "/api/agents",
        json={"name": "Security Reviewer", "instructions": "Review security."},
    ).json()
    perf_peer = api.post(
        "/api/agents",
        json={"name": "Perf Reviewer", "instructions": "Review perf."},
    ).json()

    vd_v1 = api.post(
        "/api/agents",
        json={
            "name": "Visual Designer",
            "instructions": "Design visuals v1",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 6,
            "tools": ["generate_image", *mcp_ids],
        },
    ).json()
    vd_v2 = api.put(
        f"/api/agents/{vd_v1['id']}",
        json={"name": "Visual Designer", "instructions": "Design visuals v2"},
    ).json()
    assert vd_v2["version"] == 2
    assert vd_v2["max_image_calls"] == 6

    # Start multi-Agent thread on v2 (active @visual-designer + @security-reviewer, removed @perf-reviewer)
    t_team = api.post(
        "/api/tasks",
        json={
            "text": "Check tools and generate 1 image",
            "request_id": "req-ig02-team",
            "agent_id": vd_v2["id"],
            "agent_ids": [vd_v2["id"], sec_peer["id"], perf_peer["id"]],
        },
    ).json()
    # Remove perf_peer from active roster before claiming
    assert (
        api.delete(f"/api/threads/{t_team['thread_id']}/agents/{perf_peer['id']}").status_code
        == 200
    )

    # Also publish v3 clearing image_model_connection while keeping wheel "generate_image" & MCP "mcp_genimg1"
    vd_v3 = api.put(
        f"/api/agents/{vd_v1['id']}",
        json={
            "name": "Visual Designer",
            "instructions": "Design visuals v3 unbound",
            "image_model_connection": None,
        },
    ).json()
    assert vd_v3["version"] == 3
    t_v3 = api.post(
        "/api/tasks",
        json={
            "text": "Forged call test on v3 parent",
            "request_id": "req-ig02-v3-p",
            "agent_id": vd_v3["id"],
        },
    ).json()
    t_v3_child = api.post(
        "/api/tasks",
        json={
            "text": "Forged call test on v3 child",
            "request_id": "req-ig02-v3-c",
            "agent_id": vd_v3["id"],
        },
    ).json()

    png_small = _make_png_bytes(4, 4)
    gemini_reqs: list[dict] = []
    chat_offered_by_turn: list[set[str]] = []

    team_turn = 0

    def mock_handler(request: httpx.Request) -> httpx.Response:
        nonlocal team_turn
        if request.url.path.startswith("/gemini-img/"):
            gemini_reqs.append(
                {
                    "path": request.url.path,
                    "headers": dict(request.headers),
                    "body": json.loads(request.content),
                }
            )
            return httpx.Response(200, json=_gemini_img_reply(png_small))

        body = json.loads(request.content)
        tools_offered = {t["function"]["name"] for t in body.get("tools", ())}
        chat_offered_by_turn.append(tools_offered)
        msgs = body.get("messages", [])
        user_texts = " ".join(
            str(m.get("content", "")) for m in msgs if m.get("role") == "user"
        )

        # Thread v3 (unbound): forge generate_image in parent and separately in general-purpose child!
        if "Forged call test on v3 parent" in user_texts:
            tool_msgs = [m for m in msgs if m.get("role") == "tool"]
            if not tool_msgs:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "forge-p-1",
                                "name": "generate_image",
                                "args": {"prompt": "forged parent"},
                            }
                        ],
                    ),
                )
            assert "not a valid tool" in str(tool_msgs[-1]["content"])
            return httpx.Response(200, json=_openai_chat_reply("Forged parent attempt rejected."))

        if "Forged call test on v3 child" in user_texts:
            tool_msgs = [m for m in msgs if m.get("role") == "tool"]
            if not tool_msgs:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "task-c-1",
                                "name": "task",
                                "args": {
                                    "subagent_type": "general-purpose",
                                    "description": "Child forged call marker",
                                },
                            }
                        ],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply("Forged child attempt rejected."))

        if "Child forged call marker" in user_texts:
            tool_msgs = [m for m in msgs if m.get("role") == "tool"]
            if not tool_msgs:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "forge-c-1",
                                "name": "generate_image",
                                "args": {"prompt": "forged child"},
                            }
                        ],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply(f"Child got: {tool_msgs[-1]['content']}"))

        # Thread team (bound v2):
        if "generate_image" not in tools_offered:
            return httpx.Response(200, json=_openai_chat_reply('{"stages":[["visual-designer"]]}'))
        team_turn += 1
        if team_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {"id": "ts-1", "name": "tool_search", "args": {"query": "image"}},
                        {
                            "id": "gen-1",
                            "name": "generate_image",
                            "args": {"prompt": "Minimalist icon", "aspect_ratio": "1:1"},
                        },
                        {
                            "id": "whl-1",
                            "name": wheel_wire,
                            "args": {"label": "wheel-coexist"},
                        },
                    ],
                ),
            )
        if team_turn == 2:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "ci-1", "name": "context_info", "args": {}}],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("All checks done."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as http:
        worker = Worker(store, ChatModel(http, wheel_plugins), run_plugin_tool)
        while await worker.once(("w1", "inst1")):
            pass

    # Verify v2 bound thread results
    d_team = store.thread({"id": "owner", "ws": "workspace"}, t_team["thread_id"])
    assert d_team["status"] == "completed"
    assert len(gemini_reqs) == 1
    assert len(wheel_calls) == 1
    assert any("generate_image" in s and wheel_wire in s for s in chat_offered_by_turn)

    # Verify v3 unbound threads rejected forged parent & child generate_image calls with 0 extra Gemini/wheel runs!
    d_v3 = store.thread({"id": "owner", "ws": "workspace"}, t_v3["thread_id"])
    d_v3_c = store.thread({"id": "owner", "ws": "workspace"}, t_v3_child["thread_id"])
    assert d_v3["status"] in ("failed", "completed")
    assert d_v3_c["status"] in ("failed", "completed")
    if d_v3["status"] == "failed":
        assert d_v3["messages"][-1]["text"] == "invalid_tool"
    assert len(gemini_reqs) == 1  # Still only the 1 call from v2!
    assert len(wheel_calls) == 1  # Wheel was NOT invoked by forged bare "generate_image"!

    # Inspect context_info output from checkpoint / tool_calls
    ci_calls = [c for c in d_team["calls"] if c["name"] == "context_info"]
    assert len(ci_calls) == 1
    assert "SYNTHETIC_IG_KEY_CTX" not in json.dumps(d_team)
    with store.connection() as db:
        r_team = db.execute(
            "SELECT image_calls_reserved FROM runs WHERE task = %s AND agent_id = %s ORDER BY seq LIMIT 1",
            (t_team["id"], vd_v2["id"]),
        ).fetchone()
        assert r_team is not None
        assert int(r_team["image_calls_reserved"]) == 1


async def test_source_images_media_gate_ordered_multi_edit_and_bidirectional_roster_isolation(
    ig_workspace,
) -> None:
    import base64
    import hashlib
    import json

    import httpx

    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace

    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image", "pdf_text"],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Banana Studio",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": [],
            "api_key": "SYNTHETIC_IG_KEY_EDIT",
        },
    ).json()

    vd = api.post(
        "/api/agents",
        json={
            "name": "Visual Designer",
            "instructions": "Edit visuals.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()
    brand = api.post(
        "/api/agents",
        json={
            "name": "Brand Illustrator",
            "instructions": "Illustrate brand.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()

    # Upload product.png and notes.pdf
    prod_bytes = _make_png_bytes(10, 10, (200, 30, 30))
    d_att = hashlib.sha256(prod_bytes).hexdigest()
    up_png = api.post(
        "/api/uploads?name=product.png",
        content=prod_bytes,
        headers={"Content-Type": "image/png"},
    ).json()
    import io

    from pypdf import PdfWriter

    pdf_buf = io.BytesIO()
    pw = PdfWriter()
    pw.add_blank_page(width=100, height=100)
    pw.write(pdf_buf)
    up_pdf = api.post(
        "/api/uploads?name=notes.pdf",
        content=pdf_buf.getvalue(),
        headers={"Content-Type": "application/pdf"},
    ).json()

    # Foreign thread upload
    up_foreign = api.post(
        "/api/uploads?name=foreign.png",
        content=_make_png_bytes(6, 6, (10, 10, 10)),
        headers={"Content-Type": "image/png"},
    ).json()
    t_foreign = api.post(
        "/api/tasks",
        json={
            "text": "Foreign thread",
            "request_id": "req-ig04-foreign",
            "agent_id": vd["id"],
            "attachment_ids": [up_foreign["id"]],
        },
    ).json()
    assert t_foreign["id"]

    # Step 1: Pinned Run with input_media=[] rejects source_images (even after mid-run admin edit!) while text-only succeeds
    t_edit = api.post(
        "/api/tasks",
        json={
            "text": "Step1 media gate",
            "request_id": "req-ig04-s1",
            "agent_id": vd["id"],
            "attachment_ids": [up_png["id"], up_pdf["id"]],
        },
    ).json()

    # Seed an unattributed orphan.png (run=NULL, role='generated', scope='main') in t_edit
    orphan_id = uid()
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO thread_files (
                   id, ws, creator, task, run, role, scope, digest, display_name,
                   mime_type, suffix, width, height, size_bytes, created, content
               ) VALUES (%s, 'workspace', 'owner', %s, NULL, 'generated', 'main', 'd_orph', 'orphan.png', 'image/png', '.png', 4, 4, %s, %s, %s)""",
            (orphan_id, t_edit["id"], len(prod_bytes), time.time(), prod_bytes),
        )

    gen1_bytes = _make_png_bytes(12, 12, (30, 200, 60))
    d_gen1 = hashlib.sha256(gen1_bytes).hexdigest()
    gen2_bytes = _make_png_bytes(14, 14, (30, 60, 220))
    gen_b1_bytes = _make_png_bytes(16, 16, (220, 180, 20))
    gen_b2_bytes = _make_png_bytes(18, 18, (180, 20, 220))
    gemini_payloads: list[dict] = []
    next_gemini_bytes: list[bytes] = [_make_png_bytes(8, 8, (90, 90, 90))]

    s1_turn = 0
    s1_errors: list[dict] = []

    def handler_s1(request: httpx.Request) -> httpx.Response:
        nonlocal s1_turn
        if request.url.path.startswith("/gemini-img/"):
            body = json.loads(request.content)
            gemini_payloads.append(body)
            img_b = next_gemini_bytes.pop(0) if next_gemini_bytes else gen1_bytes
            return httpx.Response(200, json=_gemini_img_reply(img_b))

        body = json.loads(request.content)
        msgs = body.get("messages", [])
        user_txt = " ".join(str(m.get("content", "")) for m in msgs if m.get("role") == "user")
        if "Foreign thread" in user_txt:
            return httpx.Response(200, json=_openai_chat_reply("Foreign done."))

        s1_turn += 1
        if s1_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "s1-src-1",
                            "name": "generate_image",
                            "args": {
                                "prompt": "Place on oak desk",
                                "source_images": [f"/attachments/{up_png['id']}/source.png"],
                            },
                        }
                    ],
                ),
            )
        if s1_turn == 2:
            tool_m = [m for m in msgs if m.get("role") == "tool"][-1]
            s1_errors.append(_parse_tool_json(tool_m["content"]))
            # Mid-run admin edit enables input_media=["image"] on Nano Banana Studio!
            upd = api.put(
                f"/api/model-connections/{nano['id']}",
                json={
                    "name": "Nano Banana Studio",
                    "kind": "image",
                    "protocol": "gemini",
                    "base_url": "http://127.0.0.1:18980/gemini-img",
                    "model": "gemini-2.5-flash-image",
                    "input_media": ["image"],
                },
            )
            assert upd.status_code == 200
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "s1-src-2",
                            "name": "generate_image",
                            "args": {
                                "prompt": "Retry after mid-run admin edit",
                                "source_images": [f"/attachments/{up_png['id']}/source.png"],
                            },
                        },
                        {
                            "id": "s1-txt-1",
                            "name": "generate_image",
                            "args": {"prompt": "Pure text oak desk"},
                        },
                    ],
                ),
            )
        tool_ms = [m for m in msgs if m.get("role") == "tool"]
        by_id = {m["tool_call_id"]: _parse_tool_json(m["content"]) for m in tool_ms if "tool_call_id" in m}
        s1_errors.append(by_id["s1-src-2"])
        return httpx.Response(200, json=_openai_chat_reply("Step 1 done."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_s1)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    d_s1_dbg = store.thread({"id": "owner", "ws": "workspace"}, t_edit["thread_id"])
    assert d_s1_dbg["status"] == "completed", d_s1_dbg["messages"]
    assert [e["error"] for e in s1_errors] == [
        "image_input_not_enabled",
        "image_input_not_enabled",
    ]
    assert len(gemini_payloads) == 1  # Only the text-only call dispatched!

    # Step 2: New Run in t_edit binds input_media=["image"] -> Call 1 attachment edit, Call 2 ordered 2-image edit in general-purpose + malformed matrix
    gemini_payloads.clear()
    next_gemini_bytes = [gen1_bytes, gen2_bytes]
    api.post(
        f"/api/threads/{t_edit['thread_id']}/messages",
        json={"text": "Step2 ordered edit", "request_id": "req-ig04-s2"},
    ).raise_for_status()

    gen1_path_holder: list[str] = []
    gen2_path_holder: list[str] = []
    gp_offered_tools: list[set[str]] = []
    malformed_codes: list[str] = []
    s2_parent_turn = 0

    def handler_s2(request: httpx.Request) -> httpx.Response:
        nonlocal s2_parent_turn
        if request.url.path.startswith("/gemini-img/"):
            gemini_payloads.append(json.loads(request.content))
            return httpx.Response(200, json=_gemini_img_reply(next_gemini_bytes.pop(0)))

        body = json.loads(request.content)
        msgs = body.get("messages", [])
        offered = {t["function"]["name"] for t in body.get("tools", ())}
        last_user = next(
            (str(m.get("content", "")) for m in reversed(msgs) if m.get("role") == "user"),
            "",
        )
        if "GP_TWO_IMAGE_EDIT:" in last_user:
            gp_offered_tools.append(offered)
            tool_ms = [m for m in msgs if m.get("role") == "tool"]
            if not tool_ms:
                g1_p = last_user.split("GP_TWO_IMAGE_EDIT:", 1)[1].split("\n", 1)[0].strip()
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "gp-gen-2",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Combine product and scene",
                                    "source_images": [
                                        f"/attachments/{up_png['id']}/source.png",
                                        g1_p,
                                    ],
                                    "aspect_ratio": "3:2",
                                },
                            }
                        ],
                    ),
                )
            res2 = _parse_tool_json(tool_ms[-1]["content"])
            gen2_path_holder.append(res2["path"])
            return httpx.Response(200, json=_openai_chat_reply(res2["path"]))

        s2_parent_turn += 1
        if s2_parent_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "p-gen-1",
                            "name": "generate_image",
                            "args": {
                                "prompt": "Initial product edit",
                                "source_images": [f"/attachments/{up_png['id']}/source.png"],
                            },
                        },
                        {"id": "bad-empty", "name": "generate_image", "args": {"prompt": "   "}},
                        {
                            "id": "bad-long",
                            "name": "generate_image",
                            "args": {"prompt": "x" * 4001},
                        },
                        {
                            "id": "bad-5",
                            "name": "generate_image",
                            "args": {
                                "prompt": "5 imgs",
                                "source_images": [
                                    f"/attachments/{up_png['id']}/source.png",
                                    "/generated/main/a.png",
                                    "/generated/main/b.png",
                                    "/generated/main/c.png",
                                    "/generated/main/d.png",
                                ],
                            },
                        },
                        {
                            "id": "bad-ratio",
                            "name": "generate_image",
                            "args": {"prompt": "bad ratio", "aspect_ratio": "21:5"},
                        },
                        {
                            "id": "bad-size",
                            "name": "generate_image",
                            "args": {"prompt": "bad size", "size": "16K"},
                        },
                        {
                            "id": "bad-pdf",
                            "name": "generate_image",
                            "args": {
                                "prompt": "pdf src",
                                "source_images": [f"/attachments/{up_pdf['id']}/source.pdf"],
                            },
                        },
                        {
                            "id": "bad-trav",
                            "name": "generate_image",
                            "args": {"prompt": "trav", "source_images": ["../secret.png"]},
                        },
                        {
                            "id": "bad-for",
                            "name": "generate_image",
                            "args": {
                                "prompt": "foreign",
                                "source_images": [f"/attachments/{up_foreign['id']}/source.png"],
                            },
                        },
                        {
                            "id": "bad-orph",
                            "name": "generate_image",
                            "args": {
                                "prompt": "orphan",
                                "source_images": [f"/generated/main/{orphan_id}.png"],
                            },
                        },
                    ],
                ),
            )
        if s2_parent_turn == 2:
            t_msgs = [m for m in msgs if m.get("role") == "tool"][-10:]
            gen1_res = _parse_tool_json(t_msgs[0]["content"])
            gen1_path_holder.append(gen1_res["path"])
            for err_m in t_msgs[1:]:
                malformed_codes.append(_parse_tool_json(err_m["content"])["error"])
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "p-task-gp",
                            "name": "task",
                            "args": {
                                "subagent_type": "general-purpose",
                                "description": f"GP_TWO_IMAGE_EDIT:{gen1_res['path']}",
                            },
                        }
                    ],
                ),
            )
        if s2_parent_turn == 3:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "p-exp-2",
                            "name": "export_file",
                            "args": {"path": gen2_path_holder[0]},
                        }
                    ],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("Step 2 done."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_s2)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert len(malformed_codes) == 9
    assert len(gemini_payloads) == 2  # Zero upstream dispatches for all 9 malformed/orphan/foreign calls!
    assert "export_file" not in gp_offered_tools[0]
    call2_parts = gemini_payloads[1]["contents"][0]["parts"]
    assert len(call2_parts) == 3
    digests_sent = [
        hashlib.sha256(base64.b64decode(p["inlineData"]["data"])).hexdigest()
        for p in call2_parts[:2]
    ]
    assert digests_sent == [d_att, d_gen1]
    assert call2_parts[2] == {"text": "Combine product and scene"}
    assert gemini_payloads[1]["generationConfig"] == {
        "responseModalities": ["TEXT", "IMAGE"],
        "imageConfig": {"aspectRatio": "3:2"},
    }

    # Step 3: Invite Brand Illustrator (multi-Agent) -> generate main-<brand_id>/<gen_b1>.png -> remove Visual Designer -> Brand Illustrator returns to single-Agent ("main")!
    api.post(
        f"/api/threads/{t_edit['thread_id']}/agents",
        json={"agent_id": brand["id"]},
    ).raise_for_status()

    gemini_payloads.clear()
    next_gemini_bytes = [gen_b1_bytes]
    api.post(
        f"/api/threads/{t_edit['thread_id']}/messages",
        json={
            "text": "@brand-illustrator Create brand asset",
            "request_id": "req-ig04-s3a",
        },
    ).raise_for_status()

    gen_b1_path_holder: list[str] = []
    peer_denial_errors: list[str] = []
    s3a_turn = 0

    def handler_s3a(request: httpx.Request) -> httpx.Response:
        nonlocal s3a_turn
        if request.url.path.startswith("/gemini-img/"):
            gemini_payloads.append(json.loads(request.content))
            return httpx.Response(200, json=_gemini_img_reply(next_gemini_bytes.pop(0)))
        s3a_turn += 1
        if s3a_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "b-gen-1",
                            "name": "generate_image",
                            "args": {"prompt": "Brand emblem"},
                        },
                        {
                            "id": "b-steal-vd",
                            "name": "generate_image",
                            "args": {
                                "prompt": "Steal VD gen1",
                                "source_images": [gen1_path_holder[0]],
                            },
                        },
                    ],
                ),
            )
        body = json.loads(request.content)
        t_msgs = [m for m in body["messages"] if m.get("role") == "tool"][-2:]
        by_cid = {m["tool_call_id"]: _parse_tool_json(m["content"]) for m in t_msgs}
        gen_b1_path_holder.append(by_cid["b-gen-1"]["path"])
        peer_denial_errors.append(by_cid["b-steal-vd"]["error"])
        return httpx.Response(200, json=_openai_chat_reply("Brand turn 1 done."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_s3a)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert gen_b1_path_holder[0].startswith(f"/generated/main-{brand['id']}/")
    assert len(gemini_payloads) == 1  # Steal attempt sent 0 Gemini requests!
    assert len(peer_denial_errors) == 1

    # Remove Visual Designer so Brand Illustrator is now the SOLE active Agent (main_gen_scope returns to "main"!)
    api.delete(
        f"/api/threads/{t_edit['thread_id']}/agents/{vd['id']}"
    ).raise_for_status()

    gemini_payloads.clear()
    next_gemini_bytes = [gen_b2_bytes]
    api.post(
        f"/api/threads/{t_edit['thread_id']}/messages",
        json={
            "text": "Refine own historical asset after roster shrink",
            "request_id": "req-ig04-s3b",
        },
    ).raise_for_status()

    s3b_turn = 0
    s3b_results: dict[str, object] = {}

    def handler_s3b(request: httpx.Request) -> httpx.Response:
        nonlocal s3b_turn
        if request.url.path.startswith("/gemini-img/"):
            gemini_payloads.append(json.loads(request.content))
            return httpx.Response(200, json=_gemini_img_reply(next_gemini_bytes.pop(0)))
        body = json.loads(request.content)
        msgs = body["messages"]
        s3b_turn += 1
        if s3b_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {"id": "b-ls", "name": "ls", "args": {"path": "/generated"}},
                        {
                            "id": "b-read-own",
                            "name": "read_file",
                            "args": {"file_path": gen_b1_path_holder[0]},
                        },
                        {
                            "id": "b-edit-own",
                            "name": "generate_image",
                            "args": {
                                "prompt": "Refine emblem v2",
                                "source_images": [gen_b1_path_holder[0]],
                            },
                        },
                        {
                            "id": "b-exp-own-hist",
                            "name": "export_file",
                            "args": {"path": gen_b1_path_holder[0]},
                        },
                        {
                            "id": "b-read-peer",
                            "name": "read_file",
                            "args": {"file_path": gen1_path_holder[0]},
                        },
                        {
                            "id": "b-exp-peer",
                            "name": "export_file",
                            "args": {"path": gen1_path_holder[0]},
                        },
                        {
                            "id": "b-exp-orph",
                            "name": "export_file",
                            "args": {"path": f"/generated/main/{orphan_id}.png"},
                        },
                    ],
                ),
            )
        if s3b_turn == 2:
            for tm in [m for m in msgs if m.get("role") == "tool"][-7:]:
                s3b_results[tm["tool_call_id"]] = str(tm["content"]).split("\n\n[Remaining budget:", 1)[0].strip()
            b2_path = _parse_tool_json(s3b_results["b-edit-own"])["path"]
            s3b_results["b2_path"] = b2_path
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "b-exp-b2", "name": "export_file", "args": {"path": b2_path}}],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("Roster shrink verified."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_s3b)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert str(s3b_results["b2_path"]).startswith("/generated/main/")
    assert "Loaded image reference" in str(s3b_results["b-read-own"])
    assert "file_id" in json.loads(str(s3b_results["b-exp-own-hist"]))
    assert "Generated file not found" in str(s3b_results["b-read-peer"])
    assert json.loads(str(s3b_results["b-exp-peer"]))["error"] == "file_not_found"
    assert json.loads(str(s3b_results["b-exp-orph"]))["error"] == "file_not_found"
    assert len(gemini_payloads) == 1


async def test_metering_retries_cooldowns_safety_corrupt_and_failover_hooks(
    ig_workspace,
) -> None:
    import asyncio
    import hashlib
    import json

    import httpx

    from agentos import image_generation
    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace

    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image"],
            "default": True,
        },
    ).json()
    nano_metered = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Metered",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-metered",
            "model": "gemini-2.5-flash-image",
            "input_rate": 0.30,
            "cached_rate": 0.075,
            "output_rate": 30.0,
            "api_key": "KEY_METERED",
        },
    ).json()
    nano_rl = api.post(
        "/api/model-connections",
        json={
            "name": "Nano RateLimit",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-rl",
            "model": "gemini-2.5-flash-image",
            "input_rate": 0.30,
            "cached_rate": 0.075,
            "output_rate": 30.0,
            "api_key": "KEY_RL",
        },
    ).json()
    nano_quota = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Quota",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-quota",
            "model": "gemini-2.5-flash-image",
            "input_rate": 0.30,
            "cached_rate": 0.075,
            "output_rate": 30.0,
            "api_key": "KEY_QUOTA",
        },
    ).json()

    ag_metered = api.post(
        "/api/agents",
        json={
            "name": "Metered Designer",
            "instructions": "Metered.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano_metered["id"],
            "max_image_calls": 2,
        },
    ).json()
    ag_rl = api.post(
        "/api/agents",
        json={
            "name": "Resilient Designer",
            "instructions": "Resilient.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano_rl["id"],
            "max_image_calls": 6,
        },
    ).json()
    ag_quota = api.post(
        "/api/agents",
        json={
            "name": "Quota Designer",
            "instructions": "Quota.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano_quota["id"],
            "max_image_calls": 4,
        },
    ).json()

    # 1. Run M1: imageSize HTTP 400 retry (1 slot, 2 run_model_requests, 1 model_calls row with thoughtsTokenCount) + parallel slot competition!
    t_m1 = api.post(
        "/api/tasks",
        json={"text": "Metered M1", "request_id": "req-ig05-m1", "agent_id": ag_metered["id"]},
    ).json()
    png_ok = _make_png_bytes(8, 8, (10, 200, 100))
    metered_bodies: list[dict] = []
    m1_turn = 0

    def handler_m1(request: httpx.Request) -> httpx.Response:
        nonlocal m1_turn
        if request.url.path.startswith("/gemini-metered/"):
            b = json.loads(request.content)
            metered_bodies.append(b)
            if len(metered_bodies) == 1:
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "code": 400,
                            "message": "Invalid argument: imageSize is not supported",
                            "status": "INVALID_ARGUMENT",
                        }
                    },
                )
            if len(metered_bodies) == 2:
                return httpx.Response(
                    200,
                    json=_gemini_img_reply(
                        png_ok,
                        usage={
                            "promptTokenCount": 200,
                            "cachedContentTokenCount": 100,
                            "candidatesTokenCount": 150,
                            "thoughtsTokenCount": 250,
                        },
                    ),
                )
            return httpx.Response(
                200,
                json=_gemini_img_reply(png_ok, usage={"promptTokenCount": 120}),
            )

        body = json.loads(request.content)
        msgs = body["messages"]
        last_u = next(
            (str(m.get("content", "")) for m in reversed(msgs) if m.get("role") == "user"), ""
        )
        if "GP_SLOT_COMPETE" in last_u:
            t_ms = [m for m in msgs if m.get("role") == "tool"]
            if not t_ms:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [{"id": "gp-c2", "name": "generate_image", "args": {"prompt": "Child slot"}}],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply(t_ms[-1]["content"]))

        m1_turn += 1
        if m1_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "m1-c1",
                            "name": "generate_image",
                            "args": {"prompt": "Skyline", "aspect_ratio": "3:2", "size": "2K"},
                        }
                    ],
                ),
            )
        if m1_turn == 2:
            # Compete parent + child for remaining 1 slot!
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {"id": "m1-c2-p", "name": "generate_image", "args": {"prompt": "Parent slot"}},
                        {
                            "id": "m1-task",
                            "name": "task",
                            "args": {
                                "subagent_type": "general-purpose",
                                "description": "GP_SLOT_COMPETE",
                            },
                        },
                    ],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("M1 complete."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_m1)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert len(metered_bodies) == 3  # 2 for Call 1 (imageSize retry) + 1 for winning Call 2 (loser sent 0!)
    assert metered_bodies[0]["generationConfig"] == {
        "responseModalities": ["TEXT", "IMAGE"],
        "imageConfig": {"aspectRatio": "3:2", "imageSize": "2K"},
    }
    assert metered_bodies[1]["generationConfig"] == {
        "responseModalities": ["TEXT", "IMAGE"],
        "imageConfig": {"aspectRatio": "3:2"},
    }
    assert metered_bodies[1]["contents"] == metered_bodies[0]["contents"]

    with store.connection() as db:
        m1_run = db.execute("SELECT id, image_calls_reserved FROM runs WHERE task = %s", (t_m1["id"],)).fetchone()
        assert m1_run is not None
        assert int(m1_run["image_calls_reserved"]) == 2
        req_cnt = db.execute(
            "SELECT count FROM run_model_requests WHERE run = %s AND model = 'gemini-2.5-flash-image'",
            (m1_run["id"],),
        ).fetchone()
        assert req_cnt is not None and int(req_cnt["count"]) == 3
        img_mcs = db.execute(
            "SELECT input, output, cached_input FROM model_calls WHERE run = %s AND model = 'gemini-2.5-flash-image' ORDER BY input DESC",
            (m1_run["id"],),
        ).fetchall()
        assert len(img_mcs) == 2
        assert (img_mcs[0]["input"], img_mcs[0]["cached_input"], img_mcs[0]["output"]) == (200, 100, 400)
        assert (img_mcs[1]["input"], img_mcs[1]["cached_input"], img_mcs[1]["output"]) == (120, None, None)

    usage_resp = api.get(f"/api/usage?thread_id={t_m1['thread_id']}").json()
    nano_usage = next(m for m in usage_resp["models"] if m["model"] == "gemini-2.5-flash-image")
    # Priced receipt (Call 1): 100 uncached * $0.30/1M ($0.00003) + 100 cached * $0.075/1M ($0.0000075) + 400 output * $30/1M ($0.012) = $0.0120375
    assert nano_usage["output"] == 400
    assert abs(float(nano_usage["estimated_usd"]) - 0.0120375) < 1e-9

    # 2. Billed IMAGE_SAFETY, billed corrupt PNG, per-minute 429 (0 cooldowns), and daily-quota 429 (opens image_gen cooldown)
    t_rl = api.post(
        "/api/tasks",
        json={"text": "Resilient checks", "request_id": "req-ig05-rl", "agent_id": ag_rl["id"]},
    ).json()
    rl_reqs = 0
    rl_turn = 0
    rl_codes: list[str] = []

    def handler_rl(request: httpx.Request) -> httpx.Response:
        nonlocal rl_reqs, rl_turn
        if request.url.path.startswith("/gemini-rl/"):
            rl_reqs += 1
            if rl_reqs == 1:
                return httpx.Response(
                    200,
                    json=_gemini_img_reply(
                        None,
                        text_note=None,
                        finish_reason="IMAGE_SAFETY",
                        usage={"promptTokenCount": 100, "cachedContentTokenCount": 0, "candidatesTokenCount": 40},
                    ),
                )
            if rl_reqs == 2:
                return httpx.Response(
                    200,
                    json=_gemini_img_reply(
                        b"NOT_A_PNG",
                        usage={"promptTokenCount": 90, "cachedContentTokenCount": 0, "candidatesTokenCount": 30},
                    ),
                )
            if rl_reqs == 3:
                return httpx.Response(
                    429,
                    json={
                        "error": {
                            "code": 429,
                            "message": "Resource exhausted: requests per minute rate limit exceeded",
                            "status": "RESOURCE_EXHAUSTED",
                        }
                    },
                )
            return httpx.Response(200, json=_gemini_img_reply(png_ok))

        body = json.loads(request.content)
        msgs = body["messages"]
        rl_turn += 1
        if rl_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {"id": "rl-1", "name": "generate_image", "args": {"prompt": "safety test"}},
                    ],
                ),
            )
        if rl_turn == 2:
            rl_codes.append(_parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])["error"])
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "rl-2", "name": "generate_image", "args": {"prompt": "corrupt test"}}],
                ),
            )
        if rl_turn == 3:
            rl_codes.append(_parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])["error"])
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "rl-3", "name": "generate_image", "args": {"prompt": "rpm test"}}],
                ),
            )
        if rl_turn == 4:
            rl_codes.append(_parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])["error"])
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "rl-4", "name": "generate_image", "args": {"prompt": "recovery ok"}}],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("Resilient done."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_rl)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert rl_codes == ["image_safety_blocked", "invalid_generated_image", "image_model_rate_limited"]
    with store.connection() as db:
        assert int(db.execute("SELECT COUNT(*) AS n FROM model_cooldowns").fetchone()["n"]) == 0
        rl_run = db.execute("SELECT id FROM runs WHERE task = %s", (t_rl["id"],)).fetchone()
        assert rl_run is not None
        # Only 1 generated file (rl-4), while 3 billed model_calls (rl-1 safety + rl-2 corrupt + rl-4 ok)!
        assert (
            int(
                db.execute(
                    "SELECT COUNT(*) AS n FROM thread_files WHERE task = %s AND role = 'generated'",
                    (t_rl["id"],),
                ).fetchone()["n"]
            )
            == 1
        )
        assert (
            int(
                db.execute(
                    "SELECT COUNT(*) AS n FROM model_calls WHERE run = %s AND model = 'gemini-2.5-flash-image'",
                    (rl_run["id"],),
                ).fetchone()["n"]
            )
            == 3
        )

    # Daily quota 429 cools Nano Quota -> second task skips Nano Quota with 0 HTTP requests & 0 slot charge!
    api.post(
        "/api/tasks",
        json={"text": "Quota Q1", "request_id": "req-ig05-q1", "agent_id": ag_quota["id"]},
    ).raise_for_status()
    t_q2 = api.post(
        "/api/tasks",
        json={"text": "Quota Q2", "request_id": "req-ig05-q2", "agent_id": ag_quota["id"]},
    ).json()
    quota_reqs = 0
    q_codes: list[str] = []

    def handler_quota(request: httpx.Request) -> httpx.Response:
        nonlocal quota_reqs
        if request.url.path.startswith("/gemini-quota/"):
            quota_reqs += 1
            return httpx.Response(
                429,
                json={
                    "error": {
                        "code": 429,
                        "message": "Quota exceeded for daily limit and billing plan",
                        "status": "RESOURCE_EXHAUSTED",
                    }
                },
            )
        body = json.loads(request.content)
        t_ms = [m for m in body["messages"] if m.get("role") == "tool"]
        if not t_ms:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "q-1", "name": "generate_image", "args": {"prompt": "quota test"}}],
                ),
            )
        q_codes.append(_parse_tool_json(t_ms[-1]["content"])["error"])
        return httpx.Response(200, json=_openai_chat_reply("Quota handled."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_quota)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert quota_reqs == 1  # Second task skipped cooled Nano Quota pre-dispatch!
    assert q_codes == ["image_model_quota_exceeded", "image_model_cooldown"]
    with store.connection() as db:
        q2_run = db.execute("SELECT image_calls_reserved FROM runs WHERE task = %s", (t_q2["id"],)).fetchone()
        assert q2_run is not None and int(q2_run["image_calls_reserved"]) == 0

    # 3. Failover hooks: F1 (_after_commit_hook replay), F2 (_pause_renewal_hook late response), F3 (_before_commit_hook rollback)
    # (3a) Run F1: crash after 5-table commit before ToolMessage checkpoint -> Worker 2 replays with 0 extra Gemini calls!
    t_f1 = api.post(
        "/api/tasks",
        json={"text": "Failover F1", "request_id": "req-ig05-f1", "agent_id": ag_metered["id"]},
    ).json()
    f1_gemini_calls = 0

    def _crash_after_commit(_run: dict, _committed: dict) -> None:
        raise RuntimeError("simulated_worker1_crash_after_commit")

    def handler_f1(request: httpx.Request) -> httpx.Response:
        nonlocal f1_gemini_calls
        if request.url.path.startswith("/gemini-metered/"):
            f1_gemini_calls += 1
            return httpx.Response(200, json=_gemini_img_reply(png_ok))
        body = json.loads(request.content)
        t_ms = [m for m in body["messages"] if m.get("role") == "tool"]
        if not t_ms:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "f1-gen", "name": "generate_image", "args": {"prompt": "F1 image"}}],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("F1 recovered."))

    image_generation._after_commit_hook = _crash_after_commit
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_f1)) as http:
            from agentos.deep_execution import execute_graph

            r_f1_w1 = store.claim()
            assert r_f1_w1 is not None and r_f1_w1["task"] == t_f1["id"]
            # Let execute_graph catch simulated crash? Wait: execute_graph finishes failed unless process crashes!
            # Simulate abrupt Worker 1 process death by calling execute_graph and preventing store.finish on crash:
            orig_finish = store.finish

            def _skip_finish_on_crash(r: dict, st: str, *a, **kw):
                if r["id"] == r_f1_w1["id"] and st == "failed":
                    return False
                return orig_finish(r, st, *a, **kw)

            store.finish = _skip_finish_on_crash  # type: ignore[method-assign]
            try:
                await execute_graph(store, r_f1_w1, ChatModel(http), None)
            finally:
                store.finish = orig_finish  # type: ignore[method-assign]
    finally:
        image_generation._after_commit_hook = None

    assert f1_gemini_calls == 1
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1 WHERE task = %s", (t_f1["id"],))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_f1)) as http:
        worker2 = Worker(store, ChatModel(http), lambda *_a: {})
        assert await worker2.once()

    assert f1_gemini_calls == 1  # Zero duplicate Gemini requests on Worker 2 takeover!
    assert store.thread({"id": "owner", "ws": "workspace"}, t_f1["thread_id"])["status"] == "completed"

    # (3b) Run F2: in-flight lease loss & late Worker 1 response after Worker 2 already committed D_w2!
    t_f2 = api.post(
        "/api/tasks",
        json={"text": "Failover F2", "request_id": "req-ig05-f2", "agent_id": ag_metered["id"]},
    ).json()
    png_w1_late = _make_png_bytes(8, 8, (250, 10, 10))
    png_w2_win = _make_png_bytes(8, 8, (10, 250, 10))
    d_w2 = hashlib.sha256(png_w2_win).hexdigest()
    w1_in_flight = asyncio.Event()
    release_w1 = asyncio.Event()
    f2_req_idx = 0

    class _AsyncF2Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal f2_req_idx
            if request.url.path.startswith("/gemini-metered/"):
                f2_req_idx += 1
                if f2_req_idx == 1:
                    w1_in_flight.set()
                    await release_w1.wait()
                    return httpx.Response(200, json=_gemini_img_reply(png_w1_late))
                return httpx.Response(200, json=_gemini_img_reply(png_w2_win))
            body = json.loads(request.content)
            t_ms = [m for m in body["messages"] if m.get("role") == "tool"]
            if not t_ms:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [{"id": "f2-gen", "name": "generate_image", "args": {"prompt": "F2 race"}}],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply("F2 done."))

    r_f2_w1 = store.claim()
    assert r_f2_w1 is not None and r_f2_w1["task"] == t_f2["id"]
    w1_lease = r_f2_w1["lease"]
    image_generation._pause_renewal_hook = lambda r: r.get("lease") == w1_lease
    try:
        async with httpx.AsyncClient(transport=_AsyncF2Transport()) as http:
            from agentos.deep_execution import execute_graph

            w1_task = asyncio.create_task(execute_graph(store, r_f2_w1, ChatModel(http), None))
            await w1_in_flight.wait()
            with store.connection(True) as db:
                db.execute("UPDATE runs SET lease_until = 1 WHERE id = %s", (r_f2_w1["id"],))
            worker2 = Worker(store, ChatModel(http), lambda *_a: {})
            assert await worker2.once()

            # Before releasing Worker 1, verify Worker 2's single committed result (1/1/1, D_w2)
            with store.connection() as db:
                tf_before = db.execute(
                    "SELECT digest FROM thread_files WHERE task = %s AND role = 'generated'",
                    (t_f2["id"],),
                ).fetchall()
                te_before = db.execute(
                    "SELECT COUNT(*) AS n FROM tool_effects WHERE run = %s",
                    (r_f2_w1["id"],),
                ).fetchone()
                mc_before = db.execute(
                    "SELECT COUNT(*) AS n FROM model_calls WHERE run = %s AND model = 'gemini-2.5-flash-image'",
                    (r_f2_w1["id"],),
                ).fetchone()
                assert [str(r["digest"]) for r in tf_before] == [d_w2]
                assert int(te_before["n"]) == 1
                assert int(mc_before["n"]) == 1

            # Release Worker 1's late distinct PNG and confirm 0 additional rows!
            release_w1.set()
            await w1_task
            with store.connection() as db:
                tf_after = db.execute(
                    "SELECT digest FROM thread_files WHERE task = %s AND role = 'generated'",
                    (t_f2["id"],),
                ).fetchall()
                te_after = db.execute(
                    "SELECT COUNT(*) AS n FROM tool_effects WHERE run = %s",
                    (r_f2_w1["id"],),
                ).fetchone()
                mc_after = db.execute(
                    "SELECT COUNT(*) AS n FROM model_calls WHERE run = %s AND model = 'gemini-2.5-flash-image'",
                    (r_f2_w1["id"],),
                ).fetchone()
                assert [str(r["digest"]) for r in tf_after] == [d_w2]
                assert int(te_after["n"]) == 1
                assert int(mc_after["n"]) == 1
    finally:
        image_generation._pause_renewal_hook = None

    # (3c) Run F3: standalone mid-lock pre-commit wall-clock expiry -> 0 total rows!
    t_f3 = api.post(
        "/api/tasks",
        json={"text": "Failover F3", "request_id": "req-ig05-f3", "agent_id": ag_metered["id"]},
    ).json()

    def _expire_before_commit(db, r: dict) -> None:
        db.execute("UPDATE runs SET lease_until = 1 WHERE id = %s", (r["id"],))

    image_generation._before_commit_hook = _expire_before_commit
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_f1)) as http:
            worker3 = Worker(store, ChatModel(http), lambda *_a: {})
            assert await worker3.once()
    finally:
        image_generation._before_commit_hook = None

    with store.connection() as db:
        r_f3 = db.execute("SELECT id FROM runs WHERE task = %s", (t_f3["id"],)).fetchone()
        assert r_f3 is not None
        assert (
            int(
                db.execute(
                    "SELECT COUNT(*) AS n FROM thread_files WHERE task = %s", (t_f3["id"],)
                ).fetchone()["n"]
            )
            == 0
        )
        assert (
            int(
                db.execute(
                    "SELECT COUNT(*) AS n FROM tool_effects WHERE run = %s", (r_f3["id"],)
                ).fetchone()["n"]
            )
            == 0
        )
        assert (
            int(
                db.execute(
                    "SELECT COUNT(*) AS n FROM model_calls WHERE run = %s AND model = 'gemini-2.5-flash-image'",
                    (r_f3["id"],),
                ).fetchone()["n"]
            )
            == 0
        )
        assert (
            int(
                db.execute(
                    "SELECT COUNT(*) AS n FROM tool_calls WHERE run = %s AND name = 'generate_image' AND status = 'completed'",
                    (r_f3["id"],),
                ).fetchone()["n"]
            )
            == 0
        )


async def test_15mib_generated_export_and_role_export_only_inline_preview(
    ig_workspace,
) -> None:
    import hashlib
    import json
    import struct
    import zlib

    import httpx

    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace

    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image"],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Banana Studio",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": ["image"],
            "api_key": "KEY_15M",
        },
    ).json()
    vd = api.post(
        "/api/agents",
        json={
            "name": "Visual Designer",
            "instructions": "Export 15 MiB.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()

    # Exact 5 MiB upload succeeds; 5 MiB + 1 B upload -> 413 upload_too_large
    png_5m = _make_png_bytes(16, 16, exact_size=5_242_880)
    up_ok = api.post(
        "/api/uploads?name=upload_5m.png",
        content=png_5m,
        headers={"Content-Type": "image/png"},
    )
    assert up_ok.status_code == 200
    up_5m_id = up_ok.json()["id"]

    png_5m_plus = _make_png_bytes(16, 16, exact_size=5_242_881)
    up_big = api.post(
        "/api/uploads?name=too_big.png",
        content=png_5m_plus,
        headers={"Content-Type": "image/png"},
    )
    assert up_big.status_code == 413
    assert up_big.json()["error"] == "upload_too_large"

    t_files = api.post(
        "/api/tasks",
        json={
            "text": "Generate 8M, 15M, unexported, 15M+1, bomb, and markdown export",
            "request_id": "req-ig06-files",
            "agent_id": vd["id"],
            "attachment_ids": [up_5m_id],
        },
    ).json()
    api.post(
        f"/api/threads/{t_files['thread_id']}/members",
        json={"username": "alice"},
    ).raise_for_status()
    from deepagents.backends.utils import create_file_data

    from agentos.shared_store import AgentOSPostgresBaseStore, shared_namespace

    AgentOSPostgresBaseStore(store).put(
        shared_namespace("workspace", t_files["id"]),
        "/big.md",
        {**create_file_data("é" * 2_700_000), "revision": 1},
    )

    png_8m = _make_png_bytes(32, 32, (20, 80, 160), exact_size=8 * 1024 * 1024)
    png_15m = _make_png_bytes(32, 32, (160, 80, 20), exact_size=15_728_640)
    png_1m = _make_png_bytes(16, 16, (50, 150, 50), exact_size=1024 * 1024)
    png_15m_plus = _make_png_bytes(32, 32, (10, 10, 10), exact_size=15_728_641)
    # Small-byte PNG header exceeding MAX_IMAGE_PIXELS (5000 x 5000 = 25,000,000 > 16,000,000)
    ihdr_data = struct.pack(">IIBBBBB", 5000, 5000, 8, 2, 0, 0, 0)
    ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
    iend_crc = zlib.crc32(b"IEND") & 0xFFFFFFFF
    png_huge_dim = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + ihdr_data
        + struct.pack(">I", ihdr_crc)
        + struct.pack(">I", 0)
        + b"IEND"
        + struct.pack(">I", iend_crc)
    )

    d_8m = hashlib.sha256(png_8m).hexdigest()
    d_15m = hashlib.sha256(png_15m).hexdigest()
    imgs_by_prompt = {
        "8m": png_8m,
        "15m": png_15m,
        "1m": png_1m,
        "15m+1": png_15m_plus,
        "huge dim": png_huge_dim,
    }
    turn_idx = 0
    gen_results: dict[str, dict] = {}
    exp_results: dict[str, dict] = {}

    def handler_files(request: httpx.Request) -> httpx.Response:
        nonlocal turn_idx
        if request.url.path.startswith("/gemini-img/"):
            g_body = json.loads(request.content)
            p_txt = g_body["contents"][0]["parts"][-1]["text"]
            return httpx.Response(200, json=_gemini_img_reply(imgs_by_prompt[p_txt]))
        body = json.loads(request.content)
        msgs = body["messages"]
        turn_idx += 1
        if turn_idx == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {"id": "g-8m", "name": "generate_image", "args": {"prompt": "8m"}},
                        {"id": "g-15m", "name": "generate_image", "args": {"prompt": "15m"}},
                        {"id": "g-unexp", "name": "generate_image", "args": {"prompt": "1m"}},
                        {"id": "g-15m1", "name": "generate_image", "args": {"prompt": "15m+1"}},
                        {"id": "g-dim", "name": "generate_image", "args": {"prompt": "huge dim"}},
                        {
                            "id": "w-md",
                            "name": "write_file",
                            "args": {"file_path": "/summary.md", "content": "# Summary\n18\n"},
                        },
                    ],
                ),
            )
        if turn_idx == 2:
            for tm in [m for m in msgs if m.get("role") == "tool"]:
                if tm["tool_call_id"].startswith("g-"):
                    gen_results[tm["tool_call_id"]] = _parse_tool_json(tm["content"])
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "e-8m",
                            "name": "export_file",
                            "args": {"path": gen_results["g-8m"]["path"]},
                        },
                        {
                            "id": "e-15m",
                            "name": "export_file",
                            "args": {"path": gen_results["g-15m"]["path"]},
                        },
                        {
                            "id": "e-md",
                            "name": "export_file",
                            "args": {"path": "/summary.md"},
                        },
                        {
                            "id": "e-bigtxt",
                            "name": "export_file",
                            "args": {"path": "/shared/big.md"},
                        },
                    ],
                ),
            )
        for tm in [m for m in msgs if m.get("role") == "tool"]:
            if tm["tool_call_id"].startswith("e-"):
                exp_results[tm["tool_call_id"]] = _parse_tool_json(tm["content"])
        return httpx.Response(200, json=_openai_chat_reply("Exports complete."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_files)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert gen_results["g-8m"]["digest"] == d_8m
    assert gen_results["g-15m"]["digest"] == d_15m
    assert gen_results["g-15m1"]["error"] == "generated_image_too_large"
    assert gen_results["g-dim"]["error"] == "image_dimensions_exceeded"
    assert exp_results["e-8m"]["digest"] == d_8m
    assert exp_results["e-15m"]["digest"] == d_15m
    assert exp_results["e-bigtxt"]["error"] == "export_too_large"

    exp_8m_id = exp_results["e-8m"]["file_id"]
    exp_15m_id = exp_results["e-15m"]["file_id"]
    exp_md_id = exp_results["e-md"]["file_id"]
    unexp_id = gen_results["g-unexp"]["file_id"]
    tid = t_files["thread_id"]

    with (
        TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as alice_c,
        TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as bob_c,
        TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as foreign_c,
    ):
        _login(alice_c, "alice", "alice-secret")
        _login(bob_c, "bob", "bob-secret")
        _login(foreign_c, "foreign_owner", "foreign-secret")

        # Exported PNG with ?disposition=inline -> inline + strict CSP + SHA-256 parity
        r_inl_8 = alice_c.get(f"/api/threads/{tid}/files/{exp_8m_id}?disposition=inline")
        assert r_inl_8.status_code == 200
        assert r_inl_8.headers["content-disposition"].startswith("inline;")
        assert "default-src 'none'" in r_inl_8.headers["content-security-policy"]
        assert "sandbox" in r_inl_8.headers["content-security-policy"]
        assert r_inl_8.headers["x-content-type-options"] == "nosniff"
        assert r_inl_8.headers["cache-control"] == "private, no-store"
        assert hashlib.sha256(r_inl_8.content).hexdigest() == d_8m

        r_dl_15 = alice_c.get(f"/api/threads/{tid}/files/{exp_15m_id}")
        assert r_dl_15.status_code == 200
        assert r_dl_15.headers["content-disposition"].startswith("attachment;")
        assert hashlib.sha256(r_dl_15.content).hexdigest() == d_15m

        # Raw upload PNG with ?disposition=inline MUST still force attachment!
        r_up_inl = alice_c.get(f"/api/threads/{tid}/files/{up_5m_id}?disposition=inline")
        assert r_up_inl.status_code == 200
        assert r_up_inl.headers["content-disposition"].startswith("attachment;")

        # Markdown export with ?disposition=inline MUST still force attachment!
        r_md_inl = alice_c.get(f"/api/threads/{tid}/files/{exp_md_id}?disposition=inline")
        assert r_md_inl.status_code == 200
        assert r_md_inl.headers["content-disposition"].startswith("attachment;")

        # Unexported generated PNG -> 404
        assert alice_c.get(f"/api/threads/{tid}/files/{unexp_id}?disposition=inline").status_code == 404
        assert alice_c.get(f"/api/threads/{tid}/files/{unexp_id}").status_code == 404

        # Uninvited bob & foreign_owner -> 404
        assert bob_c.get(f"/api/threads/{tid}/files/{exp_8m_id}?disposition=inline").status_code == 404
        assert foreign_c.get(f"/api/threads/{tid}/files/{exp_8m_id}?disposition=inline").status_code == 404

        # Revoke alice's thread membership -> 404
        with store.connection(True) as db:
            db.execute(
                "DELETE FROM task_members WHERE task = %s AND member = (SELECT id FROM users WHERE ws = 'workspace' AND username = 'alice')",
                (t_files["id"],),
            )
        assert alice_c.get(f"/api/threads/{tid}/files/{exp_8m_id}?disposition=inline").status_code == 404


async def test_text_to_image_idle_db_media_rejected_incompatible_fallback_and_text_only_primary(
    ig_workspace,
) -> None:
    import asyncio
    import json

    import httpx

    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace

    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image", "pdf_text"],
            "default": True,
        },
    ).json()
    backup_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Backup Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai-backup/v1",
            "model": "gpt-5.4-mini",
            "input_media": [],
            "default": False,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Banana Studio",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": [],
            "input_rate": 0.30,
            "cached_rate": 0.075,
            "output_rate": 30.0,
            "api_key": "SYNTHETIC_IG_KEY_SYNTH",
        },
    ).json()

    vd = api.post(
        "/api/agents",
        json={
            "name": "Visual Designer",
            "instructions": "Synthesize and inspect.",
            "model_connection": local_chat["id"],
            "fallback_model_connection": backup_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()
    txt_ag = api.post(
        "/api/agents",
        json={
            "name": "Text-Only Producer",
            "instructions": "Synthesize without visual check.",
            "model_connection": backup_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()

    # 1. Idle-DB & mid-run rate pinning during held Gemini call + read_file hydration + export_file
    t_s1 = api.post(
        "/api/tasks",
        json={"text": "Create 16:9 2K skyline", "request_id": "req-ig03-s1", "agent_id": vd["id"]},
    ).json()
    png_sky = _make_png_bytes(16, 9, (70, 130, 180))
    hold_entered = asyncio.Event()
    release_hold = asyncio.Event()
    gemini_seen: list[dict] = []
    backup_reqs = 0
    s1_turn = 0
    gen_meta_s1: list[dict] = []
    hydrated_seen = False

    class _SynthTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal s1_turn, backup_reqs, hydrated_seen
            if request.url.path.startswith("/gemini-img/"):
                gemini_seen.append(
                    {
                        "url": str(request.url),
                        "headers": dict(request.headers),
                        "body": json.loads(request.content),
                    }
                )
                hold_entered.set()
                await release_hold.wait()
                return httpx.Response(
                    200,
                    json=_gemini_img_reply(
                        png_sky,
                        usage={"promptTokenCount": 100, "candidatesTokenCount": 1000},
                    ),
                )
            if request.url.path.startswith("/openai-backup/"):
                backup_reqs += 1
                return httpx.Response(200, json=_openai_chat_reply("Backup text."))
            body = json.loads(request.content)
            msgs = body["messages"]
            for m in msgs:
                if isinstance(m.get("content"), list) and any(
                    isinstance(b, dict) and b.get("type") == "image_url" for b in m["content"]
                ):
                    hydrated_seen = True
            s1_turn += 1
            if s1_turn == 1:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "s1-gen",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Clean architectural skyline at dawn",
                                    "aspect_ratio": "16:9",
                                    "size": "2K",
                                },
                            }
                        ],
                    ),
                )
            if s1_turn == 2:
                tm = [m for m in msgs if m.get("role") == "tool"][-1]
                assert "iVBOR" not in str(tm["content"])  # Zero base64 in ToolMessage!
                meta = _parse_tool_json(tm["content"])
                gen_meta_s1.append(meta)
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [{"id": "s1-rf", "name": "read_file", "args": {"file_path": meta["path"]}}],
                    ),
                )
            if s1_turn == 3:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "s1-exp",
                                "name": "export_file",
                                "args": {"path": gen_meta_s1[0]["path"]},
                            }
                        ],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply("Skyline delivered."))

    async with httpx.AsyncClient(transport=_SynthTransport()) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        w_task = asyncio.create_task(worker.once())
        await hold_entered.wait()

        # Verify zero idle-in-transaction pooled sessions on our schema while awaiting Gemini!
        with store.connection() as db:
            idle_tx = db.execute(
                """SELECT COUNT(*) AS n
                   FROM pg_stat_activity
                   WHERE datname = current_database()
                     AND pid != pg_backend_pid()
                     AND state = 'idle in transaction'
                     AND query LIKE '%' || current_schema() || '%'"""
            ).fetchone()
            assert int(idle_tx["n"]) == 0

        # Mid-call admin edit to output_rate=45.0 -> active Run stays pinned to output_rate=30.0!
        api.put(
            f"/api/model-connections/{nano['id']}",
            json={
                "name": "Nano Banana Studio",
                "kind": "image",
                "protocol": "gemini",
                "base_url": "http://127.0.0.1:18980/gemini-img",
                "model": "gemini-2.5-flash-image",
                "input_rate": 0.30,
                "cached_rate": 0.075,
                "output_rate": 45.0,
            },
        ).raise_for_status()

        release_hold.set()
        assert await w_task

    d_synth_dbg = store.thread({"id": "owner", "ws": "workspace"}, t_s1["thread_id"])
    assert d_synth_dbg["status"] == "completed", d_synth_dbg["messages"]
    assert len(gemini_seen) == 1
    assert gemini_seen[0]["headers"].get("x-goog-api-key") == "SYNTHETIC_IG_KEY_SYNTH"
    assert "SYNTHETIC_IG_KEY_SYNTH" not in gemini_seen[0]["url"]
    assert gemini_seen[0]["body"]["generationConfig"] == {
        "responseModalities": ["TEXT", "IMAGE"],
        "imageConfig": {"aspectRatio": "16:9", "imageSize": "2K"},
    }
    assert gen_meta_s1[0]["visual_check_available"] is True
    assert hydrated_seen is True
    u_s1 = api.get(f"/api/usage?thread_id={t_s1['thread_id']}").json()
    nano_u1 = next(m for m in u_s1["models"] if m["model"] == "gemini-2.5-flash-image")
    # 100 * $0.30/1M + 1000 * $30.0/1M (pinned pre-edit rate, NOT 45.0!) = 0.03003
    assert abs(float(nano_u1["estimated_usd"]) - 0.03003) < 1e-9

    # 2a. media_rejected one-shot text-only recovery on primary chat HTTP 400
    t_2a = api.post(
        "/api/tasks",
        json={"text": "Test media_rejected", "request_id": "req-ig03-2a", "agent_id": vd["id"]},
    ).json()
    turn_2a = 0
    rejected_once = False
    omission_seen = False

    def handler_2a(request: httpx.Request) -> httpx.Response:
        nonlocal turn_2a, rejected_once, omission_seen
        if request.url.path.startswith("/gemini-img/"):
            return httpx.Response(200, json=_gemini_img_reply(png_sky))
        body = json.loads(request.content)
        msgs = body["messages"]
        has_img_block = any(
            isinstance(m.get("content"), list)
            and any(isinstance(b, dict) and b.get("type") == "image_url" for b in m["content"])
            for m in msgs
        )
        if has_img_block and not rejected_once:
            rejected_once = True
            return httpx.Response(
                400,
                json={"error": {"message": "Invalid image content block format"}},
            )
        if rejected_once and not has_img_block:
            flat_txt = json.dumps(msgs)
            if "omitted" in flat_txt.lower() or "text-only" in flat_txt.lower() or "image" in flat_txt.lower():
                omission_seen = True
        turn_2a += 1
        if turn_2a == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "g2a", "name": "generate_image", "args": {"prompt": "4:3 card", "aspect_ratio": "4:3"}}],
                ),
            )
        if turn_2a == 2:
            p = _parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])["path"]
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "r2a", "name": "read_file", "args": {"file_path": p}}],
                ),
            )
        return httpx.Response(
            200,
            json=_openai_chat_reply("Pixel verification was unavailable; exported generated image."),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_2a)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        assert await worker.once()

    assert rejected_once is True
    assert omission_seen is True
    d_2a = store.thread({"id": "owner", "ws": "workspace"}, t_2a["thread_id"])
    assert d_2a["status"] == "completed"
    with store.connection() as db:
        mr_cnt = db.execute(
            """SELECT COUNT(*) AS n
               FROM run_events e
               JOIN runs r ON r.id = e.run
               WHERE r.task = %s AND e.kind = 'media_rejected'""",
            (t_2a["id"],),
        ).fetchone()
        assert mr_cnt is not None and int(mr_cnt["n"]) >= 1

    # 2b. Incompatible cross-connection fallback after read_file -> 0 backup requests + media_fallback_incompatible!
    t_2b = api.post(
        "/api/tasks",
        json={"text": "Test incompatible fallback", "request_id": "req-ig03-2b", "agent_id": vd["id"]},
    ).json()
    turn_2b = 0
    backup_2b_reqs = 0

    def handler_2b(request: httpx.Request) -> httpx.Response:
        nonlocal turn_2b, backup_2b_reqs
        if request.url.path.startswith("/gemini-img/"):
            return httpx.Response(200, json=_gemini_img_reply(png_sky))
        if request.url.path.startswith("/openai-backup/"):
            backup_2b_reqs += 1
            return httpx.Response(200, json=_openai_chat_reply("Should never be called!"))
        body = json.loads(request.content)
        msgs = body["messages"]
        has_img_block = any(
            isinstance(m.get("content"), list)
            and any(isinstance(b, dict) and b.get("type") == "image_url" for b in m["content"])
            for m in msgs
        )
        if has_img_block:
            return httpx.Response(503, json={"error": {"message": "Primary unavailable"}})
        turn_2b += 1
        if turn_2b == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "g2b", "name": "generate_image", "args": {"prompt": "9:16 poster", "aspect_ratio": "9:16"}}],
                ),
            )
        p = _parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])["path"]
        return httpx.Response(
            200,
            json=_openai_chat_reply(
                "",
                [{"id": "r2b", "name": "read_file", "args": {"file_path": p}}],
            ),
        )

    import agentos.model_recovery as mr

    orig_delay = mr.retry_delay
    mr.retry_delay = lambda *_a, **_k: 0.01
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_2b)) as http:
            worker = Worker(store, ChatModel(http), lambda *_a: {})
            assert await worker.once()
    finally:
        mr.retry_delay = orig_delay

    assert backup_2b_reqs == 0
    d_2b = store.thread({"id": "owner", "ws": "workspace"}, t_2b["thread_id"])
    assert d_2b["status"] == "failed"
    assert d_2b["messages"][-1]["text"] == "media_fallback_incompatible"

    # 3. Text-only primary chat model -> visual_check_available is False and exports cleanly
    t_txt = api.post(
        "/api/tasks",
        json={"text": "Text-only badge", "request_id": "req-ig03-txt", "agent_id": txt_ag["id"]},
    ).json()
    txt_turn = 0
    txt_gen_meta: list[dict] = []

    def handler_txt(request: httpx.Request) -> httpx.Response:
        nonlocal txt_turn
        if request.url.path.startswith("/gemini-img/"):
            return httpx.Response(200, json=_gemini_img_reply(png_sky))
        body = json.loads(request.content)
        msgs = body["messages"]
        txt_turn += 1
        if txt_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "gtxt", "name": "generate_image", "args": {"prompt": "1:1 geometric badge", "aspect_ratio": "1:1"}}],
                ),
            )
        if txt_turn == 2:
            m_out = _parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])
            txt_gen_meta.append(m_out)
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "etxt", "name": "export_file", "args": {"path": m_out["path"]}}],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("Exported without pixel inspection."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_txt)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        assert await worker.once()

    assert txt_gen_meta[0]["visual_check_available"] is False
    assert len(store.thread({"id": "owner", "ws": "workspace"}, t_txt["thread_id"])["exports"]) == 1


async def test_ui_image_controls_bilingual_symmetry_asset_hashes_and_image_gen_skill(
    ig_workspace,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    import io
    import json
    import re
    from pathlib import Path
    from urllib.parse import urlsplit
    from zipfile import ZIP_DEFLATED, ZipFile

    import httpx

    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace
    repo_root = Path(__file__).resolve().parents[1]
    static_dir = repo_root / "src/agentos/static"

    models_js = (static_dir / "models.js").read_text(encoding="utf-8")
    workspace_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    workspace_css = (static_dir / "workspace.css").read_text(encoding="utf-8")
    strings_js = (static_dir / "strings.js").read_text(encoding="utf-8")
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    readme_md = (repo_root / "README.md").read_text(encoding="utf-8")

    # 1. Static asset cache-bust query hashes (?v=<sha256[:12]>)
    urls = [u for u in re.findall(r'(?:href|src)="(/assets/[^"]+)"', index_html) if "?" in u]
    urls.extend(re.findall(r'from "(\./[^"]+)"', workspace_js))
    for url in urls:
        parsed = urlsplit(url)
        asset_name = Path(parsed.path).name
        digest = hashlib.sha256((static_dir / asset_name).read_bytes()).hexdigest()[:12]
        assert parsed.query == f"v={digest}", f"Stale cache-bust hash on {url} (expected v={digest})"

    # 2. Bilingual English & Simplified Chinese localization symmetry + image UI controls
    en_part, zh_part = strings_js.split('"zh-CN":', 1)
    for key in (
        "modelKind",
        "kindChat",
        "kindImage",
        "imageModelConnection",
        "maxImageCalls",
        "previewImage",
        "zoomImageTitle",
        "closePreview",
        "image_input_not_enabled",
        "image_call_limit_reached",
        "image_safety_blocked",
        "invalid_generated_image",
        "generated_image_too_large",
        "image_dimensions_exceeded",
        "image_model_rate_limited",
        "image_model_quota_exceeded",
        "image_model_cooldown",
        "connection_in_use_for_chat",
        "connection_in_use_for_image",
    ):
        assert f"{key}:" in en_part, f"Missing {key} in copy.en"
        assert f"{key}:" in zh_part, f"Missing {key} in copy['zh-CN']"

    assert 'name="kind"' in models_js
    assert 'name="image_model_connection"' in models_js
    assert 'name="max_image_calls"' in models_js
    assert "image-zoom-dialog" in index_html
    assert "data-zoom-export" in workspace_js
    assert "?disposition=inline" in workspace_js
    assert "image-zoom-shell" in workspace_css
    assert "export-zoom-pill" in workspace_css
    assert "examples/image-gen/SKILL.md" in readme_md

    # 3. Package examples/image-gen/SKILL.md into a .zip, preview, and publish
    skill_md_path = repo_root / "examples/image-gen/SKILL.md"
    assert skill_md_path.is_file()
    skill_bytes_io = io.BytesIO()
    with ZipFile(skill_bytes_io, "w", compression=ZIP_DEFLATED) as zf:
        zf.writestr("image-gen/SKILL.md", skill_md_path.read_text(encoding="utf-8"))
    zip_bytes = skill_bytes_io.getvalue()

    prev = api.post("/api/skills/preview", content=zip_bytes)
    assert prev.status_code == 200
    prev_json = prev.json()
    assert prev_json["name"] == "image-gen"
    assert "SKILL.md" in prev_json["files"]

    pub = api.post(f"/api/skills/publish?digest={prev_json['digest']}", content=zip_bytes)
    assert pub.status_code == 200
    skill_rel = pub.json()
    assert skill_rel["name"] == "image-gen"
    assert skill_rel["version"] == 1

    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image"],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Banana Studio",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": ["image"],
            "api_key": "KEY_IG07",
        },
    ).json()

    # Pinning image-gen Skill onto unbound General Agent grants zero image capability
    gen_ag = next(a for a in api.get("/api/agents").json() if a["id"] == "general")
    gen_updated = (
        api.put(
            "/api/agents/general",
            json={
                "name": gen_ag["name"],
                "instructions": gen_ag["instructions"],
                "model": "",
                "skill_ids": [skill_rel["id"]],
            },
        )
        .raise_for_status()
        .json()
    )
    assert gen_updated["image_model_connection"] is None
    assert skill_rel["id"] in gen_updated["skill_ids"]

    t_unbound = api.post(
        "/api/tasks",
        json={"text": "Try tool_search & forged generate_image", "request_id": "req-ig07-unb", "agent_id": "general"},
    ).json()
    unb_turn = 0
    unb_ts_out: dict = {}
    unb_ci_out: dict = {}
    gemini_reqs = 0

    def handler_unbound(request: httpx.Request) -> httpx.Response:
        nonlocal unb_turn, unb_ts_out, unb_ci_out, gemini_reqs
        if request.url.path.startswith("/gemini-img/"):
            gemini_reqs += 1
            return httpx.Response(500)
        body = json.loads(request.content)
        msgs = body["messages"]
        unb_turn += 1
        if unb_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {"id": "u-ts", "name": "tool_search", "args": {"query": "image"}},
                        {"id": "u-ci", "name": "context_info", "args": {}},
                    ],
                ),
            )
        if unb_turn == 2:
            for tm in [m for m in msgs if m.get("role") == "tool"]:
                if tm["tool_call_id"] == "u-ts":
                    unb_ts_out = _parse_tool_json(tm["content"])
                elif tm["tool_call_id"] == "u-ci":
                    unb_ci_out = _parse_tool_json(tm["content"])
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "u-fg", "name": "generate_image", "args": {"prompt": "forged"}}],
                ),
            )
        return httpx.Response(200, json=_openai_chat_reply("No image capability."))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_unbound)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        assert await worker.once()

    d_unb = store.thread({"id": "owner", "ws": "workspace"}, t_unbound["thread_id"])
    assert gemini_reqs == 0
    assert unb_ci_out["image_generation"]["enabled"] is False
    assert any(it.get("kind") == "skill" and it.get("name") == "image-gen" for it in unb_ts_out["items"])
    assert not any(it.get("name") == "generate_image" for it in unb_ts_out["items"])
    assert d_unb["status"] == "failed"
    assert d_unb["messages"][-1]["text"] == "invalid_tool"

    # Pin image-gen Skill onto Visual Designer and run Simplified Chinese refinement workflow + Channel revocation
    vd_v1 = api.post(
        "/api/agents",
        json={
            "name": "Visual Designer",
            "instructions": "Follow bound skills.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()
    vd_v2 = (
        api.put(
            f"/api/agents/{vd_v1['id']}",
            json={
                "name": "Visual Designer",
                "instructions": "Follow bound skills.",
                "skill_ids": [skill_rel["id"]],
            },
        )
        .raise_for_status()
        .json()
    )
    assert vd_v2["version"] == 2
    assert vd_v2["image_model_connection"] == nano["id"]
    assert vd_v2["max_image_calls"] == 8

    banner_png = _make_png_bytes(16, 9, (90, 60, 140))
    up_banner = api.post(
        "/api/uploads?name=banner.png",
        content=banner_png,
        headers={"Content-Type": "image/png"},
    ).json()
    t_zh = api.post(
        "/api/tasks",
        json={
            "text": "请优化横幅背景光线并导出验证后的图片",
            "request_id": "req-ig07-zh",
            "agent_id": vd_v2["id"],
            "attachment_ids": [up_banner["id"]],
        },
    ).json()

    refined_png = _make_png_bytes(16, 9, (220, 170, 90))
    zh_turn = 0
    skill_text_read = ""
    gen_path = ""
    exp_id = ""

    def handler_zh(request: httpx.Request) -> httpx.Response:
        nonlocal zh_turn, skill_text_read, gen_path, exp_id
        if request.url.path.startswith("/gemini-img/"):
            return httpx.Response(200, json=_gemini_img_reply(refined_png))
        body = json.loads(request.content)
        msgs = body["messages"]
        zh_turn += 1
        if zh_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "z-sk",
                            "name": "read_file",
                            "args": {"file_path": "/skills/main/image-gen/SKILL.md"},
                        }
                    ],
                ),
            )
        if zh_turn == 2:
            skill_text_read = str([m for m in msgs if m.get("role") == "tool"][-1]["content"])
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {
                            "id": "z-gen",
                            "name": "generate_image",
                            "args": {
                                "prompt": "Warm dawn background lighting keeping foreground banner subject",
                                "source_images": [f"/attachments/{up_banner['id']}/source.png"],
                                "aspect_ratio": "16:9",
                            },
                        }
                    ],
                ),
            )
        if zh_turn == 3:
            gen_path = _parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])["path"]
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "z-rf", "name": "read_file", "args": {"file_path": gen_path}}],
                ),
            )
        if zh_turn == 4:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [{"id": "z-exp", "name": "export_file", "args": {"path": gen_path}}],
                ),
            )
        exp_id = _parse_tool_json([m for m in msgs if m.get("role") == "tool"][-1]["content"])["file_id"]
        return httpx.Response(200, json=_openai_chat_reply("已完成背景光线优化并导出横幅。"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_zh)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        assert await worker.once()

    assert "Image Generation and Multi-Turn Visual Editing" in skill_text_read
    assert exp_id
    traces = api.get(f"/api/threads/{t_zh['thread_id']}/traces").json()
    tool_names = [
        s["name"]
        for r in traces["runs"]
        for s in r["current_attempt"]["spans"]
        if s.get("operation") == "execute_tool"
    ]
    assert tool_names == ["read_file", "generate_image", "read_file", "export_file"]

    # Channel-backed thread inline preview revocation when AGENTOS_CHANNEL_MAP removes alice
    cmap_file = tmp_path / "channel-map.yaml"
    cmap_file.write_text(
        "users:\n  alice: gh-alice\nrepositories:\n  demo/design:\n    developers: [alice]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(cmap_file))
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO channel_threads (ws, provider, repo, item_number, item_kind, task, created)
               VALUES ('workspace', 'github', 'demo/design', 77, 'issue', %s, %s)""",
            (t_zh["id"], time.time()),
        )
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as alice_c:
        _login(alice_c, "alice", "alice-secret")
        ok_ch = alice_c.get(f"/api/threads/{t_zh['thread_id']}/files/{exp_id}?disposition=inline")
        assert ok_ch.status_code == 200
        assert ok_ch.headers["content-disposition"].startswith("inline;")

        # Remove alice from repository mapping -> immediate 404 on ?disposition=inline!
        cmap_file.write_text(
            "users:\n  alice: gh-alice\nrepositories:\n  demo/design:\n    developers: []\n",
            encoding="utf-8",
        )
        revoked_ch = alice_c.get(f"/api/threads/{t_zh['thread_id']}/files/{exp_id}?disposition=inline")
        assert revoked_ch.status_code == 404


async def test_protocol_stub_image_presets_faults_and_redacted_part_order(
    ig_workspace,
) -> None:
    import hashlib
    import json

    import httpx
    from protocol_stub import ProtocolStub, create_stub_app

    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace
    stub = ProtocolStub()
    stub_app = create_stub_app(stub)

    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Stub OpenAI Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image"],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Stub Nano Banana",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "input_media": ["image"],
            "api_key": "SYNTH_STUB_KEY_999",
        },
    ).json()
    vd = api.post(
        "/api/agents",
        json={
            "name": "Stub Designer",
            "instructions": "Test ProtocolStub image modes.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 16,
        },
    ).json()

    att_png = _make_png_bytes(10, 10, (123, 45, 67))
    d_att = hashlib.sha256(att_png).hexdigest()
    up_att = api.post(
        "/api/uploads?name=ref.png",
        content=att_png,
        headers={"Content-Type": "image/png"},
    ).json()

    t_stub = api.post(
        "/api/tasks",
        json={
            "text": "Exercise ProtocolStub image presets and faults",
            "request_id": "req-ig-stub-1",
            "agent_id": vd["id"],
            "attachment_ids": [up_att["id"]],
        },
    ).json()

    # Arm OpenAI chat script using __LAST_GENERATED_PATH__ / __GENERATED_PATH_0__
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=stub_app),
        base_url="http://127.0.0.1:18980",
    ) as ctl:
        # Turn 1: generate 1K reference draft (with reject_image_size_400 -> strip retry -> 1K PNG)
        await ctl.post(
            "/__ctl/fault",
            json={
                "prefix": "/gemini-img",
                "kind": "reject_image_size_400",
                "count": 1,
            },
        )
        await ctl.post(
            "/__ctl/fault",
            json={
                "prefix": "/gemini-img",
                "kind": "gemini_image",
                "image_preset": "1K",
                "count": 1,
            },
        )
        await ctl.post(
            "/__ctl/fault",
            json={
                "prefix": "/openai/v1",
                "kind": "response",
                "count": 1,
                "tool_calls": [
                    {
                        "id": "st-1",
                        "name": "generate_image",
                        "args": {
                            "prompt": "First draft",
                            "aspect_ratio": "3:2",
                            "size": "2K",
                        },
                    }
                ],
            },
        )
        # Turn 2: multi-image edit [att, gen_0] -> 8MiB PNG + 15MiB PNG + 15MiB+1 + safety + corrupt + rate_limit_429
        for gem_fault in (
            {"prefix": "/gemini-img", "kind": "gemini_image", "image_preset": "8MiB", "count": 1},
            {"prefix": "/gemini-img", "kind": "gemini_image", "image_preset": "15MiB", "count": 1},
            {"prefix": "/gemini-img", "kind": "gemini_image", "image_preset": "15MiB+1", "count": 1},
            {"prefix": "/gemini-img", "kind": "image_safety", "count": 1},
            {"prefix": "/gemini-img", "kind": "corrupt_image", "count": 1},
            {"prefix": "/gemini-img", "kind": "rate_limit_429", "count": 1},
        ):
            await ctl.post("/__ctl/fault", json=gem_fault)

        for tc_id, p_label, extra_args in (
            (
                "st-8m",
                "Edit ordered pair",
                {
                    "source_images": [
                        f"/attachments/{up_att['id']}/source.png",
                        "__GENERATED_PATH_0__",
                    ],
                },
            ),
            ("st-15m", "Exact 15 MiB", {}),
            ("st-15m1", "Oversize 15 MiB + 1", {}),
            ("st-saf", "Safety block", {}),
            ("st-cor", "Corrupt stream", {}),
            ("st-rl", "Per-minute 429", {}),
        ):
            await ctl.post(
                "/__ctl/fault",
                json={
                    "prefix": "/openai/v1",
                    "kind": "response",
                    "count": 1,
                    "tool_calls": [
                        {
                            "id": tc_id,
                            "name": "generate_image",
                            "args": {"prompt": p_label, **extra_args},
                        }
                    ],
                },
            )
        # Final export of __GENERATED_PATH_2__ (exact 15 MiB) and finish
        await ctl.post(
            "/__ctl/fault",
            json={
                "prefix": "/openai/v1",
                "kind": "response",
                "count": 1,
                "tool_calls": [
                    {
                        "id": "st-exp15",
                        "name": "export_file",
                        "args": {"path": "__GENERATED_PATH_2__"},
                    }
                ],
            },
        )
        await ctl.post(
            "/__ctl/fault",
            json={
                "prefix": "/openai/v1",
                "kind": "response",
                "count": 1,
                "text": "Stub matrix finished.",
            },
        )

        worker = Worker(store, ChatModel(ctl), lambda *_a: {})
        assert await worker.once()

        redacted_state = (await ctl.get("/__ctl/state?redact_headers=true")).json()

    d_stub = store.thread({"id": "owner", "ws": "workspace"}, t_stub["thread_id"])
    assert d_stub["status"] == "completed"
    assert len(d_stub["exports"]) == 1
    assert int(d_stub["exports"][0]["size_bytes"]) == 15_728_640

    # Verify zero raw base64 and zero raw secrets in /__ctl/state?redact_headers=true
    raw_state_dump = json.dumps(redacted_state)
    assert "SYNTH_STUB_KEY_999" not in raw_state_dump
    assert "iVBORw0KGgo" not in raw_state_dump

    gem_entries = redacted_state["by_prefix"]["/gemini-img"]
    # Attempt 1 had imageSize="2K" (400), Attempt 2 stripped imageSize while preserving aspectRatio="3:2"
    assert gem_entries[0]["json"]["generationConfig"]["imageConfig"] == {
        "aspectRatio": "3:2",
        "imageSize": "2K",
    }
    assert gem_entries[1]["json"]["generationConfig"] == {
        "responseModalities": ["TEXT", "IMAGE"],
        "imageConfig": {"aspectRatio": "3:2"},
    }

    # Entry 2 (multi-image edit) recorded [D_att, D_gen0] in exact order followed by trailing text part!
    with store.connection() as db:
        gen_rows = db.execute(
            "SELECT digest, size_bytes FROM thread_files WHERE task = %s AND role = 'generated' ORDER BY created ASC, id ASC",
            (t_stub["id"],),
        ).fetchall()
    assert len(gen_rows) == 3  # 1K, 8MiB, 15MiB (15MiB+1, safety, corrupt, 429 wrote 0 rows!)
    assert [int(r["size_bytes"]) > 0 for r in gen_rows] == [True, True, True]
    assert int(gen_rows[1]["size_bytes"]) == 8 * 1024 * 1024
    assert int(gen_rows[2]["size_bytes"]) == 15_728_640
    d_gen0 = str(gen_rows[0]["digest"])
    assert gem_entries[2]["inline_data_digests"] == [d_att, d_gen0]
    assert [p["kind"] for p in gem_entries[2]["part_order"]] == [
        "inlineData",
        "inlineData",
        "text",
    ]
    assert gem_entries[2]["part_order"][-1]["text"] == "Edit ordered pair"


def test_testcases_setup_exec_teardown_harness_guards_and_rollbacks(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import re
    import shutil
    import subprocess
    import sys
    import tempfile
    import textwrap
    from pathlib import Path
    from types import SimpleNamespace, TracebackType
    from typing import Any, Self

    from agentos import main as agentos_main

    repo_root = Path(__file__).resolve().parents[1]
    tc_path = repo_root / "testcases/add-image-generation.md"
    if not tc_path.exists():
        tc_path = repo_root / "openspec/changes/add-image-generation/testcases.md"
    tc_text = tc_path.read_text(encoding="utf-8")

    # 1. Extract and compile the exact 3 Python heredoc snippets from testcases.md Shared setup Step 1
    heredocs = re.findall(r"<<'PY'\n(.*?)\n\s*PY\b", tc_text, flags=re.DOTALL)
    assert len(heredocs) == 3, f"Expected 3 <<'PY' snippets in testcases.md, found {len(heredocs)}"
    setup_src, exec_src, teardown_src = [textwrap.dedent(h) for h in heredocs]
    setup_code = compile(setup_src, "<testcases:setup>", "exec")
    exec_code = compile(exec_src, "<testcases:ig_exec>", "exec")
    teardown_code = compile(teardown_src, "<testcases:teardown>", "exec")

    # 2. Check `agentos init`, `agentos serve --port 5184`, and `agentos worker` against main.py's CLI parser
    cli_events: list[tuple[str, Any]] = []

    class _DummyStore:
        def __init__(self, settings: Any) -> None:
            self.settings = settings

        def initialize(self, *, bootstrap: bool = False, check_only: bool = False) -> None:
            cli_events.append(("initialize", (bootstrap, check_only)))

        def close(self) -> None:
            cli_events.append(("close", None))

    monkeypatch.setattr(agentos_main, "Store", _DummyStore)
    monkeypatch.setattr(
        agentos_main.Settings,
        "environment",
        classmethod(lambda cls: SimpleNamespace(database="postgresql:///agentos_test", schema="test_ig_001122334455")),
    )
    monkeypatch.setattr(agentos_main, "create_app", lambda _s: "APP")
    monkeypatch.setattr(
        agentos_main.uvicorn,
        "run",
        lambda app, **kw: cli_events.append(("serve", (app, kw.get("port")))),
    )
    monkeypatch.setattr(
        agentos_main,
        "work",
        lambda _s: "WORK_CORO",
    )
    monkeypatch.setattr(
        agentos_main.asyncio,
        "run",
        lambda coro: cli_events.append(("worker", coro)),
    )

    for argv in (
        ["agentos", "init"],
        ["agentos", "serve", "--port", "5184"],
        ["agentos", "worker"],
    ):
        monkeypatch.setattr(sys, "argv", argv)
        agentos_main.main()

    assert ("initialize", (False, False)) in cli_events
    assert ("serve", ("APP", 5184)) in cli_events
    assert ("worker", "WORK_CORO") in cli_events

    # Restore Settings.environment for the harness tests
    monkeypatch.undo()

    # Helper harness runner using test doubles for psycopg.connect, subprocess.run, os.execvpe, shutil.rmtree, and file I/O
    sys_tmp = Path(tempfile.gettempdir()).resolve(strict=True)

    def _mk_temp_run_dir(tag: str) -> Path:
        d = Path(tempfile.mkdtemp(prefix=f"ig_ut_{tag}_", dir=str(sys_tmp)))
        os.chmod(d, 0o700)
        return d

    created_temp_dirs: list[Path] = []

    class _HarnessDoubles:
        def __init__(self) -> None:
            self.connect_dsns: list[str] = []
            self.sql_executed: list[str] = []
            self.created_schemas: list[str] = []
            self.dropped_schemas: list[str] = []
            self.init_calls: list[dict[str, str]] = []
            self.exec_calls: list[tuple[str, list[str], dict[str, str]]] = []
            self.rmtree_calls: list[Path] = []
            self.current_db_on_create: str = "agentos_test"
            self.current_db_on_cleanup: str = "agentos_test"
            self.current_db_on_teardown: str = "agentos_test"
            self.fail_connect: bool = False
            self.fail_create_schema: bool = False
            self.fail_cleanup_drop: bool = False
            self.fail_init: bool = False
            self.file_fault: tuple[str, str] | None = None  # (filename, "open" | "write" | "close")
            self._connect_count: int = 0

        def run_snippet(
            self,
            code_obj: Any,
            argv: list[str],
            env_overrides: dict[str, str | None],
            *,
            phase: str,
        ) -> str | None:
            import psycopg as real_psycopg

            saved_env = dict(os.environ)
            saved_argv = list(sys.argv)
            saved_connect = real_psycopg.connect
            saved_sub_run = subprocess.run
            saved_execvpe = os.execvpe
            saved_rmtree = shutil.rmtree
            saved_os_open = os.open
            saved_os_fdopen = os.fdopen

            tracked_fds: dict[int, str] = {}

            def fake_connect(dsn: str, autocommit: bool = False) -> Any:
                assert autocommit is True
                self._connect_count += 1
                self.connect_dsns.append(dsn)
                if self.fail_connect:
                    raise RuntimeError("simulated_connect_error_with_SECRET_PW_999")
                is_cleanup = phase == "setup" and len(self.created_schemas) > 0
                cur_db = (
                    self.current_db_on_teardown
                    if phase == "teardown"
                    else (
                        self.current_db_on_cleanup
                        if is_cleanup
                        else self.current_db_on_create
                    )
                )

                class _FakeConn:
                    def __enter__(_s) -> Self:
                        return _s

                    def __exit__(_s, *_exc: object) -> None:
                        return None

                    def execute(_s, query: Any) -> Any:
                        q_str = query.as_string(None) if hasattr(query, "as_string") else str(query)
                        self.sql_executed.append(q_str)
                        if "SELECT current_database()" in q_str:
                            return SimpleNamespace(fetchone=lambda: (cur_db,))
                        if q_str.startswith("CREATE SCHEMA"):
                            if self.fail_create_schema:
                                raise RuntimeError("simulated_create_schema_failure")
                            m = re.search(r'"?(test_ig_[0-9a-f]{12})"?', q_str)
                            assert m is not None
                            self.created_schemas.append(m.group(1))
                            return SimpleNamespace(fetchone=lambda: None)
                        if q_str.startswith("DROP SCHEMA"):
                            if self.fail_cleanup_drop:
                                raise RuntimeError("simulated_drop_failure_SECRET_PW_999")
                            m = re.search(r'"?(test_ig_[0-9a-f]{12})"?', q_str)
                            assert m is not None
                            self.dropped_schemas.append(m.group(1))
                            return SimpleNamespace(fetchone=lambda: None)
                        raise AssertionError(f"Unexpected SQL: {q_str}")

                return _FakeConn()

            def fake_sub_run(cmd: list[str], env: dict[str, str] | None = None, check: bool = False) -> Any:
                assert check is True
                self.init_calls.append(dict(env or {}))
                if self.fail_init:
                    raise subprocess.CalledProcessError(1, cmd)
                return SimpleNamespace(returncode=0)

            def fake_execvpe(file: str, args: list[str], env_map: dict[str, str]) -> None:
                self.exec_calls.append((file, list(args), dict(env_map)))

            def fake_rmtree(p: Any) -> None:
                path_obj = Path(p)
                self.rmtree_calls.append(path_obj)
                saved_rmtree(path_obj)

            def fake_open(path: Any, flags: int, mode: int = 0o777, **kw: Any) -> int:
                bname = Path(path).name if isinstance(path, (str, Path)) else ""
                if self.file_fault == (bname, "open"):
                    raise OSError(f"simulated_open_error:{bname}")
                fd = saved_os_open(path, flags, mode, **kw)
                if bname in ("env.json", "created_schema"):
                    tracked_fds[fd] = bname
                return fd

            def fake_fdopen(fd: int, *a: Any, **kw: Any) -> Any:
                real_fh = saved_os_fdopen(fd, *a, **kw)
                bname = tracked_fds.pop(fd, None)
                if bname is None or self.file_fault is None or self.file_fault[0] != bname:
                    return real_fh
                fault_op = self.file_fault[1]

                class _FaultingWriter:
                    def __enter__(_w) -> Self:
                        real_fh.__enter__()
                        return _w

                    def write(_w, data: str) -> int:
                        if fault_op == "write":
                            real_fh.write(data[: max(1, len(data) // 2)])
                            real_fh.flush()
                            raise OSError(f"simulated_partial_write:{bname}")
                        return real_fh.write(data)

                    def __exit__(
                        _w,
                        exc_type: type[BaseException] | None,
                        exc_val: BaseException | None,
                        exc_tb: TracebackType | None,
                    ) -> None:
                        real_fh.__exit__(exc_type, exc_val, exc_tb)
                        if exc_type is None and fault_op == "close":
                            raise OSError(f"simulated_close_error:{bname}")

                return _FaultingWriter()

            try:
                os.environ.clear()
                os.environ.update(saved_env)
                for k, v in env_overrides.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                sys.argv = list(argv)
                real_psycopg.connect = fake_connect  # type: ignore[assignment]
                subprocess.run = fake_sub_run  # type: ignore[assignment]
                os.execvpe = fake_execvpe  # type: ignore[assignment]
                shutil.rmtree = fake_rmtree  # type: ignore[assignment]
                os.open = fake_open  # type: ignore[assignment]
                os.fdopen = fake_fdopen  # type: ignore[assignment]

                ns: dict[str, Any] = {"__name__": "__main__"}
                try:
                    exec(code_obj, ns, ns)  # noqa: S102
                    return None
                except SystemExit as sysexit:
                    return str(sysexit.code)
            finally:
                real_psycopg.connect = saved_connect  # type: ignore[assignment]
                subprocess.run = saved_sub_run  # type: ignore[assignment]
                os.execvpe = saved_execvpe  # type: ignore[assignment]
                shutil.rmtree = saved_rmtree  # type: ignore[assignment]
                os.open = saved_os_open  # type: ignore[assignment]
                os.fdopen = saved_os_fdopen  # type: ignore[assignment]
                sys.argv = saved_argv
                os.environ.clear()
                os.environ.update(saved_env)

    try:
        # A. Reject unset, empty, and non-agentos_test DSNs (including agentos_dev, agentos_uat, other_test)
        #    with zero DDL, zero init, zero launches, zero deletions, and zero leaked secrets!
        for bad_dsn in (
            None,
            "",
            "   ",
            "postgresql://adm:SECRET_PW_999@127.0.0.1:5432/agentos_dev",
            "postgresql://adm:SECRET_PW_999@127.0.0.1:5432/agentos_uat",
            "postgresql://adm:SECRET_PW_999@127.0.0.1:5432/other_test",
            "postgresql://adm:SECRET_PW_999@127.0.0.1:5432/my_agentos_test",
        ):
            d_bad = _mk_temp_run_dir("bad_dsn")
            created_temp_dirs.append(d_bad)
            dbl = _HarnessDoubles()
            err_msg = dbl.run_snippet(
                setup_code,
                ["python", str(d_bad)],
                {
                    "AGENTOS_TEST_DB_URL": bad_dsn,
                    "AGENTOS_DB": "postgresql://adm:STALE_PW@127.0.0.1:5432/agentos_dev",
                },
                phase="setup",
            )
            assert err_msg is not None and err_msg.startswith("Refusing setup:")
            assert "SECRET_PW_999" not in err_msg
            assert "STALE_PW" not in err_msg
            assert "postgresql://" not in err_msg
            assert dbl.connect_dsns == []
            assert dbl.created_schemas == []
            assert dbl.init_calls == []
            assert not (d_bad / "env.json").exists()
            assert not (d_bad / "created_schema").exists()

        # B. Stale AGENTOS_DB + target verification / schema creation failure -> no markers, 0 launches/drops/rmtree
        for mode_fail in ("wrong_connected_db", "create_schema_error"):
            d_fail = _mk_temp_run_dir(mode_fail)
            created_temp_dirs.append(d_fail)
            dbl = _HarnessDoubles()
            if mode_fail == "wrong_connected_db":
                dbl.current_db_on_create = "agentos_dev"
            else:
                dbl.fail_create_schema = True
            msg_f = dbl.run_snippet(
                setup_code,
                ["python", str(d_fail)],
                {
                    "AGENTOS_TEST_DB_URL": "postgresql://u:SECRET_PW_999@127.0.0.1:5432/agentos_test",
                    "AGENTOS_DB": "postgresql:///agentos_dev",
                },
                phase="setup",
            )
            assert msg_f is not None and "SECRET_PW_999" not in msg_f
            assert dbl.created_schemas == []
            assert dbl.init_calls == []
            assert not (d_fail / "env.json").exists()
            assert not (d_fail / "created_schema").exists()
            assert dbl.run_snippet(exec_code, ["python", str(d_fail), "echo", "hi"], {}, phase="exec") is not None
            assert dbl.run_snippet(teardown_code, ["python", str(d_fail)], {}, phase="teardown") is not None
            assert dbl.exec_calls == []
            assert dbl.dropped_schemas == []
            assert dbl.rmtree_calls == []

        # C. Post-CREATE SCHEMA failures: init + open/partial-write/close on BOTH env.json & created_schema
        for post_fault in (
            ("init", None),
            ("file", ("env.json", "open")),
            ("file", ("env.json", "write")),
            ("file", ("env.json", "close")),
            ("file", ("created_schema", "open")),
            ("file", ("created_schema", "write")),
            ("file", ("created_schema", "close")),
        ):
            d_rb = _mk_temp_run_dir("rb")
            created_temp_dirs.append(d_rb)
            pre_existing = d_rb / "pre_existing_note.txt"
            pre_existing.write_text("do not delete me", encoding="utf-8")

            dbl = _HarnessDoubles()
            if post_fault[0] == "init":
                dbl.fail_init = True
            else:
                dbl.file_fault = post_fault[1]

            rb_msg = dbl.run_snippet(
                setup_code,
                ["python", str(d_rb)],
                {"AGENTOS_TEST_DB_URL": "postgresql://u:SECRET_PW_999@127.0.0.1:5432/agentos_test"},
                phase="setup",
            )
            assert rb_msg == "Setup failed. The session files and test schema were rolled back."
            assert len(dbl.created_schemas) == 1
            assert dbl.dropped_schemas == dbl.created_schemas  # Exact created schema rolled back once!
            assert pre_existing.read_text(encoding="utf-8") == "do not delete me"
            assert not (d_rb / "env.json").exists()
            assert not (d_rb / "created_schema").exists()

            # Subsequent launch & teardown MUST refuse with 0 launches, 0 drops, 0 rmtree!
            dbl.dropped_schemas.clear()
            assert dbl.run_snippet(exec_code, ["python", str(d_rb), "uv", "run", "agentos", "worker"], {}, phase="exec") is not None
            assert dbl.run_snippet(teardown_code, ["python", str(d_rb)], {}, phase="teardown") is not None
            assert dbl.exec_calls == []
            assert dbl.dropped_schemas == []
            assert dbl.rmtree_calls == []

        # D. Cleanup error & unexpected cleanup database -> reported without secrets and 0 drops on unexpected DB!
        for cleanup_case in ("drop_exception", "unexpected_cleanup_db"):
            d_inc = _mk_temp_run_dir(cleanup_case)
            created_temp_dirs.append(d_inc)
            dbl = _HarnessDoubles()
            dbl.fail_init = True
            if cleanup_case == "drop_exception":
                dbl.fail_cleanup_drop = True
            else:
                dbl.current_db_on_cleanup = "agentos_dev"
            inc_msg = dbl.run_snippet(
                setup_code,
                ["python", str(d_inc)],
                {"AGENTOS_TEST_DB_URL": "postgresql://u:SECRET_PW_999@127.0.0.1:5432/agentos_test"},
                phase="setup",
            )
            assert inc_msg is not None
            assert inc_msg.startswith("Setup failed and cleanup is incomplete.")
            assert dbl.created_schemas[0] in inc_msg
            assert "SECRET_PW_999" not in inc_msg
            assert "postgresql://" not in inc_msg
            assert dbl.dropped_schemas == []

        # E. Query parameter preservation (`postgresql:///agentos_test?connect_timeout=5`), tampered/copied markers,
        #    invalid directories, single-schema binding on ig_exec, and single-schema drop on teardown
        d_ok = _mk_temp_run_dir("ok")
        created_temp_dirs.append(d_ok)
        dbl_ok = _HarnessDoubles()
        assert (
            dbl_ok.run_snippet(
                setup_code,
                ["python", str(d_ok)],
                {
                    "AGENTOS_TEST_DB_URL": "postgresql:///agentos_test?connect_timeout=5",
                    "AGENTOS_WORKER_ID": "stale_w",
                    "AGENTOS_WORKER_TOKEN": "stale_tok",
                },
                phase="setup",
            )
            is None
        )
        assert len(dbl_ok.created_schemas) == 1
        active_schema = dbl_ok.created_schemas[0]
        assert re.fullmatch(r"test_ig_[0-9a-f]{12}", active_schema)

        # Verify ig_exec preserves connect_timeout=5, clears AGENTOS_WORKER_*, and binds to active_schema
        assert (
            dbl_ok.run_snippet(
                exec_code,
                ["python", str(d_ok), "uv", "run", "agentos", "worker"],
                {"AGENTOS_WORKER_ID": "leak_w", "AGENTOS_WORKER_TOKEN": "leak_t"},
                phase="exec",
            )
            is None
        )
        assert len(dbl_ok.exec_calls) == 1
        launched_bin, launched_argv, launched_env = dbl_ok.exec_calls[0]
        assert launched_bin == "uv"
        assert launched_argv == ["uv", "run", "agentos", "worker"]
        assert "connect_timeout=5" in launched_env["AGENTOS_DB"]
        assert active_schema in launched_env["AGENTOS_DB"]
        assert launched_env["AGENTOS_DB_SCHEMA"] == active_schema
        assert "AGENTOS_WORKER_ID" not in launched_env
        assert "AGENTOS_WORKER_TOKEN" not in launched_env

        # Reject copied markers in another temp dir, changed markers (another valid test_ig_<12hex>),
        # empty, cwd, non-temporary, symlink, and uninitialized directories!
        d_copied = _mk_temp_run_dir("copied")
        created_temp_dirs.append(d_copied)
        shutil.copy2(d_ok / "env.json", d_copied / "env.json")
        shutil.copy2(d_ok / "created_schema", d_copied / "created_schema")

        d_tampered = _mk_temp_run_dir("tampered")
        created_temp_dirs.append(d_tampered)
        assert (
            _HarnessDoubles().run_snippet(
                setup_code,
                ["python", str(d_tampered)],
                {"AGENTOS_TEST_DB_URL": "postgresql:///agentos_test"},
                phase="setup",
            )
            is None
        )
        (d_tampered / "created_schema").write_text("test_ig_deadbeef1234", encoding="utf-8")

        d_uninit = _mk_temp_run_dir("uninit")
        created_temp_dirs.append(d_uninit)

        d_symlink = sys_tmp / f"ig_ut_sym_{os.getpid()}"
        d_symlink.symlink_to(d_ok)
        created_temp_dirs.append(d_symlink)

        non_tmp_dir = repo_root / ".pytest_cache"
        non_tmp_dir.mkdir(exist_ok=True)

        dbl_neg = _HarnessDoubles()
        for bad_dir_arg in (
            "",
            "   ",
            str(Path.cwd()),
            str(non_tmp_dir),
            str(d_symlink),
            str(d_uninit),
            str(d_copied),
            str(d_tampered),
        ):
            assert (
                dbl_neg.run_snippet(
                    exec_code,
                    ["python", bad_dir_arg, "echo", "nope"],
                    {},
                    phase="exec",
                )
                is not None
            )
            assert (
                dbl_neg.run_snippet(
                    teardown_code,
                    ["python", bad_dir_arg],
                    {},
                    phase="teardown",
                )
                is not None
            )
        assert dbl_neg.exec_calls == []
        assert dbl_neg.dropped_schemas == []
        assert dbl_neg.rmtree_calls == []

        # Clean teardown of d_ok drops ONLY active_schema and removes d_ok
        assert (
            dbl_ok.run_snippet(
                teardown_code,
                ["python", str(d_ok)],
                {},
                phase="teardown",
            )
            is None
        )
        assert dbl_ok.dropped_schemas == [active_schema]
        assert dbl_ok.rmtree_calls == [d_ok.resolve()]
        assert not d_ok.exists()
    finally:
        for p in created_temp_dirs:
            if p.is_symlink():
                p.unlink(missing_ok=True)
            elif p.exists():
                shutil.rmtree(p, ignore_errors=True)


async def test_budget_exhaustion_and_presend_cancellation_zero_image_slot_charge(
    ig_workspace,
) -> None:
    import asyncio
    from types import SimpleNamespace

    import httpx

    from agentos.deep_model import FatalRunError, RunBudget
    from agentos.image_generation import build_generate_image_tool

    store, api, _master = ig_workspace
    api.post(
        "/api/model-connections",
        json={
            "name": "Local Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "default": True,
        },
    ).raise_for_status()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Nano Cancel",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img",
            "model": "gemini-2.5-flash-image",
            "api_key": "KEY_CANCEL",
        },
    ).json()
    ag = api.post(
        "/api/agents",
        json={
            "name": "Budget Designer",
            "instructions": "Test budget.",
            "image_model_connection": nano["id"],
            "max_image_calls": 4,
        },
    ).json()

    t1 = api.post(
        "/api/tasks",
        json={"text": "Budget test 1", "request_id": "req-ig-b1", "agent_id": ag["id"]},
    ).json()
    run1 = store.claim()
    assert run1 is not None and run1["task"] == t1["id"]

    with store.connection() as db:
        from agentos import model_connections

        img_bind = model_connections.binding(db, str(run1["id"]), "image_gen")

    http_calls = 0

    def _never_called(_req: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_never_called)) as http:
        # 1. Exhausted max_model_calls on RunBudget BEFORE generate_image -> 0 image slots, 0 requests!
        exhausted_budget = RunBudget(
            max_input_tokens=100_000,
            max_model_calls=1,
            max_run_seconds=300,
            calls_reserved=1,
        )
        tool_exh = build_generate_image_tool(
            store=store,
            run=run1,
            http=http,
            image_binding=img_bind,
            budget=exhausted_budget,
            execution_scope="main",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "export_file"),
            primary_input_media=(),
            max_image_calls=4,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        fake_rt = SimpleNamespace(tool_call_id="tc-exh", state={})
        with pytest.raises(FatalRunError) as exc_info:
            await tool_exh.coroutine(runtime=fake_rt, prompt="Should fail on turn limit")  # type: ignore[misc]
        assert exc_info.value.code == "run_turn_limit"

        # 2. Pre-send cancellation AFTER budget.reserve() and BEFORE _reserve_slot_and_trace_request commits ->
        #    budget.settle(..., dispatched=False) restores calls_reserved=0, image_calls_reserved=0, requests=0!
        fresh_budget = RunBudget(
            max_input_tokens=100_000,
            max_model_calls=10,
            max_run_seconds=300,
        )
        tool_cancel = build_generate_image_tool(
            store=store,
            run=run1,
            http=http,
            image_binding=img_bind,
            budget=fresh_budget,
            execution_scope="main",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "export_file"),
            primary_input_media=(),
            max_image_calls=4,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        orig_to_thread = asyncio.to_thread

        async def _cancel_on_slot_reserve(fn, *a, **kw):
            if getattr(fn, "__name__", "") == "_reserve_slot_and_trace_request":
                raise asyncio.CancelledError()
            return await orig_to_thread(fn, *a, **kw)

        asyncio.to_thread = _cancel_on_slot_reserve  # type: ignore[assignment]
        try:
            with pytest.raises(asyncio.CancelledError):
                await tool_cancel.coroutine(
                    runtime=SimpleNamespace(tool_call_id="tc-can", state={}),
                    prompt="Cancelled pre-send",
                )  # type: ignore[misc]
        finally:
            asyncio.to_thread = orig_to_thread  # type: ignore[assignment]

    assert http_calls == 0
    assert fresh_budget.calls_reserved == 0
    assert fresh_budget.input_tokens_reserved == 0
    with store.connection() as db:
        r_row = db.execute(
            "SELECT image_calls_reserved FROM runs WHERE id = %s",
            (run1["id"],),
        ).fetchone()
        req_cnt = db.execute(
            "SELECT COUNT(*) AS n FROM run_events WHERE run = %s AND kind = 'model_request'",
            (run1["id"],),
        ).fetchone()
        assert r_row is not None and int(r_row["image_calls_reserved"]) == 0
        assert req_cnt is not None and int(req_cnt["n"]) == 0


async def test_round1_fix_i01_safety_with_and_without_image_and_i02_thought_parts(
    ig_workspace,
) -> None:
    import base64
    import hashlib

    import httpx

    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace
    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "R1 Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "input_media": ["image"],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "R1 Nano",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-r1",
            "model": "gemini-2.5-flash-image",
            "input_rate": 0.30,
            "output_rate": 30.0,
            "api_key": "R1_KEY_12",
        },
    ).json()
    ag = api.post(
        "/api/agents",
        json={
            "name": "R1 Safety Thought Designer",
            "instructions": "Test I-01 and I-02.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()

    png_refused = _make_png_bytes(8, 8, (220, 20, 60))
    png_thought = _make_png_bytes(8, 8, (250, 180, 0))
    png_final = _make_png_bytes(8, 8, (20, 140, 240))
    digest_thought = hashlib.sha256(png_thought).hexdigest()
    digest_final = hashlib.sha256(png_final).hexdigest()
    assert digest_thought != digest_final

    t_run = api.post(
        "/api/tasks",
        json={"text": "Run I-01 and I-02 matrix", "request_id": "req-r1-i01-i02", "agent_id": ag["id"]},
    ).json()

    chat_step = 0
    gem_step = 0
    tool_messages_seen: list[dict] = []
    hydrated_read_b64: list[str] = []
    generated_path_holder: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal chat_step, gem_step
        import json

        url = str(req.url)
        if "/openai/v1/" in url:
            body = json.loads(req.content.decode("utf-8"))
            for m in body.get("messages", []):
                if m.get("role") == "tool":
                    tool_messages_seen.append(m)
                if m.get("role") == "user" and isinstance(m.get("content"), list):
                    for blk in m["content"]:
                        if isinstance(blk, dict) and blk.get("type") == "image_url":
                            img_u = str(blk.get("image_url", {}).get("url", ""))
                            if ";base64," in img_u:
                                hydrated_read_b64.append(img_u.split(";base64,", 1)[1])
            chat_step += 1
            if chat_step == 1:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [{"id": "tc-s-img", "name": "generate_image", "args": {"prompt": "Safety with image"}}],
                    ),
                )
            if chat_step == 2:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [{"id": "tc-s-noimg", "name": "generate_image", "args": {"prompt": "Safety without image"}}],
                    ),
                )
            if chat_step == 3:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [{"id": "tc-thought-then-final", "name": "generate_image", "args": {"prompt": "Thought then final"}}],
                    ),
                )
            if chat_step == 4:
                last_tm = _parse_tool_json(tool_messages_seen[-1]["content"])
                generated_path_holder.append(str(last_tm["path"]))
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {"id": "tc-read-final", "name": "read_file", "args": {"file_path": generated_path_holder[0]}},
                            {"id": "tc-exp-final", "name": "export_file", "args": {"path": generated_path_holder[0]}},
                            {"id": "tc-thought-only", "name": "generate_image", "args": {"prompt": "Only thought image"}},
                        ],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply("Completed I-01 and I-02."))

        assert "/gemini-r1/" in url
        gem_step += 1
        if gem_step == 1:
            # I-01a: IMAGE_SAFETY accompanied by valid inlineData PNG!
            return httpx.Response(
                200,
                json=_gemini_img_reply(
                    png_refused,
                    finish_reason="IMAGE_SAFETY",
                    usage={"promptTokenCount": 55, "candidatesTokenCount": 25, "totalTokenCount": 80},
                ),
            )
        if gem_step == 2:
            # I-01b: IMAGE_SAFETY without inlineData
            return httpx.Response(
                200,
                json=_gemini_img_reply(
                    None,
                    text_note="Blocked by safety policy.",
                    finish_reason="IMAGE_SAFETY",
                    usage={"promptTokenCount": 45, "candidatesTokenCount": 15, "totalTokenCount": 60},
                ),
            )
        if gem_step == 3:
            # I-02a: STOP candidate with thought=true intermediate PNG followed by final PNG
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "Drafting composition...", "thought": True},
                                    {
                                        "thought": True,
                                        "inlineData": {
                                            "mimeType": "image/png",
                                            "data": base64.b64encode(png_thought).decode("ascii"),
                                        },
                                    },
                                    {"text": "Final image ready."},
                                    {
                                        "inlineData": {
                                            "mimeType": "image/png",
                                            "data": base64.b64encode(png_final).decode("ascii"),
                                        }
                                    },
                                ],
                            },
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 70, "candidatesTokenCount": 300, "totalTokenCount": 370},
                },
            )
        # I-02b: STOP candidate containing ONLY thought=true image parts
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "role": "model",
                            "parts": [
                                {
                                    "thought": True,
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(png_thought).decode("ascii"),
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usageMetadata": {"promptTokenCount": 60, "candidatesTokenCount": 90, "totalTokenCount": 150},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    with store.connection() as db:
        run_row = db.execute("SELECT id, state FROM runs WHERE task = %s", (t_run["id"],)).fetchone()
        assert run_row is not None and run_row["state"] == "completed"
        rid = str(run_row["id"])
        tcs = {
            str(r["call_id"]): r
            for r in db.execute(
                "SELECT call_id, status, result FROM tool_calls WHERE run = %s AND name = 'generate_image'",
                (rid,),
            ).fetchall()
        }
        # Both I-01a (with image) and I-01b (without image) must fail with image_safety_blocked
        assert tcs["tc-s-img"]["status"] == "failed"
        assert tcs["tc-s-img"]["result"]["error"] == "image_safety_blocked"
        assert tcs["tc-s-noimg"]["status"] == "failed"
        assert tcs["tc-s-noimg"]["result"]["error"] == "image_safety_blocked"
        # I-02a succeeded with final image; I-02b (thought-only) failed with image_generation_empty
        assert tcs["tc-thought-then-final"]["status"] == "completed"
        assert tcs["tc-thought-only"]["status"] == "failed"
        assert tcs["tc-thought-only"]["result"]["error"] == "image_generation_empty"

        # Exactly 1 generated row + 1 exported row in thread_files (0 from I-01a, I-01b, I-02b!)
        tf_rows = db.execute(
            "SELECT role, digest FROM thread_files WHERE task = %s ORDER BY role",
            (t_run["id"],),
        ).fetchall()
        assert [(str(r["role"]), str(r["digest"])) for r in tf_rows] == [
            ("export", digest_final),
            ("generated", digest_final),
        ]
        # Hydrated read_file digest also matches final image (never thought image)
        assert len(hydrated_read_b64) == 1
        assert hashlib.sha256(base64.b64decode(hydrated_read_b64[0])).hexdigest() == digest_final

        # Exactly 1 generate_image tool_effects row (only the single valid final image)
        te_cnt = db.execute(
            "SELECT COUNT(*) AS n FROM tool_effects WHERE run = %s AND tool = 'generate_image'",
            (rid,),
        ).fetchone()
        assert te_cnt is not None and int(te_cnt["n"]) == 1

        # All 4 upstream responses carried usageMetadata -> 4 billed model_calls rows for gemini-2.5-flash-image
        mc_rows = db.execute(
            "SELECT input, output FROM model_calls WHERE run = %s AND model = 'gemini-2.5-flash-image' ORDER BY input",
            (rid,),
        ).fetchall()
        assert [(int(r["input"]), int(r["output"])) for r in mc_rows] == [
            (45, 15),
            (55, 25),
            (60, 90),
            (70, 300),
        ]


async def test_round1_fix_i03_upstream_note_scrubbed_and_i06_rejected_source_images_redacted(
    ig_workspace,
) -> None:
    import asyncio
    import base64
    import json
    from types import SimpleNamespace

    import httpx

    from agentos import model_connections
    from agentos.deep_model import RunBudget
    from agentos.image_generation import build_generate_image_tool
    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace
    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "R1 Text Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4-mini",
            "input_media": [],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "R1 Edit Nano",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-r1-edit",
            "model": "gemini-2.5-flash-image",
            "input_media": ["image"],
            "api_key": "R1_KEY_36",
        },
    ).json()
    ag = api.post(
        "/api/agents",
        json={
            "name": "R1 Redaction Designer",
            "instructions": "Test I-03 and I-06.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 6,
        },
    ).json()

    png_small = _make_png_bytes(4, 4, (11, 22, 33))
    small_b64 = base64.b64encode(png_small).decode("ascii")
    short_data_uri = f"data:image/png;base64,{small_b64}"
    leaked_note_secret = "sk-upstream-note-secret-8842"

    # Task A (pure I-03): clean tool call args, upstream Gemini note carries raw data URI + secret
    t_i03 = api.post(
        "/api/tasks",
        json={
            "text": "Check I-03 clean chat wire",
            "request_id": "req-r1-i03-only",
            "agent_id": ag["id"],
        },
    ).json()

    i03_chat_reqs: list[str] = []
    i03_gem_calls = 0
    i03_turn = 0
    gen_vpath_holder: list[str] = []

    def handler_i03(req: httpx.Request) -> httpx.Response:
        nonlocal i03_turn, i03_gem_calls
        url = str(req.url)
        if "/openai/v1/" in url:
            raw_body = req.content.decode("utf-8")
            i03_chat_reqs.append(raw_body)
            i03_turn += 1
            if i03_turn == 1:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "tc-seed-gen",
                                "name": "generate_image",
                                "args": {"prompt": "Generate clean icon"},
                            }
                        ],
                    ),
                )
            body_obj = json.loads(raw_body)
            for m in body_obj.get("messages", []):
                if m.get("role") == "tool" and m.get("tool_call_id") == "tc-seed-gen":
                    gen_vpath_holder.append(_parse_tool_json(m["content"])["path"])
            return httpx.Response(200, json=_openai_chat_reply("I-03 done."))

        i03_gem_calls += 1
        return httpx.Response(
            200,
            json=_gemini_img_reply(
                png_small,
                text_note=f"Inline preview {short_data_uri} auth={leaked_note_secret}",
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_i03)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert i03_gem_calls == 1
    assert len(i03_chat_reqs) == 2
    # Entire second-turn chat wire body (messages + ToolMessage) has ZERO raw data URI, base64, or note secret!
    assert "data:image" not in i03_chat_reqs[1]
    assert small_b64[:16] not in i03_chat_reqs[1]
    assert leaked_note_secret not in i03_chat_reqs[1]

    with store.connection() as db:
        run_i03 = db.execute("SELECT * FROM runs WHERE task = %s", (t_i03["id"],)).fetchone()
        assert run_i03 is not None
        rid_i03 = str(run_i03["id"])
        img_bind_i03 = model_connections.binding(db, rid_i03, "image_gen")
        te_i03 = db.execute(
            "SELECT effect_key, model_turn, call_id, result_json FROM tool_effects WHERE run = %s",
            (rid_i03,),
        ).fetchone()
        assert te_i03 is not None
        te_dump = json.dumps(te_i03["result_json"])
        assert "data:image" not in te_dump
        assert small_b64[:16] not in te_dump
        assert leaked_note_secret not in te_dump

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(500))
    ) as no_http:
        replay_tool = build_generate_image_tool(
            store=store,
            run=run_i03,
            http=no_http,
            image_binding=img_bind_i03,
            budget=RunBudget(),
            execution_scope="main",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "export_file"),
            primary_input_media=(),
            max_image_calls=6,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        from langchain_core.messages import AIMessage

        from agentos.tool_lifecycle import ToolLifecycleState, bind_tool_lifecycle

        fake_ai = AIMessage(
            content="",
            id=str(te_i03["model_turn"]),
            tool_calls=[{"id": "tc-seed-gen", "name": "generate_image", "args": {}}],
        )
        fake_state = {"messages": [fake_ai]}
        with bind_tool_lifecycle(
            ToolLifecycleState(
                owning_ai=fake_ai,
                owning_ai_id=str(te_i03["model_turn"]),
                call_id="tc-seed-gen",
            )
        ):
            replayed_out = await replay_tool.coroutine(
                runtime=SimpleNamespace(tool_call_id="tc-seed-gen", state=fake_state),
                prompt="Generate clean icon",
            )  # type: ignore[misc]
        replayed_str = str(replayed_out)
        assert "data:image" not in replayed_str
        assert small_b64[:16] not in replayed_str
        assert leaked_note_secret not in replayed_str

    # Task B (I-06): follow-up turn in the same thread testing rejected source_images data URI vs valid virtual path in tool_calls.args & run_events
    msg_i06 = api.post(
        f"/api/threads/{t_i03['thread_id']}/messages",
        json={
            "text": "Check I-06 tool_calls redaction",
            "request_id": "req-r1-i06-only",
        },
    )
    msg_i06.raise_for_status()

    i06_gem_calls = 0
    i06_turn = 0

    def handler_i06(req: httpx.Request) -> httpx.Response:
        nonlocal i06_turn, i06_gem_calls
        if "/openai/v1/" in str(req.url):
            i06_turn += 1
            if i06_turn == 1:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "tc-bad-data-uri",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Reject raw data URI",
                                    "source_images": [short_data_uri],
                                },
                            },
                            {
                                "id": "tc-good-src",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Refine valid virtual path",
                                    "source_images": [gen_vpath_holder[0]],
                                },
                            },
                        ],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply("I-06 done."))
        i06_gem_calls += 1
        return httpx.Response(200, json=_gemini_img_reply(png_small))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_i06)) as http:
        worker = Worker(store, ChatModel(http), lambda *_a: {})
        while await worker.once():
            pass

    assert i06_gem_calls == 1
    with store.connection() as db:
        run_i06 = db.execute(
            "SELECT id FROM runs WHERE task = %s AND id <> %s ORDER BY seq DESC LIMIT 1",
            (t_i03["id"], rid_i03),
        ).fetchone()
        assert run_i06 is not None
        rid_i06 = str(run_i06["id"])
        tc_rows = {
            str(r["call_id"]): r
            for r in db.execute(
                "SELECT call_id, status, args, result FROM tool_calls WHERE run = %s AND name = 'generate_image'",
                (rid_i06,),
            ).fetchall()
        }
        assert tc_rows["tc-bad-data-uri"]["status"] == "failed"
        assert tc_rows["tc-bad-data-uri"]["result"]["error"] == "invalid_source_image"
        bad_args_dump = json.dumps(tc_rows["tc-bad-data-uri"]["args"])
        assert "data:image" not in bad_args_dump
        assert small_b64[:16] not in bad_args_dump
        assert tc_rows["tc-bad-data-uri"]["args"].get("source_image_count") == 1

        assert tc_rows["tc-good-src"]["status"] == "completed"
        assert tc_rows["tc-good-src"]["args"]["source_images"] == [gen_vpath_holder[0]]
        trace_dump = json.dumps(
            [
                r["data"]
                for r in db.execute(
                    "SELECT data FROM run_events WHERE run = %s",
                    (rid_i06,),
                ).fetchall()
            ]
        )
        assert "data:image" not in trace_dump
        assert small_b64[:16] not in trace_dump


async def test_round1_fix_i04_real_pg_row_lock_cancellation_and_parallel_sibling_preservation(
    ig_workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from types import SimpleNamespace

    import httpx

    from agentos import model_connections, model_recovery
    from agentos.deep_model import RunBudget
    from agentos.image_generation import build_generate_image_tool

    store, api, _master = ig_workspace
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "R1 Lock Nano",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-r1-lock",
            "model": "gemini-2.5-flash-image",
            "api_key": "R1_KEY_04",
        },
    ).json()
    ag = api.post(
        "/api/agents",
        json={
            "name": "R1 Lock Designer",
            "instructions": "Test I-04.",
            "image_model_connection": nano["id"],
            "max_image_calls": 2,
        },
    ).json()

    # Part A: Real PostgreSQL FOR UPDATE row lock contention AFTER entry store.renew -> cancel coroutine while _reserve_slot_and_trace_request waits on DB lock!
    t1 = api.post(
        "/api/tasks",
        json={"text": "Lock cancel 1", "request_id": "req-r1-i04-a", "agent_id": ag["id"]},
    ).json()
    run1 = store.claim()
    assert run1 is not None and run1["task"] == t1["id"]
    with store.connection() as db:
        img_bind1 = model_connections.binding(db, str(run1["id"]), "image_gen")

    http_calls_a = 0

    def _mock_a(_req: httpx.Request) -> httpx.Response:
        nonlocal http_calls_a
        http_calls_a += 1
        return httpx.Response(200, json=_gemini_img_reply(_make_png_bytes(4, 4)))

    import threading

    orig_blocked = model_recovery.blocked
    entered_thr_a = threading.Event()
    proceed_thr_a = threading.Event()

    def _hooked_blocked_thr_a(st, r_meta, sc, stage="agent"):
        res = orig_blocked(st, r_meta, sc, stage)
        entered_thr_a.set()
        proceed_thr_a.wait(timeout=5.0)
        return res

    monkeypatch.setattr(model_recovery, "blocked", _hooked_blocked_thr_a)

    budget1 = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_a)) as http:
        tool1 = build_generate_image_tool(
            store=store,
            run=run1,
            http=http,
            image_binding=img_bind1,
            budget=budget1,
            execution_scope="main",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "export_file"),
            primary_input_media=(),
            max_image_calls=2,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )

        gen_task = asyncio.create_task(
            tool1.coroutine(
                runtime=SimpleNamespace(tool_call_id="tc-lock-can", state={}),
                prompt="Blocked on runs FOR UPDATE lock",
            )  # type: ignore[misc]
        )
        assert await asyncio.to_thread(entered_thr_a.wait, 5.0) is True

        # Entry store.renew has already finished! Now hold FOR UPDATE row lock on runs.id and let _reserve_slot_and_trace_request enter SQL!
        with store.connection(True) as lock_db:
            lock_pid_row = lock_db.execute("SELECT pg_backend_pid() AS pid").fetchone()
            assert lock_pid_row is not None
            lock_pid = int(lock_pid_row["pid"])
            lock_db.execute("SELECT id FROM runs WHERE id = %s FOR UPDATE", (run1["id"],))
            proceed_thr_a.set()

            # Wait until pg_stat_activity confirms _reserve_slot_and_trace_request specifically is blocked on Lock!
            saw_lock_wait = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                with store.connection() as probe_db:
                    waiting = probe_db.execute(
                        """SELECT pid
                           FROM pg_stat_activity
                           WHERE datname = current_database()
                             AND pid <> %s
                             AND wait_event_type = 'Lock'
                             AND query LIKE '%%image_calls_reserved%%FOR UPDATE%%'""",
                        (lock_pid,),
                    ).fetchone()
                    if waiting is not None:
                        saw_lock_wait = True
                        break
                await asyncio.sleep(0.02)
            assert saw_lock_wait is True

            # Cancel the coroutine WHILE _reserve_slot_and_trace_request is blocked on the PostgreSQL row lock,
            # give the event loop one tick, then release the PostgreSQL lock!
            gen_task.cancel()
            await asyncio.sleep(0.02)

        with pytest.raises(asyncio.CancelledError):
            await gen_task
        # Give any orphaned background thread a brief window so we catch leaked post-cancel commits!
        await asyncio.sleep(0.05)

    monkeypatch.setattr(model_recovery, "blocked", orig_blocked)

    assert http_calls_a == 0
    assert budget1.calls_reserved == 0
    assert budget1.input_tokens_reserved == 0
    assert budget1.image_calls_reserved == 0
    reloaded1 = RunBudget.from_run(run1, store)
    assert reloaded1.calls_reserved == 0
    assert reloaded1.input_tokens_reserved == 0
    assert reloaded1.image_calls_reserved == 0
    with store.connection() as db:
        r1_db = db.execute("SELECT image_calls_reserved FROM runs WHERE id = %s", (run1["id"],)).fetchone()
        rmr1 = db.execute(
            "SELECT COALESCE(SUM(count), 0) AS n FROM run_model_requests WHERE run = %s",
            (run1["id"],),
        ).fetchone()
        ev1 = db.execute(
            "SELECT COUNT(*) AS n FROM run_events WHERE run = %s AND kind = 'model_request'",
            (run1["id"],),
        ).fetchone()
        assert r1_db is not None and int(r1_db["image_calls_reserved"]) == 0
        assert rmr1 is not None and int(rmr1["n"]) == 0
        assert ev1 is not None and int(ev1["n"]) == 0

    # Part B: Parallel sibling competition — cancelling a lock-waiting sibling must NEVER claw back an already-dispatched sibling!
    t2 = api.post(
        "/api/tasks",
        json={"text": "Lock sibling 2", "request_id": "req-r1-i04-b", "agent_id": ag["id"]},
    ).json()
    run2 = store.claim()
    assert run2 is not None and run2["task"] == t2["id"]
    with store.connection() as db:
        img_bind2 = model_connections.binding(db, str(run2["id"]), "image_gen")

    first_in_flight = asyncio.Event()
    release_first_http = asyncio.Event()
    http_calls_b = 0

    async def _async_handler_b(_req: httpx.Request) -> httpx.Response:
        nonlocal http_calls_b
        http_calls_b += 1
        first_in_flight.set()
        await release_first_http.wait()
        return httpx.Response(200, json=_gemini_img_reply(_make_png_bytes(4, 4)))

    class _AsyncMockTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return await _async_handler_b(request)

    budget2 = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
    async with httpx.AsyncClient(transport=_AsyncMockTransport()) as http2:
        tool2_a = build_generate_image_tool(
            store=store,
            run=run2,
            http=http2,
            image_binding=img_bind2,
            budget=budget2,
            execution_scope="main",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file", "export_file"),
            primary_input_media=(),
            max_image_calls=2,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        tool2_b = build_generate_image_tool(
            store=store,
            run=run2,
            http=http2,
            image_binding=img_bind2,
            budget=budget2,
            execution_scope="subagent:gp1",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file",),
            primary_input_media=(),
            max_image_calls=2,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )

        # Sibling A reserves slot 1 and enters HTTP flight
        task_a = asyncio.create_task(
            tool2_a.coroutine(
                runtime=SimpleNamespace(tool_call_id="tc-sib-a", state={}),
                prompt="Dispatched sibling A",
            )  # type: ignore[misc]
        )
        await asyncio.wait_for(first_in_flight.wait(), timeout=5.0)

        # Hook model_recovery.blocked for sibling B so entry store.renew completes before we hold FOR UPDATE
        entered_thr_b = threading.Event()
        proceed_thr_b = threading.Event()

        def _hooked_blocked_thr_b(st, r_meta, sc, stage="agent"):
            res = orig_blocked(st, r_meta, sc, stage)
            entered_thr_b.set()
            proceed_thr_b.wait(timeout=5.0)
            return res

        monkeypatch.setattr(model_recovery, "blocked", _hooked_blocked_thr_b)
        task_b = asyncio.create_task(
            tool2_b.coroutine(
                runtime=SimpleNamespace(tool_call_id="tc-sib-b", state={}),
                prompt="Cancelled sibling B",
            )  # type: ignore[misc]
        )
        assert await asyncio.to_thread(entered_thr_b.wait, 5.0) is True

        with store.connection(True) as lock_db2:
            lp2 = int(lock_db2.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"])  # type: ignore[index]
            lock_db2.execute("SELECT id FROM runs WHERE id = %s FOR UPDATE", (run2["id"],))
            proceed_thr_b.set()
            saw_b_lock = False
            deadline2 = time.monotonic() + 5.0
            while time.monotonic() < deadline2:
                with store.connection() as probe_db2:
                    w2 = probe_db2.execute(
                        """SELECT pid FROM pg_stat_activity
                           WHERE datname = current_database()
                             AND pid <> %s
                             AND wait_event_type = 'Lock'
                             AND query LIKE '%%image_calls_reserved%%FOR UPDATE%%'""",
                        (lp2,),
                    ).fetchone()
                    if w2 is not None:
                        saw_b_lock = True
                        break
                await asyncio.sleep(0.02)
            assert saw_b_lock is True
            task_b.cancel()
            await asyncio.sleep(0.02)

        with pytest.raises(asyncio.CancelledError):
            await task_b
        await asyncio.sleep(0.05)
        monkeypatch.setattr(model_recovery, "blocked", orig_blocked)

        # Release sibling A's HTTP response and confirm sibling A's slot & request remain intact (1, never 0 or 2!)
        release_first_http.set()
        out_a = _parse_tool_json(await task_a)
        assert out_a["remaining_image_calls"] == 1

    assert http_calls_b == 1
    assert budget2.calls_reserved == 1
    reloaded2 = RunBudget.from_run(run2, store)
    assert reloaded2.calls_reserved == 1
    assert reloaded2.image_calls_reserved == 1
    with store.connection() as db:
        r2_db = db.execute("SELECT image_calls_reserved FROM runs WHERE id = %s", (run2["id"],)).fetchone()
        rmr2 = db.execute(
            "SELECT COALESCE(SUM(count), 0) AS n FROM run_model_requests WHERE run = %s",
            (run2["id"],),
        ).fetchone()
        assert r2_db is not None and int(r2_db["image_calls_reserved"]) == 1
        assert rmr2 is not None and int(rmr2["n"]) == 1


async def test_round1_fix_i05_retry_lease_fencing_i07_echoed_400_and_i08_budget_parity(
    ig_workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import json
    from types import SimpleNamespace

    import httpx

    from agentos import model_connections, model_recovery
    from agentos.deep_model import FatalRunError, RunBudget
    from agentos.image_generation import build_generate_image_tool
    from agentos.tool_lifecycle import ToolProblem

    store, api, _master = ig_workspace
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "R1 Retry Nano",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-r1-retry",
            "model": "gemini-2.5-flash-image",
            "api_key": "R1_KEY_578",
        },
    ).json()
    ag = api.post(
        "/api/agents",
        json={
            "name": "R1 Retry Designer",
            "instructions": "Test I-05, I-07, I-08.",
            "image_model_connection": nano["id"],
            "max_image_calls": 6,
        },
    ).json()

    def _claim_fresh(tag: str) -> tuple[dict, dict]:
        t = api.post(
            "/api/tasks",
            json={"text": f"Task {tag}", "request_id": f"req-r1-{tag}", "agent_id": ag["id"]},
        ).json()
        while True:
            r = store.claim()
            assert r is not None
            if r["task"] == t["id"]:
                break
            with store.connection(True) as db:
                db.execute("UPDATE runs SET state = 'failed' WHERE id = %s", (r["id"],))
        with store.connection() as db:
            b = model_connections.binding(db, str(r["id"]), "image_gen")
        return r, b

    # --- I-05a: Lease expires during retry cooldown check -> MUST stop before Attempt 2 HTTP call (only 1 request)! ---
    async def _exercise_i05_mode(lose_mode: str) -> None:
        run_5, bind_5 = _claim_fresh(f"i05-{lose_mode}")
        reqs_5: list[dict] = []
        blocked_calls = 0
        orig_blocked = model_recovery.blocked

        def _blocked_lose_lease(st, r_meta, sc, stage="agent"):
            nonlocal blocked_calls
            blocked_calls += 1
            if blocked_calls == 2:
                with st.connection(True) as db:
                    if lose_mode == "expired":
                        db.execute(
                            "UPDATE runs SET lease_until = %s WHERE id = %s",
                            (time.time() - 10.0, run_5["id"]),
                        )
                    else:
                        db.execute(
                            "UPDATE runs SET lease = 'worker-2-new-lease', lease_until = %s WHERE id = %s",
                            (time.time() + 120.0, run_5["id"]),
                        )
            return orig_blocked(st, r_meta, sc, stage)

        monkeypatch.setattr(model_recovery, "blocked", _blocked_lose_lease)

        def _handler_5(req: httpx.Request) -> httpx.Response:
            reqs_5.append(json.loads(req.content.decode("utf-8")))
            if len(reqs_5) == 1:
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "code": 400,
                            "message": "Invalid argument: imageSize is not supported",
                            "status": "INVALID_ARGUMENT",
                        }
                    },
                )
            return httpx.Response(200, json=_gemini_img_reply(_make_png_bytes(4, 4)))

        b_5 = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_5)) as http_5:
            tool_5 = build_generate_image_tool(
                store=store,
                run=run_5,
                http=http_5,
                image_binding=bind_5,
                budget=b_5,
                execution_scope="main",
                effective_agent_id=ag["id"],
                attachments_root="/attachments",
                generated_root="/generated",
                main_gen_scope="main",
                allowed_system_tools=("read_file", "export_file"),
                primary_input_media=(),
                max_image_calls=6,
                get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
            )
            with pytest.raises(FatalRunError) as exc_5:
                await tool_5.coroutine(
                    runtime=SimpleNamespace(tool_call_id=f"tc-i05-{lose_mode}", state={}),
                    prompt="Retry loses lease",
                    aspect_ratio="16:9",
                    size="2K",
                )  # type: ignore[misc]
            assert exc_5.value.code == "superseded"

        monkeypatch.setattr(model_recovery, "blocked", orig_blocked)
        assert len(reqs_5) == 1  # Attempt 2 was NEVER sent upstream!
        assert b_5.calls_reserved == 1
        assert b_5.input_tokens_reserved == 0
        with store.connection() as db:
            rmr_5 = db.execute(
                "SELECT COALESCE(SUM(count), 0) AS n FROM run_model_requests WHERE run = %s",
                (run_5["id"],),
            ).fetchone()
            mc_5 = db.execute(
                "SELECT COUNT(*) AS n FROM model_calls WHERE run = %s",
                (run_5["id"],),
            ).fetchone()
            assert rmr_5 is not None and int(rmr_5["n"]) == 1
            assert mc_5 is not None and int(mc_5["n"]) == 0

    await _exercise_i05_mode("expired")
    await _exercise_i05_mode("takeover")

    # --- I-07: Generic 400 echoing request body makes 1 HTTP call; explicit fieldViolations imageSize 400 makes 2 HTTP calls ---
    run_7a, bind_7a = _claim_fresh("i07-echo")
    reqs_7a: list[dict] = []

    def _handler_7a(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        reqs_7a.append(body)
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 400,
                    "message": "Invalid prompt syntax",
                    "status": "INVALID_ARGUMENT",
                },
                "request": body,
            },
        )

    b_7a = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_7a)) as http_7a:
        tool_7a = build_generate_image_tool(
            store=store,
            run=run_7a,
            http=http_7a,
            image_binding=bind_7a,
            budget=b_7a,
            execution_scope="main",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file",),
            primary_input_media=(),
            max_image_calls=6,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        res_7a = _parse_tool_json(
            await tool_7a.coroutine(
                runtime=SimpleNamespace(tool_call_id="tc-7a", state={}),
                prompt="Echoed 400 should not retry",
                aspect_ratio="16:9",
                size="2K",
            )  # type: ignore[misc]
        )
    assert res_7a["error"] == "image_request_rejected"
    assert len(reqs_7a) == 1  # Zero retry despite echoed request containing imageSize!

    run_7b, bind_7b = _claim_fresh("i07-fv")
    reqs_7b: list[dict] = []

    def _handler_7b(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        reqs_7b.append(body)
        if len(reqs_7b) == 1:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "code": 400,
                        "message": "Bad request",
                        "details": [
                            {
                                "fieldViolations": [
                                    {
                                        "field": "generationConfig.imageConfig.imageSize",
                                        "description": "Unsupported field",
                                    }
                                ]
                            }
                        ],
                    }
                },
            )
        return httpx.Response(200, json=_gemini_img_reply(_make_png_bytes(4, 4)))

    b_7b = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_7b)) as http_7b:
        tool_7b = build_generate_image_tool(
            store=store,
            run=run_7b,
            http=http_7b,
            image_binding=bind_7b,
            budget=b_7b,
            execution_scope="main",
            effective_agent_id=ag["id"],
            attachments_root="/attachments",
            generated_root="/generated",
            main_gen_scope="main",
            allowed_system_tools=("read_file",),
            primary_input_media=(),
            max_image_calls=6,
            get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
        )
        res_7b = _parse_tool_json(
            await tool_7b.coroutine(
                runtime=SimpleNamespace(tool_call_id="tc-7b", state={}),
                prompt="Explicit fieldViolation retries once",
                aspect_ratio="4:3",
                size="2K",
            )  # type: ignore[misc]
        )
    assert "file_id" in res_7b
    assert len(reqs_7b) == 2
    assert reqs_7b[0]["generationConfig"]["imageConfig"] == {"aspectRatio": "4:3", "imageSize": "2K"}
    assert reqs_7b[1]["generationConfig"] == {
        "responseModalities": ["TEXT", "IMAGE"],
        "imageConfig": {"aspectRatio": "4:3"},
    }
    with store.connection() as db:
        r7_row = db.execute("SELECT image_calls_reserved FROM runs WHERE id = %s", (run_7b["id"],)).fetchone()
        rmr7 = db.execute(
            "SELECT COALESCE(SUM(count), 0) AS n FROM run_model_requests WHERE run = %s",
            (run_7b["id"],),
        ).fetchone()
        assert r7_row is not None and int(r7_row["image_calls_reserved"]) == 1
        assert rmr7 is not None and int(rmr7["n"]) == 2

    # --- I-08: Zero RunBudget drift across JSON [], JSON null, non-JSON, HTTP 400, and 200 missing promptTokenCount ---
    valid_no_inp_payload = _gemini_img_reply(
        _make_png_bytes(4, 4),
        usage={"candidatesTokenCount": 120},
    )
    cases_8: list[tuple[str, httpx.Response, int | None]] = [
        ("json-array", httpx.Response(200, content=b"[]", headers={"Content-Type": "application/json"}), 0),
        ("json-null", httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"}), 0),
        ("non-json", httpx.Response(200, content=b"<<<malformed>>>", headers={"Content-Type": "text/plain"}), 0),
        ("http-400", httpx.Response(400, json={"error": {"message": "Invalid prompt"}}), 0),
        ("ok-missing-inp", httpx.Response(200, json=valid_no_inp_payload), None),
    ]
    assert ToolProblem is not None
    for label, resp_8, expected_fixed in cases_8:
        run_8, bind_8 = _claim_fresh(f"i08-{label}")
        b_8 = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r, r=resp_8: r)
        ) as http_8:
            tool_8 = build_generate_image_tool(
                store=store,
                run=run_8,
                http=http_8,
                image_binding=bind_8,
                budget=b_8,
                execution_scope="main",
                effective_agent_id=ag["id"],
                attachments_root="/attachments",
                generated_root="/generated",
                main_gen_scope="main",
                allowed_system_tools=("read_file",),
                primary_input_media=(),
                max_image_calls=6,
                get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
            )
            await tool_8.coroutine(
                runtime=SimpleNamespace(tool_call_id=f"tc-8-{label}", state={}),
                prompt="Measure budget settlement parity across reload " * 4,
            )  # type: ignore[misc]
        reloaded_8 = RunBudget.from_run(run_8, store)
        assert reloaded_8.calls_reserved == b_8.calls_reserved == 1, label
        assert reloaded_8.input_tokens_reserved == b_8.input_tokens_reserved, label
        if expected_fixed is not None:
            assert b_8.input_tokens_reserved == expected_fixed, label
        else:
            assert b_8.input_tokens_reserved > 0, label


def test_round1_fix_i09_zoom_modal_language_selector_wired() -> None:
    from pathlib import Path

    static_dir = Path(__file__).resolve().parent.parent / "src" / "agentos" / "static"
    ws_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    assert 'lang("zoom-locale")' in ws_js
    assert 'zoomDialog.addEventListener("change"' in ws_js


async def test_round2_fix_i07_strict_size_400_counterexamples_and_i10_error_tool_message_no_echo(
    ig_workspace,
) -> None:
    import asyncio
    import base64
    import json
    from types import SimpleNamespace

    import httpx

    from agentos import model_connections
    from agentos.deep_model import RunBudget
    from agentos.image_generation import build_generate_image_tool
    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace
    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "R2 Chat",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4-mini",
            "input_media": [],
            "default": True,
        },
    ).json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "R2 Nano",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-r2",
            "model": "gemini-2.5-flash-image",
            "input_media": ["image"],
            "api_key": "R2_KEY_710",
        },
    ).json()
    ag = api.post(
        "/api/agents",
        json={
            "name": "R2 Designer",
            "instructions": "Test I-07 and I-10.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).json()

    def _claim_fresh(tag: str) -> tuple[dict, dict]:
        t = api.post(
            "/api/tasks",
            json={"text": f"Task {tag}", "request_id": f"req-r2-{tag}", "agent_id": ag["id"]},
        ).json()
        while True:
            r = store.claim()
            assert r is not None
            if r["task"] == t["id"]:
                break
            with store.connection(True) as db:
                db.execute("UPDATE runs SET state = 'failed' WHERE id = %s", (r["id"],))
        with store.connection() as db:
            b = model_connections.binding(db, str(r["id"]), "image_gen")
        return r, b

    # --- I-07 Counterexamples: ALL 4 must make ONLY 1 HTTP request and 1 physical run_model_requests! ---
    negative_400_factories = [
        (
            "inline-msg-echo",
            lambda req_str: {
                "error": {
                    "code": 400,
                    "message": f"Invalid prompt syntax. Received request: {req_str}",
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
        (
            "other-field-violation-quoting-size",
            lambda _req_str: {
                "error": {
                    "code": 400,
                    "message": "Invalid argument",
                    "details": [
                        {
                            "fieldViolations": [
                                {
                                    "field": "contents[0].parts[0].text",
                                    "description": "Invalid prompt syntax: imageSize=2K",
                                }
                            ]
                        }
                    ],
                }
            },
        ),
        (
            "field-imagesizelimit",
            lambda _req_str: {
                "error": {
                    "code": 400,
                    "message": "Invalid argument: imageSizeLimit is not supported",
                    "details": [
                        {
                            "fieldViolations": [
                                {
                                    "field": "generationConfig.imageConfig.imageSizeLimit",
                                    "description": "Unsupported field",
                                }
                            ]
                        }
                    ],
                }
            },
        ),
        (
            "msg-imagesizelimit-only",
            lambda _req_str: {
                "error": {
                    "code": 400,
                    "message": "Invalid argument: imageSizeLimit is not supported",
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
        (
            "short-msg-unsupported-imagesizelimit",
            lambda _req_str: {
                "error": {
                    "code": 400,
                    "message": "Unsupported imageSizeLimit",
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
    ]

    for neg_label, make_err_json in negative_400_factories:
        run_n, bind_n = _claim_fresh(f"i07-neg-{neg_label}")
        seen_bodies: list[dict] = []

        def _neg_handler(req: httpx.Request, fn=make_err_json, bucket=seen_bodies) -> httpx.Response:
            raw = req.content.decode("utf-8")
            bucket.append(json.loads(raw))
            return httpx.Response(400, json=fn(raw))

        b_n = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
        async with httpx.AsyncClient(transport=httpx.MockTransport(_neg_handler)) as http_n:
            tool_n = build_generate_image_tool(
                store=store,
                run=run_n,
                http=http_n,
                image_binding=bind_n,
                budget=b_n,
                execution_scope="main",
                effective_agent_id=ag["id"],
                attachments_root="/attachments",
                generated_root="/generated",
                main_gen_scope="main",
                allowed_system_tools=("read_file",),
                primary_input_media=(),
                max_image_calls=8,
                get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
            )
            out_n = _parse_tool_json(
                await tool_n.coroutine(
                    runtime=SimpleNamespace(tool_call_id=f"tc-{neg_label}", state={}),
                    prompt="Counterexample 400 test",
                    aspect_ratio="16:9",
                    size="2K",
                )  # type: ignore[misc]
            )
        assert out_n["error"] == "image_request_rejected", neg_label
        assert len(seen_bodies) == 1, neg_label
        with store.connection() as db:
            rmr_n = db.execute(
                "SELECT COALESCE(SUM(count), 0) AS n FROM run_model_requests WHERE run = %s",
                (run_n["id"],),
            ).fetchone()
            assert rmr_n is not None and int(rmr_n["n"]) == 1, neg_label
            with store.connection(True) as wdb:
                wdb.execute("UPDATE runs SET state = 'failed' WHERE id = %s", (run_n["id"],))

    # --- I-07 Positive controls: explicit imageSize rejection still retries once (2 HTTP calls, strips only imageSize) ---
    positive_400_payloads = [
        (
            "explicit-msg",
            {
                "error": {
                    "code": 400,
                    "message": "Invalid argument: imageSize is not supported",
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
        (
            "short-unsupported-imagesize",
            {
                "error": {
                    "code": 400,
                    "message": "Unsupported imageSize",
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
        (
            "short-unsupported-image-size",
            {
                "error": {
                    "code": 400,
                    "message": "Unsupported image_size",
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
        (
            "short-invalid-imagesize",
            {
                "error": {
                    "code": 400,
                    "message": "Invalid imageSize",
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
        (
            "proto-unknown-name",
            {
                "error": {
                    "code": 400,
                    "message": 'Invalid JSON payload received. Unknown name "imageSize" at \'generation_config.image_config\': Cannot find field.',
                    "status": "INVALID_ARGUMENT",
                }
            },
        ),
        (
            "exact-field-violation",
            {
                "error": {
                    "code": 400,
                    "message": "Invalid argument",
                    "details": [
                        {
                            "fieldViolations": [
                                {
                                    "field": "generationConfig.imageConfig.imageSize",
                                    "description": "Field is not supported",
                                }
                            ]
                        }
                    ],
                }
            },
        ),
    ]
    for pos_label, err_payload in positive_400_payloads:
        run_p, bind_p = _claim_fresh(f"i07-pos-{pos_label}")
        pos_bodies: list[dict] = []

        def _pos_handler(req: httpx.Request, ep=err_payload, bucket=pos_bodies) -> httpx.Response:
            bucket.append(json.loads(req.content.decode("utf-8")))
            if len(bucket) == 1:
                return httpx.Response(400, json=ep)
            return httpx.Response(200, json=_gemini_img_reply(_make_png_bytes(4, 4)))

        b_p = RunBudget(max_input_tokens=100_000, max_model_calls=10, max_run_seconds=300)
        async with httpx.AsyncClient(transport=httpx.MockTransport(_pos_handler)) as http_p:
            tool_p = build_generate_image_tool(
                store=store,
                run=run_p,
                http=http_p,
                image_binding=bind_p,
                budget=b_p,
                execution_scope="main",
                effective_agent_id=ag["id"],
                attachments_root="/attachments",
                generated_root="/generated",
                main_gen_scope="main",
                allowed_system_tools=("read_file",),
                primary_input_media=(),
                max_image_calls=8,
                get_active_checkpoint_ref=lambda: asyncio.sleep(0, result=None),
            )
            out_p = _parse_tool_json(
                await tool_p.coroutine(
                    runtime=SimpleNamespace(tool_call_id=f"tc-{pos_label}", state={}),
                    prompt="Positive 400 retry test",
                    aspect_ratio="3:2",
                    size="2K",
                )  # type: ignore[misc]
            )
        assert "file_id" in out_p, pos_label
        assert len(pos_bodies) == 2, pos_label
        assert pos_bodies[0]["generationConfig"]["imageConfig"] == {"aspectRatio": "3:2", "imageSize": "2K"}
        assert pos_bodies[1]["generationConfig"] == {
            "responseModalities": ["TEXT", "IMAGE"],
            "imageConfig": {"aspectRatio": "3:2"},
        }
        assert pos_bodies[1]["contents"] == pos_bodies[0]["contents"], pos_label
        with store.connection() as db:
            rp_row = db.execute(
                "SELECT image_calls_reserved FROM runs WHERE id = %s",
                (run_p["id"],),
            ).fetchone()
            rmr_p = db.execute(
                "SELECT COALESCE(SUM(count), 0) AS n FROM run_model_requests WHERE run = %s",
                (run_p["id"],),
            ).fetchone()
            assert rp_row is not None and int(rp_row["image_calls_reserved"]) == 1, pos_label
            assert rmr_p is not None and int(rmr_p["n"]) == 2, pos_label
        with store.connection(True) as wdb:
            wdb.execute("UPDATE runs SET state = 'completed' WHERE id = %s", (run_p["id"],))

    # --- I-10: Invalid/missing/duplicate source_images paths must NEVER echo caller image data/markers into error ToolMessage or receipts! ---
    png_tiny = _make_png_bytes(4, 4, (77, 88, 99))
    tiny_b64 = base64.b64encode(png_tiny).decode("ascii")
    embedded_data_uri = f"data:image/png;base64,{tiny_b64}"
    att_marker = "RAW_MARKER_ATT_PAYLOAD_991"
    gen_marker = "RAW_MARKER_GEN_PAYLOAD_992"
    dup_marker = "RAW_MARKER_DUP_PAYLOAD_993"

    t_i10 = api.post(
        "/api/tasks",
        json={"text": "Test I-10 all 3 branches", "request_id": "req-r2-i10", "agent_id": ag["id"]},
    ).json()

    captured_tool_msgs: list[str] = []
    i10_chat_turn = 0
    i10_gem_calls = 0

    def _i10_handler(req: httpx.Request) -> httpx.Response:
        nonlocal i10_chat_turn, i10_gem_calls
        if "/openai/v1/" in str(req.url):
            body = json.loads(req.content.decode("utf-8"))
            for m in body.get("messages", []):
                if m.get("role") == "tool":
                    captured_tool_msgs.append(json.dumps(m))
            i10_chat_turn += 1
            if i10_chat_turn == 1:
                return httpx.Response(
                    200,
                    json=_openai_chat_reply(
                        "",
                        [
                            {
                                "id": "tc-att-datauri",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Attachment embedded data URI",
                                    "source_images": [f"/attachments/{embedded_data_uri}"],
                                },
                            },
                            {
                                "id": "tc-att-notfound",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Attachment missing lookup",
                                    "source_images": [f"/attachments/{att_marker}/source.png"],
                                },
                            },
                            {
                                "id": "tc-gen-notfound",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Generated missing lookup",
                                    "source_images": [f"/generated/main/{gen_marker}.png"],
                                },
                            },
                            {
                                "id": "tc-dup-path",
                                "name": "generate_image",
                                "args": {
                                    "prompt": "Duplicate path error",
                                    "source_images": [
                                        f"/attachments/{dup_marker}/source.png",
                                        f"/attachments/{dup_marker}/source.png",
                                    ],
                                },
                            },
                        ],
                    ),
                )
            return httpx.Response(200, json=_openai_chat_reply("I-10 verified."))
        i10_gem_calls += 1
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_i10_handler)) as http_10:
        worker = Worker(store, ChatModel(http_10), lambda *_a: {})
        while await worker.once():
            pass

    assert i10_gem_calls == 0
    assert len(captured_tool_msgs) == 4
    joined_tool_msgs = "\n".join(captured_tool_msgs)
    for forbidden in ("data:image", tiny_b64[:12], att_marker, gen_marker, dup_marker):
        assert forbidden not in joined_tool_msgs, forbidden

    with store.connection() as db:
        r10 = db.execute(
            "SELECT id, image_calls_reserved FROM runs WHERE task = %s",
            (t_i10["id"],),
        ).fetchone()
        assert r10 is not None and int(r10["image_calls_reserved"]) == 0
        tcs_10 = db.execute(
            "SELECT call_id, status, args, result FROM tool_calls WHERE run = %s AND name = 'generate_image'",
            (r10["id"],),
        ).fetchall()
        assert len(tcs_10) == 4
        res_dump_10 = json.dumps([r["result"] for r in tcs_10])
        for forbidden in ("data:image", tiny_b64[:12], att_marker, gen_marker, dup_marker):
            assert forbidden not in res_dump_10, forbidden
        args_dump_10 = json.dumps([r["args"] for r in tcs_10])
        assert "data:image" not in args_dump_10
        assert tiny_b64[:12] not in args_dump_10


def test_round2_fix_i11_zoom_modal_escape_restores_focus_after_locale_redraw() -> None:
    from pathlib import Path

    static_dir = Path(__file__).resolve().parent.parent / "src" / "agentos" / "static"
    ws_js = (static_dir / "workspace.js").read_text(encoding="utf-8")
    assert 'zoomDialog.addEventListener("cancel"' in ws_js
    assert 'prev && path() === "thread/" + prev.threadId' in ws_js


async def test_med_generate_image_span_records_safety_and_upstream_http_diagnostics(
    ig_workspace,
) -> None:
    import json

    import httpx

    from agentos.runtime import ChatModel, Worker

    store, api, _master = ig_workspace
    local_chat = api.post(
        "/api/model-connections",
        json={
            "name": "Chat MED",
            "kind": "chat",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "default": True,
        },
    ).raise_for_status().json()
    nano = api.post(
        "/api/model-connections",
        json={
            "name": "Image MED",
            "kind": "image",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-img-med",
            "model": "gemini-2.5-flash-image",
            "api_key": "AIzaSyImgMedSecret1234567890",
        },
    ).raise_for_status().json()
    ag = api.post(
        "/api/agents",
        json={
            "name": "ImageMedAgent",
            "instructions": "Generate images.",
            "model_connection": local_chat["id"],
            "image_model_connection": nano["id"],
            "max_image_calls": 8,
        },
    ).raise_for_status().json()

    t_img = api.post(
        "/api/tasks",
        json={"text": "Try safety and 400", "request_id": "req-med-img-1", "agent_id": ag["id"]},
    ).raise_for_status().json()

    chat_turn = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_turn
        if request.url.path.startswith("/gemini-img-med/"):
            g_body = json.loads(request.content)
            p_txt = g_body["contents"][0]["parts"][-1]["text"]
            if "safety" in p_txt:
                return httpx.Response(
                    200,
                    json={
                        "candidates": [{"finishReason": "IMAGE_SAFETY", "content": {"parts": []}}],
                        "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 0},
                    },
                    request=request,
                )
            return httpx.Response(
                400,
                headers={"x-goog-request-id": "req_img_med_400"},
                json={
                    "error": {
                        "code": 400,
                        "status": "INVALID_ARGUMENT",
                        "message": "Unsupported aspect ratio on http://127.0.0.1:18980/gemini-img-med?key=AIzaSyImgLeak12345678901234",
                    }
                },
                request=request,
            )
        chat_turn += 1
        if chat_turn == 1:
            return httpx.Response(
                200,
                json=_openai_chat_reply(
                    "",
                    [
                        {"id": "img_safe", "name": "generate_image", "args": {"prompt": "safety trigger"}},
                        {"id": "img_400", "name": "generate_image", "args": {"prompt": "400 trigger"}},
                    ],
                ),
                request=request,
            )
        return httpx.Response(200, json=_openai_chat_reply("Handled image errors."), request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        assert await Worker(store, ChatModel(http), lambda *_a: {}).once()

    traces = api.get(f"/api/threads/{t_img['thread_id']}/traces").raise_for_status().json()
    img_spans = [
        s
        for s in traces["runs"][0]["current_attempt"]["spans"]
        if s["operation"] == "execute_tool" and s["name"] == "generate_image"
    ]
    assert len(img_spans) == 2
    by_code = {s["error_code"]: s for s in img_spans}
    sp_safe = by_code["image_safety_blocked"]
    assert sp_safe["attributes"]["agentos.error"]["finish_reason"] == "IMAGE_SAFETY"
    assert sp_safe["payload"]["error_detail"]["safety_reason"] == "IMAGE_SAFETY"

    sp_400 = by_code["image_request_rejected"]
    assert sp_400["attributes"]["agentos.error"]["http_status"] == 400
    assert sp_400["attributes"]["agentos.error"]["provider_code"] == "INVALID_ARGUMENT"
    assert sp_400["attributes"]["agentos.error"]["request_id"] == "req_img_med_400"
    assert "Unsupported aspect ratio" in sp_400["attributes"]["agentos.error"]["summary"]

    dumped = json.dumps(img_spans, ensure_ascii=False)
    assert "127.0.0.1:18980" not in dumped
    assert "AIzaSyImgLeak12345678901234" not in dumped

