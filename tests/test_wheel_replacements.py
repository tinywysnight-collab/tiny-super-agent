"""TDD verification for replace-reinvented-runtime-wrappers (RRW-01..RRW-05)."""

from __future__ import annotations

import io
import json
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agentos import mcp_resources, sandbox_files, web_fetch
from agentos.deep_model import (
    AgentOSChatAnthropic,
    AgentOSChatGemini,
    StreamFailure,
    _extract_visible_and_replay,
    wire_tokens,
)
from agentos.store import Problem


@pytest.mark.models
@pytest.mark.unit
@pytest.mark.asyncio
async def test_anthropic_unsigned_thinking_guard_gemini_malformed_retry_and_tiktoken_cjk() -> None:
    # 1. Unsigned thinking blocks MUST NOT be persisted as signed Anthropic replay blocks
    unsigned_ai = AIMessage(
        content=[
            {"type": "thinking", "thinking": "draft thought without signature"},
            {"type": "text", "text": "Hello"},
        ]
    )
    vis, reas, replay = _extract_visible_and_replay(unsigned_ai, "anthropic", set())
    assert vis == "Hello"
    assert reas == "draft thought without signature"
    assert replay is None

    # 2. Tool continuation turn where preceding AIMessage lacks a signed thinking block
    #    MUST auto-disable `thinking` on the Anthropic wire payload instead of triggering HTTP 400
    async with httpx.AsyncClient() as http_client:
        ant = AgentOSChatAnthropic.create(
            http=http_client,
            base_url="http://127.0.0.1:18980/anthropic",
            api_key="ant-test-key",
            model_name="claude-sonnet-4-5",
            streaming=False,
        )
        msgs = [
            HumanMessage(content="Check status"),
            AIMessage(
                content="Calling tool",
                id="ai_no_sig",
                tool_calls=[{"id": "toolu_1", "name": "ping", "args": {}}],
            ),
            ToolMessage(content='{"ok": true}', tool_call_id="toolu_1", name="ping"),
        ]
        payload = ant._get_request_payload(
            msgs,
            _agentos_anthropic_thinking={"type": "enabled", "budget_tokens": 2048},
            _agentos_anthropic_max_tokens=4096,
        )
        assert "thinking" not in payload

    # 3. Gemini non-streaming & streaming zero-output MALFORMED_FUNCTION_CALL raises retryable StreamFailure
    malformed_resp = {
        "candidates": [
            {
                "content": {"role": "model", "parts": []},
                "finishReason": "MALFORMED_FUNCTION_CALL",
            }
        ],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 0},
    }

    def gem_non_stream_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=malformed_resp)

    async with httpx.AsyncClient(transport=httpx.MockTransport(gem_non_stream_handler)) as gem_http:
        gem_ns = AgentOSChatGemini.create(
            http=gem_http,
            base_url="http://127.0.0.1:18980/gemini",
            api_key="gem-key",
            model_name="gemini-2.5-pro",
            streaming=False,
        )
        with pytest.raises(StreamFailure) as ns_exc:
            await gem_ns.ainvoke([HumanMessage(content="Call tool")])
        assert ns_exc.value.retryable is True

    def gem_stream_handler(req: httpx.Request) -> httpx.Response:
        sse = f"data: {json.dumps(malformed_resp)}\n\n".encode()
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(gem_stream_handler)) as gem_s_http:
        gem_s = AgentOSChatGemini.create(
            http=gem_s_http,
            base_url="http://127.0.0.1:18980/gemini",
            api_key="gem-key",
            model_name="gemini-2.5-pro",
            streaming=True,
        )
        with pytest.raises(StreamFailure) as s_exc:
            async for _ in gem_s.astream([HumanMessage(content="Call tool")]):
                pass
        assert s_exc.value.retryable is True

    # 4. `wire_tokens` uses tiktoken BPE tokenization rather than `len(utf8)//4`
    cjk_text = "智能体操作系统架构与安全边界设计评估报告" * 100
    # 2000 Chinese chars = 6000 UTF-8 bytes (`len//4 + 32` was >1530, whereas cl100k_base is distinct & exact)
    raw_len_div4 = len(json.dumps(cjk_text, ensure_ascii=False).encode("utf-8")) // 4 + 32
    assert wire_tokens(cjk_text) != raw_len_div4


@pytest.mark.mcp_channels
@pytest.mark.unit
def test_rfc6570_uritemplate_expansion_shared_cursor_and_bs4_extraction() -> None:
    from agentos.cursor import decode_cursor, encode_cursor

    # 1. Shared HMAC cursor roundtrip + cross-seed rejection
    cur = encode_cursor("seed-a", {"task": "t1", "scope": "main", "offset": 20})
    assert decode_cursor("seed-a", cur, expected={"task": "t1", "scope": "main"}) == 20
    with pytest.raises(Problem):
        decode_cursor("seed-b", cur, expected={"task": "t1", "scope": "main"})

    # 2. RFC 6570 Level 3 query expression `{?ref}` (previously rejected by hand-rolled regex!)
    expanded = mcp_resources._validate_and_expand_rfc6570_scalar(
        "docs://repo/{owner}/{name}{?ref}",
        {"owner": "agentos", "name": "guide", "ref": "main"},
    )
    assert expanded == "docs://repo/agentos/guide?ref=main"
    assert mcp_resources._uri_matches_advertised_template(
        "docs://repo/agentos/guide?ref=main",
        {"docs://repo/{owner}/{name}{?ref}"},
    )
    with pytest.raises(Problem):
        mcp_resources._validate_and_expand_rfc6570_scalar(
            "docs://repo/{owner}/{name}",
            {"owner": "..", "name": "passwd"},
        )

    # 3. BeautifulSoup boilerplate-aware HTML extraction strips <nav>/<footer>/<script> when <main> exists
    html_doc = """
    <html><head><title>Spec Doc</title><script>alert(1)</script></head>
    <body>
      <nav>Top Navigation Menu Boilerplate</nav>
      <main><article><h1>Core Architecture</h1><p>Lease-fenced execution details.</p></article></main>
      <footer>Copyright 2026 Boilerplate</footer>
    </body></html>
    """
    title, text = web_fetch.extract_visible_html(html_doc)
    assert title == "Spec Doc"
    assert "Core Architecture" in text
    assert "Top Navigation Menu Boilerplate" not in text
    assert "Copyright 2026 Boilerplate" not in text


@pytest.mark.sandbox
@pytest.mark.unit
def test_defusedxml_pptx_non_default_printer_settings_and_forged_zip_size() -> None:
    def make_pptx(extra: dict[str, bytes | str]) -> bytes:
        def pack(items: dict[str, bytes | str]) -> bytes:
            buf = io.BytesIO()
            with ZipFile(buf, "w", ZIP_DEFLATED) as zf:
                for k, v in items.items():
                    zf.writestr(k, v)
            return buf.getvalue()

        base: dict[str, bytes | str] = {
            "[Content_Types].xml": (
                '<Types><Override PartName="/ppt/presentation.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/></Types>'
            ),
            "_rels/.rels": '<Relationships><Relationship Type="officeDocument" Target="ppt/presentation.xml"/></Relationships>',
            "ppt/presentation.xml": "<presentation/>",
            "ppt/slides/slide1.xml": "<sld/>",
            "ppt/_rels/presentation.xml.rels": '<Relationships><Relationship Type="slide" Target="slides/slide1.xml"/></Relationships>',
            **extra,
        }
        return pack(base)

    # 1. Non-default bounded printersettings1.bin (not matching single hardcoded SHA-256) succeeds
    custom_printer_pptx = make_pptx({"ppt/printersettings/printersettings1.bin": b"\x00\x01DEVMODE_CUSTOM" * 16})
    out = sandbox_files.verified_output("custom.pptx", custom_printer_pptx)
    assert out["suffix"] == ".pptx"

    # 2. Executable MZ/ELF binary masquerading as printersettings1.bin fails closed
    exe_printer_pptx = make_pptx({"ppt/printersettings/printersettings1.bin": b"MZ\x90\x00" + b"\x00" * 64})
    with pytest.raises(Problem):
        sandbox_files.verified_output("evil_exe.pptx", exe_printer_pptx)

    # 3. Forged ZipInfo.file_size (header claims 16 bytes, deflate expands >10 MiB) fails closed via streaming read
    huge_xml = b"<sld>" + (b"A" * (11 * 1024 * 1024)) + b"</sld>"
    raw_pptx = bytearray(make_pptx({"ppt/slides/slide2.xml": huge_xml}))
    orig_le = len(huge_xml).to_bytes(4, "little")
    forged_pptx = bytes(raw_pptx).replace(orig_le, (16).to_bytes(4, "little"))
    with pytest.raises(Problem):
        sandbox_files.verified_output("zipbomb.pptx", forged_pptx)

    # 4. XML entity / DOCTYPE payload fails closed via defusedxml
    xxe_pptx = make_pptx(
        {
            "ppt/slides/slide1.xml": '<!DOCTYPE sld [<!ENTITY xxe "boom">]><sld>&xxe;</sld>',
        }
    )
    with pytest.raises(Problem):
        sandbox_files.verified_output("xxe.pptx", xxe_pptx)


@pytest.mark.observability
def test_prometheus_client_exposition_otel_sdk_resource_and_ddl_digest_stamp(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    pg_dsn: str,
) -> None:
    from agentos.observability_api import render_metrics_exposition
    from agentos.store import Settings, Store
    from agentos.telemetry import emit_otlp_log, emit_otlp_span, new_span_id, run_trace_id

    store = Store(Settings(database=pg_dsn, password="pw"))
    store.initialize()
    try:
        with store.connection() as db:
            mig = db.execute(
                "SELECT ddl_digest, updated_at FROM agentos_schema_migrations WHERE id = 1"
            ).fetchone()
            assert mig is not None and len(str(mig["ddl_digest"])) == 64

        prom_txt = render_metrics_exposition(store, openmetrics=False)
        om_txt = render_metrics_exposition(store, openmetrics=True)
        assert "# TYPE agentos_runs_queued gauge" in prom_txt
        assert not prom_txt.endswith("# EOF\n")
        assert om_txt.endswith("# EOF\n")

        otel_dir = tmp_path / "otel_sdk_test"
        monkeypatch.setenv("AGENTOS_OTEL_LOG_DIR", str(otel_dir))
        monkeypatch.setenv("AGENTOS_OTEL_LOG_MAX_BYTES", "1024")
        monkeypatch.setenv("AGENTOS_OTEL_LOG_BACKUPS", "2")
        tid = run_trace_id("run_rrw")
        for i in range(6):
            sid = new_span_id()
            emit_otlp_span(
                trace_id=tid,
                span_id=sid,
                parent_span_id=None,
                name=f"span_{i}",
                started_at=1700000000.0 + i,
                ended_at=1700000000.5 + i,
                status="ok",
                attributes={"gen_ai.operation.name": "chat", "Authorization": "Bearer secret-tok"},
            )
            emit_otlp_log(event_name="test.log", body=f"hello {i}", trace_id=tid, span_id=sid)

        trace_files = sorted(p.name for p in otel_dir.glob("traces.jsonl*"))
        assert "traces.jsonl" in trace_files and len(trace_files) <= 3
        first_line = json.loads((otel_dir / "traces.jsonl").read_text(encoding="utf-8").splitlines()[0])
        res_keys = {
            a["key"] for a in first_line["resourceSpans"][0]["resource"]["attributes"]
        }
        assert {"service.name", "telemetry.sdk.name", "telemetry.sdk.language"}.issubset(res_keys)
        assert "secret-tok" not in (otel_dir / "traces.jsonl").read_text(encoding="utf-8")
    finally:
        store.close()
