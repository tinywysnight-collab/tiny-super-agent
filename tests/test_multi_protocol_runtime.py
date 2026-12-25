"""End-to-end TDD suite for native OpenAI, Anthropic, and Gemini runtime execution using ProtocolStub."""

from __future__ import annotations

import io
import json
import warnings
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image
from protocol_stub import ProtocolStub, create_stub_app
from pypdf import PdfWriter
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


@pytest.fixture
def mp_env(pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    master = Fernet.generate_key().decode()
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", master)
    # Synthetic environment keys that MUST NEVER leak onto wire requests
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-leak-openai-0123456789")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env-leak-claude-0123456789")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyEnvLeakGemini0123456789012345")
    monkeypatch.setenv("GOOGLE_API_KEY", "AIzaSyEnvLeakGoogle0123456789012345")

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    stub = ProtocolStub()
    stub_app = create_stub_app(stub)
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        login(api)
        yield store, api, stub, stub_app


async def _noop_tool(_name: str, _args: dict[str, Any]) -> object:
    return {}


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(20, 180, 60))
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_blank_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(buf)
    return buf.getvalue()


def _make_searchable_pdf_bytes(marker: str = "BLUE-29") -> bytes:
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=200)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)
    resources = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})})
    page[NameObject("/Resources")] = resources
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 14 Tf 20 100 Td ({marker} searchable document) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


async def test_protocol_headers_env_isolation_keyless_and_redirect_rejection(mp_env: Any) -> None:
    store, api, stub, stub_app = mp_env

    c_oai = api.post(
        "/api/model-connections",
        json={
            "name": "OpenAI Main",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "api_key": "sk-conn-openai",
            "default": True,
        },
    ).raise_for_status().json()
    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Primary",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-conn-claude",
        },
    ).raise_for_status().json()
    c_gem = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Pro",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyConnGeminiKey012345678901",
        },
    ).raise_for_status().json()
    c_keyless = api.post(
        "/api/model-connections",
        json={
            "name": "Keyless Probe",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic-probe",
            "model": "claude-sonnet-4-6",
        },
    ).raise_for_status().json()
    c_redir = api.post(
        "/api/model-connections",
        json={
            "name": "Redirect Probe",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-redirect",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyRedirectProbe012345678901",
        },
    ).raise_for_status().json()

    threads: dict[str, str] = {}
    for label, conn in (
        ("oai", c_oai),
        ("ant", c_ant),
        ("gem", c_gem),
        ("keyless", c_keyless),
        ("redir", c_redir),
    ):
        ag = api.post(
            "/api/agents",
            json={
                "name": f"Agent-{label}",
                "instructions": "Reply briefly.",
                "tools": [],
                "model_connection": conn["id"],
            },
        ).raise_for_status().json()
        t = api.post(
            "/api/tasks",
            json={"text": f"Hello {label}", "request_id": f"req-{label}", "agent_id": ag["id"]},
        ).raise_for_status().json()
        threads[label] = t["thread_id"]

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        worker = Worker(store, ChatModel(http), _noop_tool)
        for _ in range(5):
            assert await worker.once()

    for ok_lbl, expected_text in (
        ("oai", "Stub OpenAI response"),
        ("ant", "Stub Anthropic response"),
        ("gem", "Stub Gemini response"),
        ("keyless", "Stub Anthropic response"),
    ):
        detail = api.get(f"/api/threads/{threads[ok_lbl]}").raise_for_status().json()
        assert detail["status"] == "completed"
        assert detail["messages"][-1]["text"] == expected_text

    redir_detail = api.get(f"/api/threads/{threads['redir']}").raise_for_status().json()
    assert redir_detail["status"] == "failed"

    st = stub.state()
    assert st["redirect_sink_count"] == 0
    assert len(st["by_prefix"]["/gemini-redirect"]) == 1

    oai_req = st["by_prefix"]["/openai/v1"][0]
    assert oai_req["subpath"] == "/chat/completions"
    assert oai_req["headers"].get("authorization") == "Bearer sk-conn-openai"

    ant_req = st["by_prefix"]["/anthropic"][0]
    assert ant_req["subpath"] == "/v1/messages"
    assert ant_req["headers"].get("x-api-key") == "sk-ant-conn-claude"
    assert "authorization" not in ant_req["headers"]
    assert ant_req["headers"].get("anthropic-version") == "2023-06-01"

    gem_req = st["by_prefix"]["/gemini"][0]
    assert gem_req["subpath"].startswith("/v1beta/models/gemini-2.5-pro:")
    assert gem_req["headers"].get("x-goog-api-key") == "AIzaSyConnGeminiKey012345678901"
    assert "key=" not in gem_req["query"]

    kl_req = st["by_prefix"]["/anthropic-probe"][0]
    for hdr in ("authorization", "x-api-key", "x-goog-api-key"):
        assert hdr not in kl_req["headers"]
    raw_all = json.dumps(st["requests"])
    for leaked_env in ("env-leak", "__agentos_anonymous__"):
        assert leaked_env not in raw_all


async def test_reasoning_bounds_complete_omission_tight_exhausted_and_422_downgrade(
    mp_env: Any,
) -> None:
    store, api, stub, stub_app = mp_env

    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Primary",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "context_window": 128000,
            "default": True,
        },
    ).raise_for_status().json()
    c_tight = api.post(
        "/api/model-connections",
        json={
            "name": "Claude TightWindow",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic-tight",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "context_window": 1200,
        },
    ).raise_for_status().json()
    c_exhausted = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Exhausted",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic-exhausted",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "context_window": 128,
        },
    ).raise_for_status().json()
    c_gem25 = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini 2.5",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini25",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyGem25Key012345678901234",
        },
    ).raise_for_status().json()
    c_gem31 = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini 3.1",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini31",
            "model": "gemini-3.1-pro-preview",
            "api_key": "AIzaSyGem31Key012345678901234",
        },
    ).raise_for_status().json()

    # 1. reasoning_enabled=False MUST completely omit thinking / thinkingConfig across Anthropic & Gemini
    for lbl, conn in (("ant-off", c_ant), ("g25-off", c_gem25), ("g31-off", c_gem31)):
        ag = api.post(
            "/api/agents",
            json={
                "name": f"Off-{lbl}",
                "instructions": "Concise.",
                "capability_groups": [],
                "tools": [],
                "model_connection": conn["id"],
                "reasoning_enabled": False,
            },
        ).raise_for_status().json()
        api.post(
            "/api/tasks",
            json={"text": "Hi", "request_id": f"r-{lbl}", "agent_id": ag["id"]},
        ).raise_for_status()

    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            worker = Worker(store, ChatModel(http), _noop_tool)
            for _ in range(3):
                assert await worker.once()

    user_warnings = [w for w in caught_warnings if issubclass(w.category, UserWarning)]
    assert user_warnings == [], f"Unexpected warnings: {[str(w.message) for w in user_warnings]}"

    assert "thinking" not in stub.by_prefix["/anthropic"][0]["json"]
    g25_off_cfg = stub.by_prefix["/gemini25"][0]["json"].get("generationConfig", {})
    assert "thinkingConfig" not in g25_off_cfg and "thinking_config" not in g25_off_cfg
    g31_off_cfg = stub.by_prefix["/gemini31"][0]["json"].get("generationConfig", {})
    assert "thinkingConfig" not in g31_off_cfg and "thinking_config" not in g31_off_cfg

    # 2. reasoning_enabled=True across Anthropic (normal, tight, exhausted), Gemini 2.5, and Gemini 3.1
    with store.connection() as db:
        est_row = db.execute(
            "SELECT (data->>'estimated_input')::int AS est FROM run_events WHERE kind = 'model_request' ORDER BY seq ASC LIMIT 1"
        ).fetchone()
    base_est = int(est_row["est"]) if est_row and est_row["est"] else 2000
    c_tight = api.put(
        f"/api/model-connections/{c_tight['id']}",
        json={
            "name": "Claude TightWindow",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic-tight",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "context_window": base_est + 1600,
        },
    ).raise_for_status().json()
    stub.reset()
    ag_ant_on = api.post(
        "/api/agents",
        json={
            "name": "AntOn",
            "instructions": "Think.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_ant["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "high",
        },
    ).raise_for_status().json()
    ag_tight = api.post(
        "/api/agents",
        json={
            "name": "AntTight",
            "instructions": "Short.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_tight["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "high",
        },
    ).raise_for_status().json()
    ag_exhaust = api.post(
        "/api/agents",
        json={
            "name": "AntExhaust",
            "instructions": "Exhausted context window test " * 25,
            "capability_groups": [],
            "tools": [],
            "model_connection": c_exhausted["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "low",
        },
    ).raise_for_status().json()
    ag_g25_on = api.post(
        "/api/agents",
        json={
            "name": "G25On",
            "instructions": "Think.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_gem25["id"],
            "fallback_model_connection": c_gem31["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "max",
        },
    ).raise_for_status().json()
    ag_g31_on = api.post(
        "/api/agents",
        json={
            "name": "G31On",
            "instructions": "Think.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_gem31["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "max",
        },
    ).raise_for_status().json()

    api.post("/api/tasks", json={"text": "Solve", "request_id": "on-ant", "agent_id": ag_ant_on["id"]}).raise_for_status()
    t_tight = api.post("/api/tasks", json={"text": "Solve", "request_id": "on-tight", "agent_id": ag_tight["id"]}).raise_for_status().json()
    t_exh = api.post("/api/tasks", json={"text": "Solve " * 100, "request_id": "on-exh", "agent_id": ag_exhaust["id"]}).raise_for_status().json()
    api.post("/api/tasks", json={"text": "Solve", "request_id": "on-g25", "agent_id": ag_g25_on["id"]}).raise_for_status()
    api.post("/api/tasks", json={"text": "Solve", "request_id": "on-g31", "agent_id": ag_g31_on["id"]}).raise_for_status()

    with warnings.catch_warnings(record=True) as caught_on:
        warnings.simplefilter("always")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            worker = Worker(store, ChatModel(http), _noop_tool)
            for _ in range(5):
                assert await worker.once()

    assert [w for w in caught_on if issubclass(w.category, UserWarning)] == []

    ant_body = stub.by_prefix["/anthropic"][0]["json"]
    assert ant_body["thinking"] == {"type": "enabled", "budget_tokens": 16384}
    assert ant_body["max_tokens"] >= 16384 + 1024

    tight_detail = api.get(f"/api/threads/{t_tight['thread_id']}").json()
    assert tight_detail["status"] == "completed", (base_est, tight_detail.get("messages"))
    tight_body = stub.by_prefix["/anthropic-tight"][0]["json"]
    assert tight_body["max_tokens"] < 2048
    assert "thinking" not in tight_body

    # Exhausted window stops pre-dispatch with 0 HTTP requests!
    assert "/anthropic-exhausted" not in stub.by_prefix
    exh_detail = api.get(f"/api/threads/{t_exh['thread_id']}").json()
    assert exh_detail["status"] == "failed"
    assert exh_detail["messages"][-1]["text"] == "context_window_exceeded"

    # Gemini 2.5 sends thinking_budget ONLY; Gemini 3.1 sends thinking_level ONLY
    g25_tc = stub.by_prefix["/gemini25"][0]["json"]["generationConfig"]["thinkingConfig"]
    assert (g25_tc.get("include_thoughts") or g25_tc.get("includeThoughts")) is True
    assert (g25_tc.get("thinking_budget") or g25_tc.get("thinkingBudget")) == 24576
    assert "thinking_level" not in g25_tc and "thinkingLevel" not in g25_tc

    g31_tc = stub.by_prefix["/gemini31"][0]["json"]["generationConfig"]["thinkingConfig"]
    assert (g31_tc.get("include_thoughts") or g31_tc.get("includeThoughts")) is True
    g31_lvl = g31_tc.get("thinking_level") or g31_tc.get("thinkingLevel")
    assert str(g31_lvl).lower() in ("high", "xhigh")
    assert "thinking_budget" not in g31_tc and "thinkingBudget" not in g31_tc

    # 3. 422 rejecting thinkingConfig on Gemini 2.5 strips thinkingConfig on retry, while fallback Gemini 3.1 retains thinkingConfig!
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gemini25",
            "count": 1,
            "kind": "http_error",
            "status": 422,
            "body": {"error": {"code": 422, "message": "Invalid field: thinkingConfig is not supported"}},
        }
    )
    t_strip = api.post(
        "/api/tasks",
        json={"text": "Strip test", "request_id": "strip-422", "agent_id": ag_g25_on["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    assert api.get(f"/api/threads/{t_strip['thread_id']}").json()["status"] == "completed"
    assert len(stub.by_prefix["/gemini25"]) == 2
    assert "thinkingConfig" in stub.by_prefix["/gemini25"][0]["json"]["generationConfig"]
    assert "thinkingConfig" not in stub.by_prefix["/gemini25"][1]["json"].get("generationConfig", {})

    # Unrelated 400 fails immediately with 0 strip retries
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gemini31",
            "count": 1,
            "kind": "http_error",
            "status": 400,
            "body": {"error": {"code": 400, "message": "Invalid tool schema parameter format"}},
        }
    )
    t_bad400 = api.post(
        "/api/tasks",
        json={"text": "Unrelated 400", "request_id": "bad-400", "agent_id": ag_g31_on["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    assert len(stub.by_prefix["/gemini31"]) == 1
    assert api.get(f"/api/threads/{t_bad400['thread_id']}").json()["status"] == "failed"


async def test_multiblock_parallel_tools_isolated_replay_and_cross_protocol_failover(
    mp_env: Any,
) -> None:
    store, api, stub, stub_app = mp_env

    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Primary",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "default": True,
        },
    ).raise_for_status().json()
    c_gem = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Backup",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyGemKey01234567890123456",
        },
    ).raise_for_status().json()

    ag = api.post(
        "/api/agents",
        json={
            "name": "ClockAgent",
            "instructions": "Check clocks.",
            "capability_groups": ["conversation"],
            "tools": [],
            "model_connection": c_ant["id"],
            "fallback_model_connection": c_gem["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "low",
        },
    ).raise_for_status().json()

    # 1. Same-protocol two-turn Anthropic parallel tool calls with signed thinking + redacted_thinking
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "thinking": "Need UTC and Asia/Shanghai clocks",
            "signature": "sig-secret-turn1",
            "redacted_thinking": "enc-ciphertext-turn1",
            "text": "Checking clocks now.",
            "tool_calls": [
                {"id": "toolu_c1", "name": "current_time", "args": {"zone": "UTC"}},
                {"id": "toolu_c2", "name": "current_time", "args": {"zone": "Asia/Shanghai"}},
            ],
        }
    )
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "thinking": "Summarizing times",
            "signature": "sig-secret-turn2",
            "text": "Both clocks checked.",
        }
    )
    t1 = api.post(
        "/api/tasks",
        json={"text": "Check UTC and Shanghai", "request_id": "replay-same-1", "agent_id": ag["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    d1 = api.get(f"/api/threads/{t1['thread_id']}").raise_for_status().json()
    assert d1["status"] == "completed"
    assert d1["messages"][-1]["text"] == "Both clocks checked."

    # Verify Turn 2 Anthropic wire payload echoed signed thinking and redacted_thinking in exact order!
    turn2_msgs = stub.by_prefix["/anthropic"][1]["json"]["messages"]
    asst_turn1 = next(m for m in turn2_msgs if m["role"] == "assistant")
    block_types = [b["type"] for b in asst_turn1["content"]]
    assert block_types == ["thinking", "redacted_thinking", "text", "tool_use", "tool_use"]
    assert asst_turn1["content"][0]["signature"] == "sig-secret-turn1"
    assert asst_turn1["content"][1]["data"] == "enc-ciphertext-turn1"
    assert [b["id"] for b in asst_turn1["content"][3:]] == ["toolu_c1", "toolu_c2"]

    # Verify trace_payloads.input_delta excludes raw signatures and redacted_thinking ciphertext,
    # and chat spans record gen_ai.system == "anthropic"!
    traces = api.get(f"/api/threads/{t1['thread_id']}/traces").raise_for_status().json()
    raw_traces = json.dumps(traces)
    assert "sig-secret-turn1" not in raw_traces
    assert "enc-ciphertext-turn1" not in raw_traces
    chat_spans = [
        s
        for run_t in traces["runs"]
        for s in run_t["current_attempt"]["spans"]
        if s["operation"] == "chat"
    ]
    assert chat_spans and all(s["attributes"].get("gen_ai.system") == "anthropic" for s in chat_spans)

    # 2. Cross-protocol Turn 2 failover (Claude Turn 1 -> 529 x 3 on Turn 2 -> Gemini Backup) strips foreign replay!
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "thinking": "Turn 1 Anthropic thought",
            "signature": "sig-foreign-ant",
            "redacted_thinking": "enc-foreign-ant",
            "text": "Calling clock.",
            "tool_calls": [
                {"id": "toolu_x1", "name": "current_time", "args": {"zone": "UTC"}},
            ],
        }
    )
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 3,
            "kind": "http_error",
            "status": 529,
            "body": {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
        }
    )
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "text": "Completed on Gemini fallback.",
        }
    )
    t2 = api.post(
        "/api/tasks",
        json={"text": "Cross protocol failover", "request_id": "replay-cross-2", "agent_id": ag["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    d2 = api.get(f"/api/threads/{t2['thread_id']}").raise_for_status().json()
    assert d2["status"] == "completed"
    assert d2["messages"][-1]["text"] == "Completed on Gemini fallback."
    # 1 Turn-1 call + 3 single-request Turn-2 retries on /anthropic, then 1 call on /gemini!
    assert len(stub.by_prefix["/anthropic"]) == 4
    assert len(stub.by_prefix["/gemini"]) == 1
    gem_turn2_raw = json.dumps(stub.by_prefix["/gemini"][0]["json"])
    assert "sig-foreign-ant" not in gem_turn2_raw
    assert "enc-foreign-ant" not in gem_turn2_raw


async def test_single_source_null_safe_usage_across_protocols_and_json_gateway(
    mp_env: Any,
) -> None:
    store, api, stub, stub_app = mp_env

    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Priced",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "input_rate": 3.0,
            "cached_rate": 0.3,
            "output_rate": 15.0,
            "default": True,
        },
    ).raise_for_status().json()
    c_gem = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini Priced",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyGemKey01234567890123456",
            "input_rate": 1.25,
            "cached_rate": 0.3125,
            "output_rate": 10.0,
        },
    ).raise_for_status().json()

    ag_ant = api.post(
        "/api/agents",
        json={
            "name": "AntBilling",
            "instructions": "Bill accurately.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_ant["id"],
        },
    ).raise_for_status().json()
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "text": "Anthropic billed reply",
            "message_start_usage": {
                "input_tokens": 400,
                "cache_creation_input_tokens": 200,
                "cache_read_input_tokens": 1000,
                "output_tokens": 0,
            },
            "message_delta_usage": {"output_tokens": 300},
        }
    )
    t_ant = api.post(
        "/api/tasks",
        json={"text": "Price Anthropic", "request_id": "bill-ant", "agent_id": ag_ant["id"]},
    ).raise_for_status().json()

    ag_gem = api.post(
        "/api/agents",
        json={
            "name": "GemBilling",
            "instructions": "Bill Gemini.",
            "capability_groups": ["conversation"],
            "tools": [],
            "model_connection": c_gem["id"],
        },
    ).raise_for_status().json()
    # Turn A: two cumulative usageMetadata chunks -> must NOT sum them; must bill latest snapshot!
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "text": "Gemini Turn A",
            "usage_chunks": [
                {"promptTokenCount": 1200, "cachedContentTokenCount": 800, "candidatesTokenCount": 50},
                {
                    "promptTokenCount": 1200,
                    "cachedContentTokenCount": 800,
                    "candidatesTokenCount": 150,
                    "thoughtsTokenCount": 250,
                },
            ],
        }
    )
    t_gem_a = api.post(
        "/api/tasks",
        json={"text": "Gemini A", "request_id": "bill-gem-a", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()

    # Turn D (tool-only turn omitting candidatesTokenCount & thoughtsTokenCount -> partial=True, priced_calls=1 from Turn 2)
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "tool_calls": [{"id": "gc_1", "name": "current_time", "args": {"zone": "UTC"}}],
            "usage": {"promptTokenCount": 500},
        }
    )
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "mode": "json",  # Buffering gateway returning application/json on stream=True!
            "text": "Gemini Turn D done",
            "usage": {
                "promptTokenCount": 600,
                "cachedContentTokenCount": 0,
                "candidatesTokenCount": 100,
            },
        }
    )
    t_gem_d = api.post(
        "/api/tasks",
        json={"text": "Gemini D", "request_id": "bill-gem-d", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        worker = Worker(store, ChatModel(http), _noop_tool)
        for _ in range(3):
            assert await worker.once()

    u_ant = api.get(f"/api/threads/{t_ant['thread_id']}").raise_for_status().json()["usage"]
    assert u_ant["models"][0]["input"] == 1600
    assert u_ant["models"][0]["cached_input"] == 1000
    assert u_ant["models"][0]["uncached_input"] == 600
    assert u_ant["models"][0]["output"] == 300
    # 600 * $3/M + 1000 * $0.3/M + 300 * $15/M = 0.0018 + 0.0003 + 0.0045 = $0.0066
    assert u_ant["estimated_usd"] == pytest.approx(0.0066)
    assert u_ant["partial"] is False and u_ant["cache_partial"] is False

    u_gem_a = api.get(f"/api/threads/{t_gem_a['thread_id']}").raise_for_status().json()["usage"]
    assert u_gem_a["models"][0]["input"] == 1200
    assert u_gem_a["models"][0]["cached_input"] == 800
    assert u_gem_a["models"][0]["output"] == 400
    # 400 * $1.25/M + 800 * $0.3125/M + 400 * $10/M = 0.0005 + 0.00025 + 0.004 = $0.00475
    assert u_gem_a["estimated_usd"] == pytest.approx(0.00475)
    assert u_gem_a["partial"] is False and u_gem_a["cache_partial"] is False

    u_gem_d = api.get(f"/api/threads/{t_gem_d['thread_id']}").raise_for_status().json()["usage"]
    assert u_gem_d["model_calls"] == 2
    assert u_gem_d["priced_calls"] == 1
    assert u_gem_d["partial"] is True
    assert u_gem_d["cache_partial"] is True


async def test_router_stage_plan_subagent_compaction_and_verify_across_protocols(
    mp_env: Any,
) -> None:
    store, api, stub, stub_app = mp_env

    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Default",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "default": True,
        },
    ).raise_for_status().json()
    ag_a = api.post(
        "/api/agents",
        json={
            "name": "AlphaPeer",
            "instructions": "Peer A.",
            "capability_groups": ["collaboration", "conversation"],
            "tools": [],
            "model_connection": c_ant["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "medium",
        },
    ).raise_for_status().json()
    ag_b = api.post(
        "/api/agents",
        json={
            "name": "BetaPeer",
            "instructions": "Peer B.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_ant["id"],
        },
    ).raise_for_status().json()

    # 1. Invalid Router choice -> `invalid_router_choice` span error + `model_failed` Run + unbound `pending_routes`
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "tool_calls": [
                {"id": "toolu_r_bad", "name": "RouteSelectionOutput", "args": {"agent_id": "nonexistent-agent"}}
            ],
        }
    )
    t_unassigned = api.post(
        "/api/tasks",
        json={"text": "Route me please", "request_id": "route-bad-1"},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    # Router call MUST omit `thinking`
    assert "thinking" not in stub.by_prefix["/anthropic"][0]["json"]
    d_bad_route = api.get(f"/api/threads/{t_unassigned['thread_id']}").raise_for_status().json()
    assert d_bad_route["status"] == "failed"
    assert d_bad_route["routing_failed"] is True
    assert d_bad_route["messages"][-1]["text"] == "model_failed"
    with store.connection() as db:
        pr_row = db.execute(
            "SELECT 1 FROM pending_routes WHERE task = %s", (t_unassigned["id"],)
        ).fetchone()
        assert pr_row is not None
    route_traces = api.get(f"/api/threads/{t_unassigned['thread_id']}/traces").json()
    r_chat = next(
        s
        for r in route_traces["runs"]
        for s in r["current_attempt"]["spans"]
        if s["operation"] == "chat"
    )
    assert r_chat["error_code"] == "invalid_router_choice"

    # 2. Multi-Agent malformed `stage_plan` -> falls back to single parallel Stage 0!
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "tool_calls": [
                {"id": "toolu_sp_bad", "name": "StagePlanOutput", "args": {"stages": [["bogus-id"]]}}
            ],
        }
    )
    t_multi = api.post(
        "/api/tasks",
        json={
            "text": "Both peers please",
            "request_id": "sp-fallback-1",
            "agent_ids": [ag_a["id"], ag_b["id"]],
        },
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        worker = Worker(store, ChatModel(http), _noop_tool)
        while await worker.once():
            pass
    d_multi = api.get(f"/api/threads/{t_multi['thread_id']}").raise_for_status().json()
    assert d_multi["status"] == "completed"
    with store.connection() as db:
        wi_rows = db.execute(
            "SELECT assignee_agent, stage_index, status FROM task_work_items WHERE task = %s ORDER BY ordinal",
            (t_multi["id"],),
        ).fetchall()
    assert len(wi_rows) == 2
    assert all(int(r["stage_index"]) == 0 and r["status"] == "completed" for r in wi_rows)

    # 3. Anthropic `/verify` rubric grading with `reasoning_enabled=True`:
    # Main agent uses `thinking`, while grader forced `ToolStrategy` call automatically omits `thinking`!
    stub.reset()
    t_ver = api.post(
        "/api/tasks",
        json={
            "text": "Answer clearly.\n/verify Must answer clearly.",
            "request_id": "verify-ant-1",
            "agent_id": ag_a["id"],
        },
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    d_ver = api.get(f"/api/threads/{t_ver['thread_id']}").raise_for_status().json()
    assert d_ver["status"] == "completed"
    assert len(stub.by_prefix["/anthropic"]) == 2
    assert "thinking" in stub.by_prefix["/anthropic"][0]["json"]
    assert "thinking" not in stub.by_prefix["/anthropic"][1]["json"]


async def test_multimodal_native_blocks_scans_cross_protocol_fallback_and_recovery(
    mp_env: Any,
) -> None:
    store, api, stub, stub_app = mp_env

    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Media",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-key",
            "input_media": ["image", "pdf"],
            "default": True,
        },
    ).raise_for_status().json()
    c_gem_txt = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini ExtractOnly",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini-txt",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyGemTxtKey012345678901234",
            "input_media": ["image", "pdf_text"],
        },
    ).raise_for_status().json()

    ag = api.post(
        "/api/agents",
        json={
            "name": "MediaReader",
            "instructions": "Inspect attachments.",
            "capability_groups": ["files_read"],
            "tools": [],
            "model_connection": c_ant["id"],
            "fallback_model_connection": c_gem_txt["id"],
        },
    ).raise_for_status().json()

    up_img = api.post(
        "/api/uploads",
        params={"name": "GREEN-17.png", "agent_id": ag["id"]},
        content=_make_png_bytes(),
        headers={"Content-Type": "image/png"},
    ).raise_for_status().json()
    api.post(
        "/api/uploads",
        params={"name": "BLUE-29.pdf", "agent_id": ag["id"]},
        content=_make_searchable_pdf_bytes("BLUE-29"),
        headers={"Content-Type": "application/pdf"},
    ).raise_for_status().json()
    up_scan = api.post(
        "/api/uploads",
        params={"name": "scan.pdf", "agent_id": ag["id"]},
        content=_make_blank_pdf_bytes(),
        headers={"Content-Type": "application/pdf"},
    ).raise_for_status().json()

    img_path = f"/attachments/{up_img['id']}/source.png"
    scan_path = f"/attachments/{up_scan['id']}/source.pdf"

    # 1. Native Anthropic image + zero-text scanned PDF delivery on Turn 2, plus 415 one-shot text recovery!
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "tool_calls": [
                {"id": "toolu_m1", "name": "read_file", "args": {"file_path": img_path}},
                {"id": "toolu_m2", "name": "read_file", "args": {"file_path": scan_path}},
            ],
        }
    )
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "http_error",
            "status": 415,
            "body": {"type": "error", "error": {"type": "invalid_request_error", "message": "PDF document content block not supported"}},
        }
    )
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "text": "Reported scan no-text limitation.",
        }
    )
    t_scan = api.post(
        "/api/tasks",
        json={
            "text": "Read image and scan",
            "request_id": "media-scan-1",
            "agent_id": ag["id"],
            "attachment_ids": [up_img["id"], up_scan["id"]],
        },
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    assert api.get(f"/api/threads/{t_scan['thread_id']}").json()["status"] == "completed"
    # Call #2 sent native Anthropic `image` + `document` base64 blocks (even for zero-text scan.pdf!)
    call2_str = json.dumps(stub.by_prefix["/anthropic"][1]["json"])
    assert '"type": "image"' in call2_str and '"type": "document"' in call2_str
    # Call #3 (one-shot disclosed text-only recovery) omitted binary base64 blocks and included unavailable notice
    call3_str = json.dumps(stub.by_prefix["/anthropic"][2]["json"])
    assert '"type": "document"' not in call3_str
    assert "Media input unavailable" in call3_str

    # 2. Cross-protocol fallback: Claude Primary fails 3x with 503 after reading PNG + searchable PDF ->
    # Gemini ExtractOnly receives Gemini inlineData for PNG and local extracted text ("BLUE-29") for PDF!
    stub.reset()
    up_img2 = api.post(
        "/api/uploads",
        params={"name": "GREEN-17.png", "agent_id": ag["id"]},
        content=_make_png_bytes(),
        headers={"Content-Type": "image/png"},
    ).raise_for_status().json()
    up_pdf2 = api.post(
        "/api/uploads",
        params={"name": "BLUE-29.pdf", "agent_id": ag["id"]},
        content=_make_searchable_pdf_bytes("BLUE-29"),
        headers={"Content-Type": "application/pdf"},
    ).raise_for_status().json()
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "tool_calls": [
                {"id": "toolu_f1", "name": "read_file", "args": {"file_path": f"/attachments/{up_img2['id']}/source.png"}},
                {"id": "toolu_f2", "name": "read_file", "args": {"file_path": f"/attachments/{up_pdf2['id']}/source.pdf"}},
            ],
        }
    )
    stub.add_fault({"prefix": "/anthropic", "count": 3, "kind": "http_error", "status": 503})
    stub.add_fault({"prefix": "/gemini-txt", "count": 1, "kind": "response", "text": "Read GREEN-17 and BLUE-29 on Gemini."})
    t_fb = api.post(
        "/api/tasks",
        json={
            "text": "Read both with cross-protocol fallback",
            "request_id": "media-fb-1",
            "agent_id": ag["id"],
            "attachment_ids": [up_img2["id"], up_pdf2["id"]],
        },
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    assert api.get(f"/api/threads/{t_fb['thread_id']}").json()["status"] == "completed"
    assert len(stub.by_prefix["/gemini-txt"]) == 1
    gem_fb_str = json.dumps(stub.by_prefix["/gemini-txt"][0]["json"])
    assert "inlineData" in gem_fb_str or "inline_data" in gem_fb_str
    assert "BLUE-29 searchable document" in gem_fb_str


async def test_single_request_retries_quota_cooldown_retry_after_and_post_output_stops(
    mp_env: Any,
) -> None:
    store, api, stub, stub_app = mp_env

    c_backup = api.post(
        "/api/model-connections",
        json={
            "name": "OpenAI Backup",
            "protocol": "openai",
            "base_url": "http://127.0.0.1:18980/openai/v1",
            "model": "gpt-5.4",
            "api_key": "sk-backup",
            "input_rate": 1.0,
            "output_rate": 2.0,
            "default": True,
        },
    ).raise_for_status().json()
    c_gem_quota = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini QuotaB",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gem-quota",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyQuotaKey0123456789012345",
        },
    ).raise_for_status().json()
    c_gem_ra = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini RetryAfterE",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gem-ra45",
            "model": "gemini-2.5-pro",
            "api_key": "AIzaSyRetryKey0123456789012345",
        },
    ).raise_for_status().json()
    c_ant_post = api.post(
        "/api/model-connections",
        json={
            "name": "Claude PostStop",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/ant-post",
            "model": "claude-sonnet-4-6",
            "api_key": "sk-ant-post",
        },
    ).raise_for_status().json()

    ag_quota = api.post(
        "/api/agents",
        json={
            "name": "QuotaAgent",
            "instructions": "Work.",
            "tools": [],
            "model_connection": c_gem_quota["id"],
            "fallback_model_connection": c_backup["id"],
        },
    ).raise_for_status().json()
    ag_ra = api.post(
        "/api/agents",
        json={
            "name": "RaAgent",
            "instructions": "Work.",
            "tools": [],
            "model_connection": c_gem_ra["id"],
            "fallback_model_connection": c_backup["id"],
        },
    ).raise_for_status().json()
    ag_post = api.post(
        "/api/agents",
        json={
            "name": "PostStopAgent",
            "instructions": "Work.",
            "tools": [],
            "model_connection": c_ant_post["id"],
            "fallback_model_connection": c_backup["id"],
        },
    ).raise_for_status().json()

    # 1. Gemini billing quota 429: Worker 1 makes 1 primary request + opens cooldown; Worker 2 makes 0 primary requests!
    stub.add_fault(
        {
            "prefix": "/gem-quota",
            "count": 1,
            "kind": "http_error",
            "status": 429,
            "body": {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded for billing plan"}},
        }
    )
    tq1 = api.post("/api/tasks", json={"text": "Q1", "request_id": "gq-1", "agent_id": ag_quota["id"]}).json()
    tq2 = api.post("/api/tasks", json={"text": "Q2", "request_id": "gq-2", "agent_id": ag_quota["id"]}).json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
        assert len(stub.by_prefix["/gem-quota"]) == 1
        assert await Worker(store, ChatModel(http), _noop_tool).once()
        assert len(stub.by_prefix["/gem-quota"]) == 1
    assert api.get(f"/api/threads/{tq1['thread_id']}").json()["status"] == "completed"
    assert api.get(f"/api/threads/{tq2['thread_id']}").json()["status"] == "completed"

    # 2. Gemini Retry-After: 45 (>= 30s RETRY_SECONDS): 1 primary request, 0 cooldown rows, immediate fallback!
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-ra45",
            "count": 1,
            "kind": "http_error",
            "status": 429,
            "headers": {"Retry-After": "45"},
            "body": {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Requests per minute rate limit"}},
        }
    )
    tra = api.post("/api/tasks", json={"text": "RA45", "request_id": "gra-1", "agent_id": ag_ra["id"]}).json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    assert len(stub.by_prefix["/gem-ra45"]) == 1
    assert len(stub.by_prefix["/openai/v1"]) == 1
    assert api.get(f"/api/threads/{tra['thread_id']}").json()["status"] == "completed"
    with store.connection() as db:
        ra_cools = db.execute(
            "SELECT COUNT(*) AS cnt FROM model_cooldowns WHERE connection_id = %s",
            (c_gem_ra["id"],),
        ).fetchone()["cnt"]
    assert ra_cools == 0

    # 3. Post-output truncation (`max_tokens`), refusal (`refusal`), and mid-stream SSE error: 1 primary request and 0 fallback requests!
    for idx, (fault_spec, expected_err) in enumerate(
        [
            ({"kind": "response", "text": "Partial cut", "stop_reason": "max_tokens"}, "model_output_truncated"),
            ({"kind": "response", "text": "", "stop_reason": "refusal"}, "model_content_rejected"),
            ({"kind": "response", "text": "Hello partial", "mid_stream_error": "upstream reset"}, "model_stream_interrupted"),
        ],
        start=1,
    ):
        stub.reset()
        stub.add_fault({"prefix": "/ant-post", "count": 1, **fault_spec})
        tp = api.post(
            "/api/tasks",
            json={"text": f"Post {idx}", "request_id": f"post-stop-{idx}", "agent_id": ag_post["id"]},
        ).json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        assert len(stub.by_prefix["/ant-post"]) == 1
        assert "/openai/v1" not in stub.by_prefix
        dp = api.get(f"/api/threads/{tp['thread_id']}").json()
        assert dp["status"] == "failed"
        assert expected_err in dp["messages"][-1]["text"]


async def test_gemini_thought_signature_subagents_compaction_mcp_stalls_and_otel_redaction(
    mp_env: Any,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from pathlib import Path

    from langchain_core.messages import HumanMessage
    from langchain_core.tools import StructuredTool

    from agentos.deep_model import (
        AgentOSChatAnthropic,
        AgentOSChatGemini,
        StreamFailure,
    )

    otel_dir = Path(tmp_path) / "otel"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(otel_dir))

    store, api, stub, stub_app = mp_env

    c_gem31 = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini 3.1 Replay",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gemini",
            "api_key": "AIzaSyConnGeminiKey0123456789",
            "model": "gemini-3.1-pro-preview",
            "context_window": 8000,
        },
    ).raise_for_status().json()
    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude Subagent",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/anthropic",
            "api_key": "sk-ant-conn-claude",
            "model": "claude-sonnet-4-6",
            "context_window": 128000,
        },
    ).raise_for_status().json()

    ag_gem = api.post(
        "/api/agents",
        json={
            "name": "GeminiOrchestrator",
            "instructions": "Use tools, subagents, and summarize.",
            "tools": [],
            "model_connection": c_gem31["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "high",
        },
    ).raise_for_status().json()

    # 1. Gemini Turn 1 -> Turn 2 same-protocol thoughtSignature replay + parallel current_time + subagent + grep + compact_conversation
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "thinking": "Planning parallel clock checks and grep.",
            "text": "Checking clocks and workspace.",
            "thought_signature": "gem-sig-turn1",
            "tool_calls": [
                {"id": "gc1", "name": "current_time", "args": {"zone": "UTC"}, "thought_signature": "gem-sig-fc1"},
                {"id": "gc2", "name": "grep", "args": {"pattern": "NONEXISTENT_TOKEN_XYZ"}, "thought_signature": "gem-sig-fc2"},
            ],
        }
    )
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "thinking": "Delegating to subagent.",
            "text": "",
            "thought_signature": "gem-sig-turn2",
            "tool_calls": [
                {
                    "id": "gc_sub",
                    "name": "task",
                    "args": {
                        "description": "Summarize the UTC timestamp concisely",
                        "subagent_type": "general-purpose",
                    },
                }
            ],
        }
    )
    # Subagent reply (Turn 1 inside subagent, >800 tokens so manual compact_conversation has cutoff > 0)
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "thinking": "Subagent analyzing.",
            "text": "Subagent confirmed UTC clock and empty grep. " + ("context_detail " * 260),
        }
    )
    # Main agent triggers manual compact_conversation (usage >= 50% of 0.85 * 8000 triggers summary LLM call)
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "thinking": "Compacting history.",
            "text": "",
            "usage": {
                "promptTokenCount": 4200,
                "candidatesTokenCount": 200,
                "totalTokenCount": 4400,
            },
            "tool_calls": [
                {"id": "gc_cmp", "name": "compact_conversation", "args": {}},
            ],
        }
    )
    # Compaction summary generation call (reasoning must be omitted!)
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "text": "Summary: Checked UTC clock, ran grep with no matches, and received subagent report.",
        }
    )
    # Final answer embedding CJK-adjacent synthetic credentials across chunk splits to verify streaming redaction + OTLP JSONL
    stub.add_fault(
        {
            "prefix": "/gemini",
            "count": 1,
            "kind": "response",
            "thinking": "前x-goog-api-key: secret_goog_val后",
            "text_chunks": [
                "Report: 前Authorization: Bearer ",
                "SAMPLEONLY123后 | 前Cookie: a=EXAMPLEA;",
                " b=EXAMPLEB后 | 前sk-ant-api03-TESTSECRET1234567890后 | 前AIzaSyTESTGOOGLEKEY123456789012345后",
            ],
        }
    )

    t1 = api.post(
        "/api/tasks",
        json={"text": "Run clocks, grep, subagent, and compact", "request_id": "gem-full-1", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    detail = api.get(f"/api/threads/{t1['thread_id']}").raise_for_status().json()
    assert detail["status"] == "completed", detail.get("messages")
    final_reply = detail["messages"][-1]["text"]

    # Verify Turn 2 replayed Gemini thoughtSignature on model contents
    turn2_req_raw = json.dumps(stub.by_prefix["/gemini"][1]["json"])
    assert "thoughtSignature" in turn2_req_raw or "thought_signature" in turn2_req_raw

    # Verify compaction summary call omitted thinkingConfig completely
    compact_req = stub.by_prefix["/gemini"][4]["json"]
    assert "thinkingConfig" not in compact_req.get("generationConfig", {})
    assert final_reply.startswith("Report: ")

    # Verify CJK preservation and zero secret leaks across DB trace payloads and OTLP JSONL
    traces = api.get(f"/api/threads/{t1['thread_id']}/traces").raise_for_status().json()
    traces_dump = json.dumps(traces, ensure_ascii=False)
    for leaked in (
        "SAMPLEONLY123",
        "EXAMPLEA",
        "EXAMPLEB",
        "secret_goog_val",
        "TESTSECRET1234567890",
        "TESTGOOGLEKEY123456789012345",
        "gem-sig-turn1",
    ):
        assert leaked not in traces_dump
    assert "前[REDACTED]后" in traces_dump
    assert '"gen_ai.system": "gemini"' in traces_dump
    assert '"agentos.vfs.empty_result": true' in traces_dump

    otel_traces_file = otel_dir / "traces.jsonl"
    assert otel_traces_file.is_file()
    otel_raw = otel_traces_file.read_text(encoding="utf-8")
    for leaked in (
        "SAMPLEONLY123",
        "EXAMPLEA",
        "EXAMPLEB",
        "secret_goog_val",
        "TESTSECRET1234567890",
        "TESTGOOGLEKEY123456789012345",
    ):
        assert leaked not in otel_raw

    # 2. Unauthorized / unknown tool call rejected cleanly by `parse_calls` -> `invalid_tool`
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/anthropic",
            "count": 1,
            "kind": "response",
            "text": "",
            "tool_calls": [{"id": "bad_1", "name": "undeclared_shell_exec", "args": {"cmd": "id"}}],
        }
    )
    ag_ant_strict = api.post(
        "/api/agents",
        json={
            "name": "StrictClaude",
            "instructions": "Work.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_ant["id"],
        },
    ).raise_for_status().json()
    t_bad_tool = api.post(
        "/api/tasks",
        json={"text": "Try bad tool", "request_id": "ant-bad-tool", "agent_id": ag_ant_strict["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    d_bad = api.get(f"/api/threads/{t_bad_tool['thread_id']}").json()
    assert d_bad["status"] == "failed"
    assert "invalid_tool" in d_bad["messages"][-1]["text"]

    # 3. MCP tool description enrichment (`mcp_usage`) on Anthropic and Gemini
    def _dummy_mcp(q: str) -> str:
        return q

    mcp_t1 = StructuredTool.from_function(
        func=_dummy_mcp,
        name="mcp_docs_search",
        description="Search docs.",
        metadata={"mcp_server": "srv-1", "server_name": "DocsMCP", "mcp_usage": "Always filter by version."},
    )
    mcp_t2 = StructuredTool.from_function(
        func=_dummy_mcp,
        name="mcp_docs_get",
        description="Get doc page.",
        metadata={"mcp_server": "srv-1", "server_name": "DocsMCP", "mcp_usage": "Always filter by version."},
    )
    stub.reset()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        ant_m = AgentOSChatAnthropic.create(
            http=http,
            base_url="http://127.0.0.1:18980/anthropic",
            api_key="sk-ant-conn-claude",
            model_name="claude-sonnet-4-6",
        )
        gem_m = AgentOSChatGemini.create(
            http=http,
            base_url="http://127.0.0.1:18980/gemini",
            api_key="AIzaSyConnGeminiKey0123456789",
            model_name="gemini-2.5-pro",
        )
        await ant_m.bind_tools([mcp_t1, mcp_t2]).ainvoke([HumanMessage(content="hi")])
        await gem_m.bind_tools([mcp_t1, mcp_t2]).ainvoke([HumanMessage(content="hi")])

        ant_tools_sent = stub.by_prefix["/anthropic"][0]["json"]["tools"]
        assert "Usage for all tools on DocsMCP: Always filter by version." in ant_tools_sent[0]["description"]
        assert "Usage for all tools on DocsMCP" not in ant_tools_sent[1]["description"]

        gem_decls = stub.by_prefix["/gemini"][0]["json"]["tools"][0]["functionDeclarations"]
        assert "Usage for all tools on DocsMCP: Always filter by version." in gem_decls[0]["description"]
        assert "Usage for all tools on DocsMCP" not in gem_decls[1]["description"]

        # 4. Stream supervision: fast first-data timeout vs post-output whitespace stall
        stub.reset()
        stub.add_fault({"prefix": "/gemini", "count": 1, "kind": "hang", "delay_seconds": 0.25})
        gem_fast_ttft = AgentOSChatGemini.create(
            http=http,
            base_url="http://127.0.0.1:18980/gemini",
            api_key="AIzaSyConnGeminiKey0123456789",
            model_name="gemini-2.5-pro",
            first_seconds=0.06,
            stall_seconds=0.06,
        )
        with pytest.raises(StreamFailure) as exc_ttft:
            await gem_fast_ttft.ainvoke([HumanMessage(content="ttft")])
        assert str(exc_ttft.value) == "model_first_data_timeout"
        assert exc_ttft.value.retryable is True

        class _LiveAnthropicWhitespaceStallStream(httpx.AsyncByteStream):
            async def __aiter__(self) -> Any:
                yield (
                    b'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_s1","type":"message","role":"assistant","model":"claude-sonnet-4-6","content":[],"stop_reason":null,"usage":{"input_tokens":10,"output_tokens":0}}}\n\n'
                    b'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
                    b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Initial output"}}\n\n'
                )
                for _ in range(6):
                    await asyncio.sleep(0.03)
                    yield b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"   "}}\n\n'

        async def _stall_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                stream=_LiveAnthropicWhitespaceStallStream(),
                request=request,
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_stall_handler)) as stall_http:
            ant_fast_stall = AgentOSChatAnthropic.create(
                http=stall_http,
                base_url="http://127.0.0.1:18980/anthropic",
                api_key="sk-ant-conn-claude",
                model_name="claude-sonnet-4-6",
                first_seconds=0.5,
                stall_seconds=0.06,
            )
            with pytest.raises(StreamFailure) as exc_stall:
                await ant_fast_stall.ainvoke([HumanMessage(content="stall")])
            assert str(exc_stall.value) == "model_stream_stalled"
            assert exc_stall.value.retryable is False


async def test_round1_review_regressions_redaction_tools_gzip_usage_rpm_reasoning_ids_and_redirect(
    mp_env: Any,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path

    otel_dir = Path(tmp_path) / "otel_r1"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(otel_dir))

    store, api, stub, stub_app = mp_env
    live_frames: list[dict[str, Any]] = []
    orig_notify = store.notify_live_trace

    def _capture_live(frame: dict[str, Any]) -> None:
        live_frames.append(frame)
        orig_notify(frame)

    monkeypatch.setattr(store, "notify_live_trace", _capture_live)

    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude R1",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/ant-r1",
            "api_key": "sk-ant-r1-secret-key",
            "model": "claude-sonnet-4-6",
            "input_rate": 3.0,
            "cached_rate": 0.3,
            "output_rate": 15.0,
        },
    ).raise_for_status().json()
    c_gem = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini R1",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gem-r1",
            "api_key": "AIzaSyGemR1SecretKey0123456789",
            "model": "gemini-2.5-pro",
            "input_rate": 1.25,
            "cached_rate": 0.3125,
            "output_rate": 10.0,
        },
    ).raise_for_status().json()
    c_gem_fb = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini 3.1 Backup",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gem-fb",
            "api_key": "AIzaSyGemFbSecretKey0123456789",
            "model": "gemini-3.1-pro-preview",
        },
    ).raise_for_status().json()

    ag_ant = api.post(
        "/api/agents",
        json={
            "name": "AntR1Agent",
            "instructions": "Work.",
            "tools": [],
            "model_connection": c_ant["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "medium",
        },
    ).raise_for_status().json()
    ag_gem = api.post(
        "/api/agents",
        json={
            "name": "GemR1Agent",
            "instructions": "Work.",
            "tools": [],
            "model_connection": c_gem["id"],
            "fallback_model_connection": c_gem_fb["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "high",
        },
    ).raise_for_status().json()

    # --- I-01: Compound quoted Cookie & single-line Authorization + x-goog-api-key across Anthropic & Gemini ---
    compound_thinking = '前Cookie: a="EXAMPLEA"; b=EXAMPLEB后 | 前Authorization: Bearer COMPTOK1 x-goog-api-key: COMPTOK2后'
    compound_chunks = [
        '输出前Cookie: a="EXAMPLEC',
        '"; b=EXAMPLED后 与 前Authorization: Bearer COMPTOK3 ',
        "x-goog-api-key: COMPTOK4后",
    ]
    for prefix, agent_obj, req_slug in (
        ("/ant-r1", ag_ant, "r1-redact-ant"),
        ("/gem-r1", ag_gem, "r1-redact-gem"),
    ):
        stub.reset()
        live_frames.clear()
        stub.add_fault(
            {
                "prefix": prefix,
                "count": 1,
                "kind": "response",
                "thinking": compound_thinking,
                "text_chunks": compound_chunks,
            }
        )
        t_red = api.post(
            "/api/tasks",
            json={"text": "Redact test", "request_id": req_slug, "agent_id": agent_obj["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        tr_dump = json.dumps(
            api.get(f"/api/threads/{t_red['thread_id']}/traces").raise_for_status().json(),
            ensure_ascii=False,
        )
        frames_dump = json.dumps(live_frames, ensure_ascii=False)
        for marker in (
            "EXAMPLEA",
            "EXAMPLEB",
            "EXAMPLEC",
            "EXAMPLED",
            "COMPTOK1",
            "COMPTOK2",
            "COMPTOK3",
            "COMPTOK4",
        ):
            assert marker not in tr_dump, (req_slug, marker)
            assert marker not in frames_dump, (req_slug, marker)
        assert "前[REDACTED]后" in tr_dump
        assert "前[REDACTED] [REDACTED]后" in tr_dump

    otel_text = (otel_dir / "traces.jsonl").read_text(encoding="utf-8")
    for marker in (
        "EXAMPLEA",
        "EXAMPLEB",
        "EXAMPLEC",
        "EXAMPLED",
        "COMPTOK1",
        "COMPTOK2",
        "COMPTOK3",
        "COMPTOK4",
    ):
        assert marker not in otel_text

    # --- I-02: Anthropic JSON-on-stream malformed tool_use blocks must NEVER execute tools ---
    for slug, bad_blocks in (
        ("missing-id", [{"type": "tool_use", "name": "current_time", "input": {}}]),
        (
            "dup-id",
            [
                {"type": "tool_use", "id": "dup_1", "name": "current_time", "input": {}},
                {"type": "tool_use", "id": "dup_1", "name": "current_time", "input": {"zone": "UTC"}},
            ],
        ),
        ("missing-input", [{"type": "tool_use", "id": "toolu_no_in", "name": "current_time"}]),
        ("list-input", [{"type": "tool_use", "id": "toolu_arr", "name": "current_time", "input": []}]),
    ):
        stub.reset()
        stub.add_fault(
            {
                "prefix": "/ant-r1",
                "count": 1,
                "kind": "raw_json",
                "body": {
                    "id": f"msg_{slug}",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6",
                    "content": bad_blocks,
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 100, "output_tokens": 20},
                },
            }
        )
        t_bad = api.post(
            "/api/tasks",
            json={"text": "Check time", "request_id": f"r1-i02-{slug}", "agent_id": ag_ant["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_bad = api.get(f"/api/threads/{t_bad['thread_id']}").raise_for_status().json()
        assert d_bad["status"] == "failed", (slug, d_bad)
        assert "invalid_tool" in d_bad["messages"][-1]["text"], slug
        assert d_bad["usage"]["tool_calls"] == 0, slug
        assert len(stub.by_prefix["/ant-r1"]) == 1, slug

    # Valid empty-object control `{}` executes current_time once and completes
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/ant-r1",
            "count": 1,
            "kind": "raw_json",
            "body": {
                "id": "msg_ok_tool",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": [{"type": "tool_use", "id": "toolu_valid_1", "name": "current_time", "input": {}}],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 100, "output_tokens": 20},
            },
        }
    )
    stub.add_fault({"prefix": "/ant-r1", "count": 1, "kind": "response", "text": "Clock checked."})
    t_ok_tool = api.post(
        "/api/tasks",
        json={"text": "Check time valid", "request_id": "r1-i02-valid", "agent_id": ag_ant["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    d_ok_tool = api.get(f"/api/threads/{t_ok_tool['thread_id']}").raise_for_status().json()
    assert d_ok_tool["status"] == "completed"
    assert d_ok_tool["usage"]["tool_calls"] == 1
    assert len(stub.by_prefix["/ant-r1"]) == 2

    # --- I-03: Gzip SSE, gzip non-stream JSON, and gzip mid-stream error after partial output ---
    for proto_label, prefix, agent_obj in (
        ("ant", "/ant-r1", ag_ant),
        ("gem", "/gem-r1", ag_gem),
    ):
        # (a) Gzip SSE success -> 1 HTTP request, 1 model_calls receipt
        stub.reset()
        stub.add_fault(
            {
                "prefix": prefix,
                "count": 1,
                "kind": "response",
                "gzip": True,
                "text": f"Gzip SSE ok {proto_label}",
            }
        )
        t_gz_sse = api.post(
            "/api/tasks",
            json={"text": "Gzip SSE", "request_id": f"r1-gz-sse-{proto_label}", "agent_id": agent_obj["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_gz_sse = api.get(f"/api/threads/{t_gz_sse['thread_id']}").raise_for_status().json()
        assert d_gz_sse["status"] == "completed", (proto_label, d_gz_sse)
        assert d_gz_sse["messages"][-1]["text"] == f"Gzip SSE ok {proto_label}"
        assert len(stub.by_prefix[prefix]) == 1
        assert d_gz_sse["usage"]["model_calls"] == 1

        # (b) Gzip non-streaming JSON (after 400 stream downgrade) -> decodes once without double-gunzip error
        stub.reset()
        stub.add_fault(
            {
                "prefix": prefix,
                "count": 1,
                "kind": "http_error",
                "status": 400,
                "body": {"error": {"message": "stream is not supported on this endpoint"}},
            }
        )
        stub.add_fault(
            {
                "prefix": prefix,
                "count": 1,
                "kind": "response",
                "mode": "json",
                "gzip": True,
                "text": f"Gzip non-stream JSON ok {proto_label}",
            }
        )
        t_gz_json = api.post(
            "/api/tasks",
            json={"text": "Gzip JSON", "request_id": f"r1-gz-json-{proto_label}", "agent_id": agent_obj["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_gz_json = api.get(f"/api/threads/{t_gz_json['thread_id']}").raise_for_status().json()
        assert d_gz_json["status"] == "completed", (proto_label, d_gz_json)
        assert d_gz_json["messages"][-1]["text"] == f"Gzip non-stream JSON ok {proto_label}"
        assert len(stub.by_prefix[prefix]) == 2
        assert d_gz_json["usage"]["model_calls"] == 1

        # (c) Gzip SSE mid-stream error after partial output -> 0 retries (1 request on primary, no fallback)
        stub.reset()
        stub.add_fault(
            {
                "prefix": prefix,
                "count": 1,
                "kind": "response",
                "gzip": True,
                "text_chunks": ["Partial gzip chunk "],
                "mid_stream_error": "upstream broke mid-gzip",
            }
        )
        t_gz_err = api.post(
            "/api/tasks",
            json={"text": "Gzip mid err", "request_id": f"r1-gz-err-{proto_label}", "agent_id": agent_obj["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_gz_err = api.get(f"/api/threads/{t_gz_err['thread_id']}").raise_for_status().json()
        assert d_gz_err["status"] == "failed"
        assert len(stub.by_prefix[prefix]) == 1
        assert "/gem-fb" not in stub.by_prefix

    # --- I-04: Anthropic JSON-on-stream missing, null, 0, and positive output_tokens ---
    for slug, raw_usage, exp_out, exp_partial, exp_priced in (
        ("omitted", {"input_tokens": 400}, None, True, 0),
        ("null", {"input_tokens": 400, "output_tokens": None}, None, True, 0),
        ("zero", {"input_tokens": 400, "output_tokens": 0}, 0, False, 1),
        ("pos", {"input_tokens": 400, "output_tokens": 60}, 60, False, 1),
    ):
        stub.reset()
        stub.add_fault(
            {
                "prefix": "/ant-r1",
                "count": 1,
                "kind": "raw_json",
                "body": {
                    "id": f"msg_u_{slug}",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6",
                    "content": [{"type": "text", "text": f"Usage {slug}"}],
                    "stop_reason": "end_turn",
                    "usage": raw_usage,
                },
            }
        )
        t_u = api.post(
            "/api/tasks",
            json={"text": f"Usage {slug}", "request_id": f"r1-i04-{slug}", "agent_id": ag_ant["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_u = api.get(f"/api/threads/{t_u['thread_id']}").raise_for_status().json()
        assert d_u["status"] == "completed"
        assert d_u["usage"]["models"][0]["input"] == 400
        assert d_u["usage"]["models"][0]["output"] == exp_out, (slug, d_u["usage"])
        assert d_u["usage"]["partial"] is exp_partial, (slug, d_u["usage"])
        assert d_u["usage"]["priced_calls"] == exp_priced, (slug, d_u["usage"])
        with store.connection() as db:
            mc_row = db.execute(
                """SELECT m.input, m.output
                   FROM model_calls m
                   JOIN runs r ON r.id = m.run
                   JOIN tasks t ON t.id = r.task
                   WHERE t.thread_id = %s""",
                (t_u["thread_id"],),
            ).fetchone()
        assert mc_row is not None
        assert mc_row["input"] == 400 and mc_row["output"] == exp_out

    # --- I-05: Gemini free-tier per-minute 429 retries without cooldown vs daily 429 with "rate limits" prose opens cooldown ---
    ag_gem_nofb = api.post(
        "/api/agents",
        json={
            "name": "GemNoFallback",
            "instructions": "Work.",
            "capability_groups": [],
            "tools": [],
            "model_connection": c_gem["id"],
            "reasoning_enabled": False,
        },
    ).raise_for_status().json()
    with store.connection(True) as db:
        db.execute("DELETE FROM model_cooldowns")
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-r1",
            "count": 1,
            "kind": "http_error",
            "status": 429,
            "headers": {"Retry-After": "0.05"},
            "body": {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "You exceeded your current quota. Head to https://ai.google.dev/gemini-api/docs/rate-limits.",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {
                                    "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                                    "quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
                                }
                            ],
                        }
                    ],
                }
            },
        }
    )
    t_rpm1 = api.post(
        "/api/tasks",
        json={"text": "RPM 1", "request_id": "r1-i05-rpm1", "agent_id": ag_gem_nofb["id"]},
    ).raise_for_status().json()
    t_rpm2 = api.post(
        "/api/tasks",
        json={"text": "RPM 2", "request_id": "r1-i05-rpm2", "agent_id": ag_gem_nofb["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        w1 = Worker(store, ChatModel(http), _noop_tool)
        assert await w1.once()
        assert await w1.once()
    assert api.get(f"/api/threads/{t_rpm1['thread_id']}").json()["status"] == "completed"
    assert api.get(f"/api/threads/{t_rpm2['thread_id']}").json()["status"] == "completed"
    assert len(stub.by_prefix["/gem-r1"]) == 3  # 2 attempts on run 1 + 1 normal attempt on run 2
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS cnt FROM model_cooldowns").fetchone()["cnt"] == 0  # type: ignore[index]

    # Daily limit mentioning generic "rate limits" -> opens cooldown, sibling Worker makes 0 primary requests
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-r1",
            "count": 1,
            "kind": "http_error",
            "status": 429,
            "headers": {"Retry-After": "600"},
            "body": {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "Quota exceeded for free tier daily limit. Learn more about Gemini API rate limits.",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {
                                    "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                                    "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                }
                            ],
                        }
                    ],
                }
            },
        }
    )
    t_day1 = api.post(
        "/api/tasks",
        json={"text": "Day 1", "request_id": "r1-i05-day1", "agent_id": ag_gem_nofb["id"]},
    ).raise_for_status().json()
    t_day2 = api.post(
        "/api/tasks",
        json={"text": "Day 2", "request_id": "r1-i05-day2", "agent_id": ag_gem_nofb["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
        assert len(stub.by_prefix["/gem-r1"]) == 1
        assert await Worker(store, ChatModel(http), _noop_tool).once()
        assert len(stub.by_prefix["/gem-r1"]) == 1  # 0 additional requests from second Worker!
    d_day1 = api.get(f"/api/threads/{t_day1['thread_id']}").json()
    d_day2 = api.get(f"/api/threads/{t_day2['thread_id']}").json()
    assert d_day1["status"] == "failed" and d_day1["messages"][-1]["text"] == "model_quota_usage"
    assert d_day2["status"] == "failed" and d_day2["messages"][-1]["text"] == "model_quota_usage"
    with store.connection(True) as db:
        db.execute("DELETE FROM model_cooldowns")

    # --- I-06: Single Gemini receipt omitting cachedContentTokenCount stores NULL in model_calls (never falsified 0) ---
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-r1",
            "count": 1,
            "kind": "response",
            "usage": {"promptTokenCount": 110, "candidatesTokenCount": 25, "totalTokenCount": 135},
            "text": "Uncached omitted",
        }
    )
    t_i06_null = api.post(
        "/api/tasks",
        json={"text": "Cache omitted", "request_id": "r1-i06-omitted", "agent_id": ag_gem_nofb["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    d_i06_null = api.get(f"/api/threads/{t_i06_null['thread_id']}").raise_for_status().json()
    assert d_i06_null["usage"]["cached_input"] is None
    assert d_i06_null["usage"]["cache_partial"] is True
    assert d_i06_null["usage"]["models"][0]["cache_partial"] is True
    with store.connection() as db:
        mc_i06 = db.execute(
            """SELECT m.input, m.output, m.cached_input
               FROM model_calls m
               JOIN runs r ON r.id = m.run
               JOIN tasks t ON t.id = r.task
               WHERE t.thread_id = %s""",
            (t_i06_null["thread_id"],),
        ).fetchone()
    assert mc_i06 is not None and mc_i06["input"] == 110 and mc_i06["output"] == 25 and mc_i06["cached_input"] is None

    # --- I-08: Unrelated 400 with tool name `thinking_assistant` or body prose must NOT strip thinkingConfig or retry ---
    for slug, msg_400 in (
        ("tool-name", "Invalid tool schema for thinking_assistant: expected object"),
        ("body-prose", "Invalid request message content: reasoning paragraph cannot be blank"),
    ):
        stub.reset()
        stub.add_fault(
            {
                "prefix": "/gem-r1",
                "count": 1,
                "kind": "http_error",
                "status": 400,
                "body": {"error": {"code": 400, "message": msg_400}},
            }
        )
        t_i08_no = api.post(
            "/api/tasks",
            json={"text": "Solve", "request_id": f"r1-i08-{slug}", "agent_id": ag_gem["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_i08_no = api.get(f"/api/threads/{t_i08_no['thread_id']}").json()
        assert d_i08_no["status"] == "failed"
        assert d_i08_no["messages"][-1]["text"] == "model_http_400"
        assert len(stub.by_prefix["/gem-r1"]) == 1, slug
        assert "/gem-fb" not in stub.by_prefix

    # Explicit parameter rejection strips thinkingConfig once on primary while fallback retains thinkingConfig
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-r1",
            "count": 1,
            "kind": "http_error",
            "status": 400,
            "body": {"error": {"code": 400, "message": "Unknown name \"thinkingConfig\" at 'generation_config'"}},
        }
    )
    stub.add_fault({"prefix": "/gem-r1", "count": 1, "kind": "http_error", "status": 503})
    stub.add_fault({"prefix": "/gem-r1", "count": 1, "kind": "http_error", "status": 503})
    stub.add_fault({"prefix": "/gem-r1", "count": 1, "kind": "http_error", "status": 503})
    t_i08_yes = api.post(
        "/api/tasks",
        json={"text": "Solve fallback", "request_id": "r1-i08-param", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    assert api.get(f"/api/threads/{t_i08_yes['thread_id']}").json()["status"] == "completed"
    assert "thinkingConfig" in stub.by_prefix["/gem-r1"][0]["json"]["generationConfig"]
    assert "thinkingConfig" not in stub.by_prefix["/gem-r1"][1]["json"].get("generationConfig", {})
    assert "thinkingConfig" in stub.by_prefix["/gem-fb"][0]["json"]["generationConfig"]

    # --- I-09: Gemini SSE and JSON parallel current_time calls preserve tc1 & tc2 IDs on functionCall and functionResponse ---
    for mode in ("sse", "json"):
        stub.reset()
        stub.add_fault(
            {
                "prefix": "/gem-fb",
                "count": 1,
                "kind": "response",
                "mode": mode,
                "thinking": f"Parallel clock check ({mode})",
                "thought_signature": f"sig-turn-{mode}",
                "tool_calls": [
                    {"id": "tc1", "name": "current_time", "args": {"zone": "UTC"}, "thought_signature": f"sig-tc1-{mode}"},
                    {"id": "tc2", "name": "current_time", "args": {"zone": "Asia/Shanghai"}, "thought_signature": f"sig-tc2-{mode}"},
                ],
            }
        )
        stub.add_fault({"prefix": "/gem-fb", "count": 1, "kind": "response", "mode": mode, "text": f"Done {mode}"})
        ag_g31_ids = api.post(
            "/api/agents",
            json={
                "name": f"Gem31Ids-{mode}",
                "instructions": "Check two zones.",
                "tools": [],
                "model_connection": c_gem_fb["id"],
                "reasoning_enabled": True,
                "reasoning_effort": "high",
            },
        ).raise_for_status().json()
        t_ids = api.post(
            "/api/tasks",
            json={"text": "Compare UTC and Shanghai", "request_id": f"r1-i09-{mode}", "agent_id": ag_g31_ids["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        assert api.get(f"/api/threads/{t_ids['thread_id']}").json()["status"] == "completed"
        turn2_contents = stub.by_prefix["/gem-fb"][1]["json"]["contents"]
        fc_parts = [
            p
            for c in turn2_contents
            if c.get("role") == "model"
            for p in (c.get("parts") or [])
            if "functionCall" in p or "function_call" in p
        ]
        fr_parts = [
            p
            for c in turn2_contents
            if c.get("role") == "user"
            for p in (c.get("parts") or [])
            if "functionResponse" in p or "function_response" in p
        ]
        assert len(fc_parts) == 2 and len(fr_parts) == 2, (mode, turn2_contents)
        fc0 = fc_parts[0].get("functionCall") or fc_parts[0].get("function_call")
        fc1 = fc_parts[1].get("functionCall") or fc_parts[1].get("function_call")
        assert fc0["id"] == "tc1" and fc0["args"] == {"zone": "UTC"}
        assert fc1["id"] == "tc2" and fc1["args"] == {"zone": "Asia/Shanghai"}
        assert (fc_parts[0].get("thoughtSignature") or fc_parts[0].get("thought_signature")) != (
            fc_parts[1].get("thoughtSignature") or fc_parts[1].get("thought_signature")
        )
        fr_by_id = {
            (p.get("functionResponse") or p.get("function_response"))["id"]: (
                p.get("functionResponse") or p.get("function_response")
            )
            for p in fr_parts
        }
        assert list(fr_by_id.keys()) == ["tc1", "tc2"] or set(fr_by_id.keys()) == {"tc1", "tc2"}
        assert "UTC" in json.dumps(fr_by_id["tc1"]["response"])
        assert "Shanghai" in json.dumps(fr_by_id["tc2"]["response"]) or "+08" in json.dumps(fr_by_id["tc2"]["response"])

    # Cross-protocol isolation: Anthropic Turn 1 (`toolu_cross_1`) failing over to Gemini Turn 2 omits foreign ID & signature
    ag_cross = api.post(
        "/api/agents",
        json={
            "name": "AntToGemCross",
            "instructions": "Check time.",
            "tools": [],
            "model_connection": c_ant["id"],
            "fallback_model_connection": c_gem_fb["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "medium",
        },
    ).raise_for_status().json()
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/ant-r1",
            "count": 1,
            "kind": "response",
            "thinking": "Anthropic thought",
            "signature": "ant-foreign-sig-xyz",
            "tool_calls": [{"id": "toolu_cross_1", "name": "current_time", "args": {"zone": "UTC"}}],
        }
    )
    for _ in range(3):
        stub.add_fault({"prefix": "/ant-r1", "count": 1, "kind": "http_error", "status": 503})
    t_cross = api.post(
        "/api/tasks",
        json={"text": "Cross failover", "request_id": "r1-i09-cross", "agent_id": ag_cross["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    assert api.get(f"/api/threads/{t_cross['thread_id']}").json()["status"] == "completed"
    gem_cross_raw = json.dumps(stub.by_prefix["/gem-fb"][0]["json"])
    assert "ant-foreign-sig-xyz" not in gem_cross_raw
    assert "toolu_cross_1" not in gem_cross_raw

    # --- I-10: Empty-body and unread-streaming-body Gemini 302 redirect -> model_http_302, 0 sink hits, 0 retries ---
    for slug, redir_path in (("empty", "/gemini-redirect"), ("with-body", "/gemini-redirect-body")):
        c_redir = api.post(
            "/api/model-connections",
            json={
                "name": f"GemRedir-{slug}",
                "protocol": "gemini",
                "base_url": f"http://127.0.0.1:18980{redir_path}",
                "api_key": "AIzaSyRedirSecretKey0123456789012",
                "model": "gemini-2.5-pro",
            },
        ).raise_for_status().json()
        ag_redir = api.post(
            "/api/agents",
            json={
                "name": f"AgRedir-{slug}",
                "instructions": "Hi.",
                "capability_groups": [],
                "tools": [],
                "model_connection": c_redir["id"],
            },
        ).raise_for_status().json()
        stub.reset()
        t_redir = api.post(
            "/api/tasks",
            json={"text": "Hello redirect", "request_id": f"r1-i10-{slug}", "agent_id": ag_redir["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_redir = api.get(f"/api/threads/{t_redir['thread_id']}").raise_for_status().json()
        assert d_redir["status"] == "failed"
        assert d_redir["messages"][-1]["text"] == "model_http_302", (slug, d_redir["messages"][-1]["text"])
        assert stub.redirect_sink_count == 0
        assert len(stub.by_prefix[redir_path]) == 1
        assert "AIzaSyRedirSecretKey0123456789012" not in json.dumps(d_redir)


async def test_round2_review_regressions_overflow_live_frames_sse_tools_cache_partial_schema_and_cross_turn_ids(
    mp_env: Any,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path

    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from agentos.deep_model import AgentOSChatGemini

    otel_dir = Path(tmp_path) / "otel_r2"
    monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(otel_dir))

    store, api, stub, stub_app = mp_env
    live_frames: list[dict[str, Any]] = []
    orig_notify = store.notify_live_trace

    def _capture_live(frame: dict[str, Any]) -> None:
        live_frames.append(frame)
        orig_notify(frame)

    monkeypatch.setattr(store, "notify_live_trace", _capture_live)

    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude R2",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/ant-r2",
            "api_key": "sk-ant-r2-secret",
            "model": "claude-sonnet-4-6",
            "input_rate": 3.0,
            "cached_rate": 0.3,
            "output_rate": 15.0,
        },
    ).raise_for_status().json()
    c_gem = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini R2",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gem-r2",
            "api_key": "AIzaSyGemR2SecretKey0123456789",
            "model": "gemini-3.1-pro-preview",
            "input_rate": 1.25,
            "cached_rate": 0.3125,
            "output_rate": 10.0,
        },
    ).raise_for_status().json()

    ag_ant = api.post(
        "/api/agents",
        json={
            "name": "AntR2Agent",
            "instructions": "Work.",
            "tools": [],
            "model_connection": c_ant["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "medium",
        },
    ).raise_for_status().json()
    ag_gem = api.post(
        "/api/agents",
        json={
            "name": "GemR2Agent",
            "instructions": "Work.",
            "tools": [],
            "model_connection": c_gem["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "high",
        },
    ).raise_for_status().json()

    # --- I-06: Verify 4 cache_partial states on fresh workspace BEFORE running other calls ---
    # State 0: zero model_calls in workspace -> cache_partial is False
    u_ws_empty = api.get("/api/usage").raise_for_status().json()
    assert u_ws_empty["model_calls"] == 0
    assert u_ws_empty["cached_input"] is None and u_ws_empty["cache_partial"] is False

    # State 1: single Gemini receipt omitting cachedContentTokenCount (input=110, output=25) -> cached_input=None, cache_partial=True everywhere!
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-r2",
            "count": 1,
            "kind": "response",
            "usage": {"promptTokenCount": 110, "candidatesTokenCount": 25, "totalTokenCount": 135},
            "text": "Omitted cache reply",
        }
    )
    t_omitted = api.post(
        "/api/tasks",
        json={"text": "Omitted cache", "request_id": "r2-i06-omitted", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    d_omitted = api.get(f"/api/threads/{t_omitted['thread_id']}").raise_for_status().json()
    u_ws_after_omitted = api.get("/api/usage").raise_for_status().json()
    t_omitted_row = next(r for r in api.get("/api/tasks").raise_for_status().json() if r["id"] == t_omitted["id"])
    for label, u_obj in (
        ("thread", d_omitted["usage"]),
        ("thread_own", d_omitted["own_usage"]),
        ("task", t_omitted_row["usage"]),
        ("workspace", u_ws_after_omitted),
    ):
        assert u_obj["cached_input"] is None, (label, u_obj)
        assert u_obj["cache_partial"] is True, (label, u_obj)
        assert u_obj["models"][0]["cached_input"] is None, (label, u_obj)
        assert u_obj["models"][0]["cache_partial"] is True, (label, u_obj)
        # 110 * $1.25/M + 25 * $10/M = 0.0001375 + 0.00025 = 0.0003875
        assert u_obj["estimated_usd"] == pytest.approx(0.0003875), (label, u_obj)

    # State 2: explicit cachedContentTokenCount=0 -> cached_input=0, cache_partial=False on that thread/task (while workspace is now mixed -> cache_partial=True!)
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-r2",
            "count": 1,
            "kind": "response",
            "usage": {
                "promptTokenCount": 110,
                "cachedContentTokenCount": 0,
                "candidatesTokenCount": 25,
                "totalTokenCount": 135,
            },
            "text": "Explicit zero cache",
        }
    )
    t_zero = api.post(
        "/api/tasks",
        json={"text": "Zero cache", "request_id": "r2-i06-zero", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    d_zero = api.get(f"/api/threads/{t_zero['thread_id']}").raise_for_status().json()
    assert d_zero["usage"]["cached_input"] == 0 and d_zero["usage"]["cache_partial"] is False
    assert d_zero["usage"]["models"][0]["cached_input"] == 0 and d_zero["usage"]["models"][0]["cache_partial"] is False
    # Workspace now has 1 omitted + 1 explicit zero (mixed!) -> cached_input == 0 and cache_partial is True!
    u_ws_mixed = api.get("/api/usage").raise_for_status().json()
    assert u_ws_mixed["cached_input"] == 0 and u_ws_mixed["cache_partial"] is True

    # --- I-01: >512-char overflowing Authorization (mid-token 520, trailing space 490, and 3-char header prefix 487)
    # followed by quoted x-goog-api-key or quoted double Cookie across live frames ---
    i01_cases = (
        (
            "520-goog",
            "前Authorization: Bearer " + ("M" * 520),
            ' x-goog-api-key: "LIVEGOOG777"后',
            ["LIVEGOOG777", "MMMM"],
        ),
        (
            "520-cookie",
            "前Authorization: Bearer " + ("M" * 520),
            ' Cookie: a="LIVECK1"; b=LIVECK2后',
            ["LIVECK1", "LIVECK2", "MMMM"],
        ),
        (
            "490-space-goog",
            "前Authorization: Bearer " + ("T" * 490) + " ",
            'x-goog-api-key: "LIVEGOOG777"后',
            ["LIVEGOOG777", "TTTT"],
        ),
        (
            "490-space-cookie",
            "前Authorization: Bearer " + ("T" * 490) + " ",
            'Cookie: a="LIVECK1"; b=LIVECK2后',
            ["LIVECK1", "LIVECK2", "TTTT"],
        ),
        (
            "487-prefix-goog",
            "前Authorization: Bearer " + ("T" * 487) + " x-g",
            'oog-api-key: "LIVEGOOG777"后',
            ["LIVEGOOG777", "TTTT"],
        ),
        (
            "487-prefix-cookie",
            "前Authorization: Bearer " + ("T" * 487) + " Coo",
            'kie: a="LIVECK1"; b=LIVECK2后',
            ["LIVECK1", "LIVECK2", "TTTT"],
        ),
    )
    for proto_slug, prefix, agent_obj in (("ant", "/ant-r2", ag_ant), ("gem", "/gem-r2", ag_gem)):
        for tail_slug, chunk1, chunk2, forbidden in i01_cases:
            stub.reset()
            live_frames.clear()
            stub.add_fault(
                {
                    "prefix": prefix,
                    "count": 1,
                    "kind": "response",
                    "text_chunks": [
                        chunk1,
                        chunk2,
                    ],
                }
            )
            t_ov = api.post(
                "/api/tasks",
                json={"text": "Overflow redaction", "request_id": f"r2-i01-{proto_slug}-{tail_slug}", "agent_id": agent_obj["id"]},
            ).raise_for_status().json()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
                assert await Worker(store, ChatModel(http), _noop_tool).once()
            content_deltas = [
                str(f.get("delta") or "")
                for f in live_frames
                if f.get("kind") == "content_delta"
            ]
            for idx_f, f_obj in enumerate(live_frames):
                f_dump = json.dumps(f_obj, ensure_ascii=False)
                for marker in forbidden:
                    assert marker not in f_dump, (proto_slug, tail_slug, idx_f, marker, f_dump)
            assert "".join(content_deltas) == "前[REDACTED] [REDACTED]后", (
                proto_slug,
                tail_slug,
                content_deltas,
            )
            traces_dump = json.dumps(
                api.get(f"/api/threads/{t_ov['thread_id']}/traces").raise_for_status().json(),
                ensure_ascii=False,
            )
            for marker in forbidden:
                assert marker not in traces_dump, (proto_slug, tail_slug, marker, traces_dump)
            assert "前[REDACTED] [REDACTED]后" in traces_dump

    otel_r2_raw = (otel_dir / "traces.jsonl").read_text(encoding="utf-8")
    for marker in ("LIVEGOOG777", "LIVECK1", "LIVECK2"):
        assert marker not in otel_r2_raw

    # --- I-11: Native Anthropic SSE truncated partial_json MUST fail as invalid_tool with 0 executions ---
    for slug, bad_pj in (
        ("missing-rbrace", '{"zone": "UTC"'),
        ("lone-lbrace", "{"),
    ):
        stub.reset()
        stub.add_fault(
            {
                "prefix": "/ant-r2",
                "count": 1,
                "kind": "response",
                "mode": "sse",
                "text": "",
                "tool_calls": [
                    {"id": f"toolu_{slug}", "name": "current_time", "raw_partial_json": bad_pj}
                ],
            }
        )
        t_sse_bad = api.post(
            "/api/tasks",
            json={"text": "Truncated SSE tool", "request_id": f"r2-i11-{slug}", "agent_id": ag_ant["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_sse_bad = api.get(f"/api/threads/{t_sse_bad['thread_id']}").raise_for_status().json()
        assert d_sse_bad["status"] == "failed", (slug, d_sse_bad)
        assert "invalid_tool" in d_sse_bad["messages"][-1]["text"], slug
        assert d_sse_bad["usage"]["tool_calls"] == 0, slug
        assert len(stub.by_prefix["/ant-r2"]) == 1, slug

    # Native SSE controls: empty object, multi-chunk split object, and parallel calls all execute cleanly
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/ant-r2",
            "count": 1,
            "kind": "response",
            "mode": "sse",
            "text": "",
            "tool_calls": [
                {"id": "toolu_empty", "name": "current_time", "raw_partial_json": ""},
                {"id": "toolu_split", "name": "current_time", "raw_partial_json": ['{"zo', 'ne": ', '"UTC"}']},
            ],
        }
    )
    stub.add_fault({"prefix": "/ant-r2", "count": 1, "kind": "response", "text": "Both SSE tools ran."})
    t_sse_ok = api.post(
        "/api/tasks",
        json={"text": "Valid SSE tools", "request_id": "r2-i11-valid", "agent_id": ag_ant["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    d_sse_ok = api.get(f"/api/threads/{t_sse_ok['thread_id']}").raise_for_status().json()
    assert d_sse_ok["status"] == "completed"
    assert d_sse_ok["usage"]["tool_calls"] == 2

    # --- I-08: Tool schema errors referencing parameters.properties.budget_tokens.type must NOT downgrade reasoning ---
    for proto_slug, prefix, agent_obj, err_msg in (
        (
            "ant",
            "/ant-r2",
            ag_ant,
            "tools.0.custom.input_schema.properties.budget_tokens.type: Input should be a valid string",
        ),
        (
            "gem",
            "/gem-r2",
            ag_gem,
            "Invalid value at 'tools[0].function_declarations[0].parameters.properties.budget_tokens.type'",
        ),
        (
            "gem-short",
            "/gem-r2",
            ag_gem,
            "Invalid parameter definition: parameters.properties.budget_tokens.type expected string",
        ),
    ):
        stub.reset()
        stub.add_fault(
            {
                "prefix": prefix,
                "count": 1,
                "kind": "http_error",
                "status": 400,
                "body": {"error": {"code": 400, "message": err_msg}},
            }
        )
        t_schema = api.post(
            "/api/tasks",
            json={"text": "Tool schema err", "request_id": f"r2-i08-{proto_slug}", "agent_id": agent_obj["id"]},
        ).raise_for_status().json()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
            assert await Worker(store, ChatModel(http), _noop_tool).once()
        d_schema = api.get(f"/api/threads/{t_schema['thread_id']}").raise_for_status().json()
        assert d_schema["status"] == "failed"
        assert d_schema["messages"][-1]["text"] == "model_http_400"
        assert len(stub.by_prefix[prefix]) == 1, (proto_slug, stub.by_prefix[prefix])

    # --- I-12: Gemini reusing tool call IDs across turns (Turn 1: t1=UTC, t2=Shanghai; Turn 2: t2=UTC, t1=Shanghai) ---
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/gem-r2",
            "count": 1,
            "kind": "response",
            "thinking": "Turn 1 parallel clocks",
            "thought_signature": "sig-r2-t1",
            "tool_calls": [
                {"id": "t1", "name": "current_time", "args": {"zone": "UTC"}, "thought_signature": "sig-t1-utc"},
                {"id": "t2", "name": "current_time", "args": {"zone": "Asia/Shanghai"}, "thought_signature": "sig-t2-sha"},
            ],
        }
    )
    stub.add_fault(
        {
            "prefix": "/gem-r2",
            "count": 1,
            "kind": "response",
            "thinking": "Turn 2 parallel clocks with swapped reused IDs",
            "thought_signature": "sig-r2-t2",
            "tool_calls": [
                {"id": "t2", "name": "current_time", "args": {"zone": "UTC"}, "thought_signature": "sig-t2-utc"},
                {"id": "t1", "name": "current_time", "args": {"zone": "Asia/Shanghai"}, "thought_signature": "sig-t1-sha"},
            ],
        }
    )
    stub.add_fault({"prefix": "/gem-r2", "count": 1, "kind": "response", "text": "Two-turn clocks verified."})
    t_reused = api.post(
        "/api/tasks",
        json={"text": "Two rounds of parallel clocks", "request_id": "r2-i12-reused", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    d_reused = api.get(f"/api/threads/{t_reused['thread_id']}").raise_for_status().json()
    assert d_reused["status"] == "completed"
    assert len(stub.by_prefix["/gem-r2"]) == 3

    turn3_contents = stub.by_prefix["/gem-r2"][2]["json"]["contents"]
    model_turns = [
        c for c in turn3_contents
        if c.get("role") == "model" and any("functionCall" in p or "function_call" in p for p in (c.get("parts") or []))
    ]
    user_fr_turns = [
        c for c in turn3_contents
        if c.get("role") == "user" and any("functionResponse" in p or "function_response" in p for p in (c.get("parts") or []))
    ]
    assert len(model_turns) == 2 and len(user_fr_turns) == 2

    # Turn 1 bindings: t1 -> UTC, t2 -> Asia/Shanghai
    t1_fcs = [p.get("functionCall") or p.get("function_call") for p in model_turns[0]["parts"] if "functionCall" in p or "function_call" in p]
    t1_frs = {
        (p.get("functionResponse") or p.get("function_response"))["id"]: (p.get("functionResponse") or p.get("function_response"))
        for p in user_fr_turns[0]["parts"]
        if "functionResponse" in p or "function_response" in p
    }
    assert [(fc["id"], fc["args"]["zone"]) for fc in t1_fcs] == [("t1", "UTC"), ("t2", "Asia/Shanghai")]
    assert "UTC" in json.dumps(t1_frs["t1"]["response"])
    assert "Shanghai" in json.dumps(t1_frs["t2"]["response"]) or "+08" in json.dumps(t1_frs["t2"]["response"])

    # Turn 2 bindings (reused swapped IDs!): t2 -> UTC, t1 -> Asia/Shanghai!
    t2_fcs = [p.get("functionCall") or p.get("function_call") for p in model_turns[1]["parts"] if "functionCall" in p or "function_call" in p]
    t2_frs = {
        (p.get("functionResponse") or p.get("function_response"))["id"]: (p.get("functionResponse") or p.get("function_response"))
        for p in user_fr_turns[1]["parts"]
        if "functionResponse" in p or "function_response" in p
    }
    assert [(fc["id"], fc["args"]["zone"]) for fc in t2_fcs] == [("t2", "UTC"), ("t1", "Asia/Shanghai")]
    assert "UTC" in json.dumps(t2_frs["t2"]["response"]), t2_frs
    assert "Shanghai" in json.dumps(t2_frs["t1"]["response"]) or "+08" in json.dumps(t2_frs["t1"]["response"]), t2_frs

    # Also verify out-of-order ToolMessages + cross-protocol Turn 1 (`t1` from Anthropic) followed by Gemini Turn 2 (`t1`, `t2`)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        gem_direct = AgentOSChatGemini.create(
            http=http,
            base_url="http://127.0.0.1:18980/gem-r2",
            api_key="AIzaSyGemR2SecretKey0123456789",
            model_name="gemini-3.1-pro-preview",
        )
        history_msgs = [
            HumanMessage(content="Start"),
            # Foreign Anthropic Turn 1 using id="t1"
            AIMessage(
                content="",
                tool_calls=[{"id": "t1", "name": "current_time", "args": {"zone": "America/New_York"}, "type": "tool_call"}],
                additional_kwargs={"_agentos_protocol_replay": {"protocol": "anthropic", "blocks": [{"type": "thinking", "thinking": "t", "signature": "ant-sig"}]}},
            ),
            ToolMessage(content='{"zone": "America/New_York", "iso": "NY_TURN1"}', tool_call_id="t1", name="current_time"),
            # Gemini Turn 2 reusing id="t1" (Shanghai) and id="t2" (UTC), with ToolMessages arriving in REVERSE order!
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "t2", "name": "current_time", "args": {"zone": "UTC"}, "type": "tool_call"},
                    {"id": "t1", "name": "current_time", "args": {"zone": "Asia/Shanghai"}, "type": "tool_call"},
                ],
                additional_kwargs={
                    "_agentos_protocol_replay": {
                        "protocol": "gemini",
                        "blocks": [],
                        "function_call_signatures": {},
                        "function_call_ids": ["t2", "t1"],
                    }
                },
            ),
            ToolMessage(content='{"zone": "Asia/Shanghai", "iso": "SHA_TURN2"}', tool_call_id="t1", name="current_time"),
            ToolMessage(content='{"zone": "UTC", "iso": "UTC_TURN2"}', tool_call_id="t2", name="current_time"),
        ]
        prepared = gem_direct._prepare_request(history_msgs)
        prep_contents = prepared["contents"]
        # Foreign Turn 1 must NOT carry id="t1" on Gemini wire parts, and its NY_TURN1 output must stay in Turn 1!
        assert prep_contents[1].parts[0].function_call.id is None
        assert prep_contents[2].parts[0].function_response.id is None
        assert prep_contents[2].parts[0].function_response.response["iso"] == "NY_TURN1"
        # Gemini Turn 2 has out-of-order ToolMessages: first fr_part is SHA_TURN2 (id="t1"), second is UTC_TURN2 (id="t2")!
        assert prep_contents[3].parts[0].function_call.id == "t2"
        assert prep_contents[3].parts[1].function_call.id == "t1"
        assert prep_contents[4].parts[0].function_response.id == "t1"
        assert prep_contents[4].parts[0].function_response.response["iso"] == "SHA_TURN2"
        assert prep_contents[4].parts[1].function_response.id == "t2"
        assert prep_contents[4].parts[1].function_response.response["iso"] == "UTC_TURN2"


async def test_med_group2_middleware_error_diagnostics_downgrades_live_retries_and_validation(
    mp_env: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, api, stub, stub_app = mp_env
    live_frames: list[dict[str, Any]] = []
    orig_notify = store.notify_live_trace

    def _capture_live(frame: dict[str, Any]) -> None:
        live_frames.append(frame)
        orig_notify(frame)

    monkeypatch.setattr(store, "notify_live_trace", _capture_live)

    c_gem = api.post(
        "/api/model-connections",
        json={
            "name": "Gemini MED",
            "protocol": "gemini",
            "base_url": "http://127.0.0.1:18980/gem-med",
            "api_key": "AIzaSyGemMedSecretKey0123456789",
            "model": "gemini-2.5-pro",
        },
    ).raise_for_status().json()
    c_ant = api.post(
        "/api/model-connections",
        json={
            "name": "Claude MED",
            "protocol": "anthropic",
            "base_url": "http://127.0.0.1:18980/ant-med",
            "api_key": "sk-ant-med-secret-123456",
            "model": "claude-sonnet-4-6",
        },
    ).raise_for_status().json()
    ag_gem = api.post(
        "/api/agents",
        json={
            "name": "GemMedAgent",
            "instructions": "Help.",
            "tools": [],
            "model_connection": c_gem["id"],
            "reasoning_enabled": True,
            "reasoning_effort": "high",
        },
    ).raise_for_status().json()
    ag_ant = api.post(
        "/api/agents",
        json={
            "name": "AntMedAgent",
            "instructions": "Help.",
            "tools": [],
            "model_connection": c_ant["id"],
        },
    ).raise_for_status().json()

    # 1) Downgrade (HTTP 400 thinkingConfig) -> Retry (HTTP 503) -> Terminal HTTP 400
    stub.reset()
    live_frames.clear()
    stub.add_fault(
        {
            "prefix": "/gem-med",
            "count": 1,
            "kind": "http_error",
            "status": 400,
            "headers": {"x-goog-request-id": "req_med_dg_1"},
            "body": {
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": "Unknown name \"thinkingConfig\" at 'generation_config'",
                }
            },
        }
    )
    stub.add_fault(
        {
            "prefix": "/gem-med",
            "count": 1,
            "kind": "http_error",
            "status": 503,
            "headers": {"x-goog-request-id": "req_med_503_2"},
            "body": {
                "error": {
                    "code": 503,
                    "status": "UNAVAILABLE",
                    "message": "Backend unavailable at http://127.0.0.1:18980/gem-med?key=AIzaSyLeakRetry12345678901234",
                }
            },
        }
    )
    stub.add_fault(
        {
            "prefix": "/gem-med",
            "count": 1,
            "kind": "http_error",
            "status": 400,
            "headers": {"x-goog-request-id": "req_med_400_3"},
            "body": {
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": "Context exceeded 128000 tokens on http://127.0.0.1:18980/gem-med?key=AIzaSyLeakFinal12345678901234",
                }
            },
        }
    )
    t1 = api.post(
        "/api/tasks",
        json={"text": "Diagnose failure", "request_id": "med-g2-1", "agent_id": ag_gem["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()

    tr1 = api.get(f"/api/threads/{t1['thread_id']}/traces").raise_for_status().json()
    chat1 = next(
        s for s in tr1["runs"][0]["current_attempt"]["spans"] if s["operation"] == "chat"
    )
    assert chat1["status"] == "error"
    assert chat1["error_code"] == "model_http_400"
    assert chat1["attributes"]["http.response.status_code"] == 400
    err1 = chat1["attributes"]["agentos.error"]
    assert err1["provider_code"] == "INVALID_ARGUMENT"
    assert err1["request_id"] == "req_med_400_3"
    assert "128000 tokens" in err1["summary"]
    assert chat1["attributes"]["agentos.retry_count"] == 2
    assert [r["will_retry"] for r in chat1["attributes"]["agentos.retries"]] == [True, False]
    rec_evs = chat1["attributes"]["agentos.recovery_events"]
    assert [e["recovery_action"] for e in rec_evs if e.get("recovery_action")] == [
        "downgrade:reasoning",
        "retry",
    ]
    assert len(rec_evs) == 3 and rec_evs[-1]["will_retry"] is False
    assert chat1["payload"]["error_detail"]["error"]["status"] == "INVALID_ARGUMENT"

    retry_frames = [f for f in live_frames if f.get("will_retry") is True and f.get("retry")]
    assert len(retry_frames) >= 2
    combined_dump = json.dumps([tr1, retry_frames], ensure_ascii=False)
    for forbidden in (
        "127.0.0.1:18980",
        "AIzaSyLeakRetry12345678901234",
        "AIzaSyLeakFinal12345678901234",
        "AIzaSyGemMedSecretKey0123456789",
    ):
        assert forbidden not in combined_dump

    # 2) invalid_tool & model_output_truncated diagnostics
    stub.reset()
    stub.add_fault(
        {
            "prefix": "/ant-med",
            "count": 1,
            "kind": "response",
            "mode": "sse",
            "text": "",
            "tool_calls": [
                {"id": "toolu_bad_json", "name": "current_time", "raw_partial_json": '{"zone": "UTC"'}
            ],
        }
    )
    t_inv = api.post(
        "/api/tasks",
        json={"text": "Broken tool", "request_id": "med-g2-inv", "agent_id": ag_ant["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    tr_inv = api.get(f"/api/threads/{t_inv['thread_id']}/traces").raise_for_status().json()
    chat_inv = next(
        s for s in tr_inv["runs"][0]["current_attempt"]["spans"] if s["operation"] == "chat"
    )
    assert chat_inv["error_code"] == "invalid_tool"
    assert chat_inv["attributes"]["agentos.error"]["provider_code"] == "invalid_arguments"
    assert "current_time" in chat_inv["attributes"]["agentos.error"]["summary"]
    assert chat_inv["payload"]["error_detail"]["invalid_calls"][0]["issue"] == "invalid_arguments"

    stub.reset()
    stub.add_fault(
        {
            "prefix": "/ant-med",
            "count": 1,
            "kind": "response",
            "mode": "json",
            "text": "Partial cutoff text",
            "stop_reason": "max_tokens",
        }
    )
    t_cut = api.post(
        "/api/tasks",
        json={"text": "Truncated output", "request_id": "med-g2-cut", "agent_id": ag_ant["id"]},
    ).raise_for_status().json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_app)) as http:
        assert await Worker(store, ChatModel(http), _noop_tool).once()
    tr_cut = api.get(f"/api/threads/{t_cut['thread_id']}/traces").raise_for_status().json()
    chat_cut = next(
        s for s in tr_cut["runs"][0]["current_attempt"]["spans"] if s["operation"] == "chat"
    )
    assert chat_cut["error_code"] == "model_output_truncated"
    assert chat_cut["attributes"]["agentos.error"]["finish_reason"] == "max_tokens"

