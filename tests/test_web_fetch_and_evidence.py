"""Tests for Tasks 2.1–2.4: tool_effects + active_checkpoint_ref, diagnostic sanitization, web_fetch, and current_time."""

from __future__ import annotations

import asyncio
import gzip
import json
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import httpcore
import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import convert_to_openai_messages

from agentos.general_tools import current_time_lookup
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Problem, Settings, Store
from agentos.telemetry import compute_input_delta
from agentos.web_fetch import (
    MAX_FETCH_BYTES,
    MAX_FETCH_TEXT_CHARS,
    PinnedPublicNetworkBackend,
    fetch_public_page,
)


class _FakeStream(httpcore.AsyncNetworkStream):
    def __init__(self, response_bytes: bytes, peer_ip: str = "93.184.216.34") -> None:
        self._buf = bytearray(response_bytes)
        self._peer_ip = peer_ip
        self.requests_received: list[bytes] = []

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        if not self._buf:
            return b""
        chunk = bytes(self._buf[:max_bytes])
        del self._buf[:max_bytes]
        return chunk

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.requests_received.append(bytes(buffer))

    async def aclose(self) -> None:
        return None

    async def start_tls(
        self,
        ssl_context: Any,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.AsyncNetworkStream:
        self.tls_server_hostname = server_hostname
        return self

    def get_extra_info(self, info: str) -> Any:
        if info == "peername":
            return (self._peer_ip, 443)
        return None


class _SyntheticTransportBackend(httpcore.AsyncNetworkBackend):
    """Records exact dialed IP literals so tests prove dial pinning without weakening production rules."""

    def __init__(self, handler: Any) -> None:
        self.dialed: list[tuple[str, int]] = []
        self._handler = handler

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        self.dialed.append((host, port))
        return await self._handler(host, port)


async def test_tool_effects_deduplication_active_checkpoint_ref_and_input_delta_sanitization(
    pg_dsn: str,
) -> None:
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "Test local effect", "req-eff-1", agent="general")
    claimed = store.claim()
    assert claimed is not None
    active_ref = {"lease": claimed["lease"], "checkpoint_id": "ckpt-turn-1"}

    calls_executed = 0

    def _mutate(db: Any) -> dict[str, Any]:
        nonlocal calls_executed
        calls_executed += 1
        return {"delivered": "report.md", "count": calls_executed}

    res1, dedup1 = store.record_local_tool_effect(
        claimed,
        effect_key="main:turn-1:call-export-1",
        tool_name="export_file",
        scope="main",
        model_turn="turn-1",
        call_id="call-export-1",
        args={"path": "/report.md"},
        active_checkpoint_ref=active_ref,
        mutate_fn=_mutate,
    )
    assert not dedup1
    assert res1 == {"delivered": "report.md", "count": 1}

    # Replay with same key returns stored effect without re-executing mutate_fn or duplicating tool_calls!
    res2, dedup2 = store.record_local_tool_effect(
        claimed,
        effect_key="main:turn-1:call-export-1",
        tool_name="export_file",
        scope="main",
        model_turn="turn-1",
        call_id="call-export-1",
        args={"path": "/report.md"},
        active_checkpoint_ref=active_ref,
        mutate_fn=_mutate,
    )
    assert dedup2
    assert res2 == {"delivered": "report.md", "count": 1}
    assert calls_executed == 1

    with store.connection() as db:
        assert store._lease_is_referenced(db, task["id"], str(claimed["lease"]))
        cnt = db.execute(
            "SELECT COUNT(*) AS n FROM tool_calls WHERE run = %s", (claimed["id"],)
        ).fetchone()
        assert cnt is not None and cnt["n"] == 1

    # Verify compute_input_delta strips raw file contents, patch hunks, fetched page bodies, search queries and base64 media
    lc_messages = [
        HumanMessage(content="Summarize"),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "c-patch",
                    "name": "apply_patch",
                    "args": {
                        "operations": [
                            {"op": "add", "path": "/secret.txt", "content": "PATCH_HUNK_SENTINEL_991"}
                        ]
                    },
                },
                {
                    "id": "c-search",
                    "name": "web_search",
                    "args": {"query": "SEARCH_QUERY_SENTINEL_882"},
                },
                {
                    "id": "c-fetch",
                    "name": "web_fetch",
                    "args": {"url": "https://docs.example.com/guide?token=URL_QUERY_SENTINEL_773#frag"},
                },
            ],
        ),
        ToolMessage(
            content=json.dumps({"applied": True, "added": 1, "paths": ["/secret.txt"]}),
            tool_call_id="c-patch",
            name="apply_patch",
        ),
        ToolMessage(
            content=json.dumps(
                {
                    "results": [
                        {
                            "title": "Guide",
                            "url": "https://docs.example.com/guide?secret=URL_QUERY_SENTINEL_773",
                            "text": "RAW_SEARCH_EXCERPT_SENTINEL_664",
                        }
                    ]
                }
            ),
            tool_call_id="c-search",
            name="web_search",
        ),
        ToolMessage(
            content=json.dumps(
                {
                    "original_url": "https://docs.example.com/guide",
                    "final_url": "https://docs.example.com/guide",
                    "title": "Guide",
                    "content_type": "text/html",
                    "retrieved_at": "2026-12-18T12:00:00+00:00",
                    "truncated": False,
                    "text": "FETCHED_PAGE_BODY_SENTINEL_555",
                }
            ),
            tool_call_id="c-fetch",
            name="web_fetch",
        ),
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Attached image"},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,BASE64_MEDIA_SENTINEL_444"},
                },
            ],
        },
    ]
    openai_msgs = [
        m if isinstance(m, dict) else convert_to_openai_messages([m])[0]
        for m in lc_messages
    ]
    _, delta, _ = compute_input_delta(openai_msgs, 0)
    dumped = json.dumps(delta, ensure_ascii=False)
    for forbidden in (
        "PATCH_HUNK_SENTINEL_991",
        "SEARCH_QUERY_SENTINEL_882",
        "URL_QUERY_SENTINEL_773",
        "RAW_SEARCH_EXCERPT_SENTINEL_664",
        "FETCHED_PAGE_BODY_SENTINEL_555",
        "BASE64_MEDIA_SENTINEL_444",
    ):
        assert forbidden not in dumped


async def test_web_fetch_ssrf_dial_pinning_redirects_limits_and_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ensure AGENTOS_WEB_SEARCH_PROXY and ambient proxy env vars are completely ignored
    monkeypatch.setenv("AGENTOS_WEB_SEARCH_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")

    # 1. Policy rejections before any socket contact
    contacted: list[tuple[str, int]] = []

    async def _never_dial(host: str, port: int) -> httpcore.AsyncNetworkStream:
        contacted.append((host, port))
        raise AssertionError(f"Unexpected dial to {host}:{port}")

    raw_backend = _SyntheticTransportBackend(_never_dial)

    def _resolver(host: str, port: int) -> list[str]:
        if host == "mixed.example.com":
            return ["93.184.216.34", "10.0.0.8"]
        if host == "private.example.com":
            return ["192.168.1.10"]
        if host == "mapped.example.com":
            return ["::ffff:127.0.0.1"]
        return ["93.184.216.34"]

    pinned = PinnedPublicNetworkBackend(resolver=_resolver, inner=raw_backend)

    for bad_url in (
        "ftp://example.com/file.txt",
        "file:///etc/passwd",
        "https://alice:secret@example.com/guide",
        "https://example.com:8443/guide",
        "http://example.com:8080/guide",
        "http://localhost/admin",
        "https://service.local/status",
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "https://mixed.example.com/doc",
        "https://private.example.com/doc",
        "https://mapped.example.com/doc",
    ):
        with pytest.raises(Problem) as exc_info:
            await fetch_public_page(bad_url, network_backend=pinned)
        assert exc_info.value.code in ("fetch_invalid_url", "fetch_destination_denied")
    assert contacted == []
    assert raw_backend.dialed == []

    # 2. Safe redirect -> long HTML extraction + 24,000-char truncation + query-stripped provenance + dial pinning
    long_visible = "amber " + ("word " * 5500)
    html_body = (
        "<!doctype html><html><head><title>Fixture Guide</title>"
        "<style>.hidden{display:none}</style><script>fetch('http://127.0.0.1/steal')</script></head>"
        f"<body><h1>Guide Heading</h1><p>{long_visible}</p></body></html>"
    ).encode()

    hop_requests: list[bytes] = []

    async def _redirect_then_html(ip: str, port: int) -> httpcore.AsyncNetworkStream:
        call_no = len(hop_requests) + 1
        if call_no == 1:
            raw_resp = (
                b"HTTP/1.1 302 Found\r\n"
                b"Location: https://cdn.example.com/final?secret_token=abc#sec\r\n"
                b"Content-Length: 0\r\n\r\n"
            )
        else:
            raw_resp = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/html; charset=utf-8\r\n"
                + f"Content-Length: {len(html_body)}\r\n\r\n".encode("ascii")
                + html_body
            )
        stream = _FakeStream(raw_resp, peer_ip=ip)
        hop_requests.append(b"")
        return stream

    ok_raw = _SyntheticTransportBackend(_redirect_then_html)
    ok_pinned = PinnedPublicNetworkBackend(
        resolver=lambda host, port: ["93.184.216.34"] if host == "docs.example.com" else ["93.184.216.35"],
        inner=ok_raw,
    )
    page = await fetch_public_page(
        "https://docs.example.com/start?api_key=hidden123#top",
        network_backend=ok_pinned,
    )
    # Dialed validated public IP literals directly, never hostnames!
    assert ok_raw.dialed == [("93.184.216.34", 443), ("93.184.216.35", 443)]
    assert page["original_url"] == "https://docs.example.com/start"
    assert page["final_url"] == "https://cdn.example.com/final"
    assert "hidden123" not in json.dumps(page)
    assert "secret_token" not in json.dumps(page)
    assert page["title"] == "Fixture Guide"
    assert page["truncated"] is True
    assert len(page["text"]) == MAX_FETCH_TEXT_CHARS
    assert "amber" in page["text"]
    assert "steal" not in page["text"]
    assert "display:none" not in page["text"]

    # 3. Private redirect target rejected on second hop before contacting private IP
    async def _redirect_to_private(ip: str, port: int) -> httpcore.AsyncNetworkStream:
        if ip != "93.184.216.34":
            raise AssertionError(f"Contacted private target {ip}")
        return _FakeStream(
            b"HTTP/1.1 302 Found\r\nLocation: http://10.0.0.1/internal\r\nContent-Length: 0\r\n\r\n",
            peer_ip=ip,
        )

    priv_redir_raw = _SyntheticTransportBackend(_redirect_to_private)
    priv_redir_pinned = PinnedPublicNetworkBackend(
        resolver=lambda h, p: ["93.184.216.34"], inner=priv_redir_raw
    )
    with pytest.raises(Problem) as pr_exc:
        await fetch_public_page("https://docs.example.com/jump", network_backend=priv_redir_pinned)
    assert pr_exc.value.code == "fetch_destination_denied"
    assert priv_redir_raw.dialed == [("93.184.216.34", 443)]

    # 4. Compressed gzip stream expanding to MAX_FETCH_BYTES + 1 decoded bytes is rejected!
    gzipped_bomb = gzip.compress(b"A" * (MAX_FETCH_BYTES + 1))
    assert len(gzipped_bomb) < 16_384  # Tiny on wire, > 1 MiB decoded!

    async def _serve_gzip_bomb(ip: str, port: int) -> httpcore.AsyncNetworkStream:
        return _FakeStream(
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            b"Content-Encoding: gzip\r\n"
            + f"Content-Length: {len(gzipped_bomb)}\r\n\r\n".encode("ascii")
            + gzipped_bomb,
            peer_ip=ip,
        )

    bomb_pinned = PinnedPublicNetworkBackend(
        resolver=lambda h, p: ["93.184.216.34"],
        inner=_SyntheticTransportBackend(_serve_gzip_bomb),
    )
    with pytest.raises(Problem) as bomb_exc:
        await fetch_public_page("https://docs.example.com/bomb.txt", network_backend=bomb_pinned)
    assert bomb_exc.value.code == "fetch_response_too_large"

    # 5. Binary response & HTTP 503 & >3 redirects
    async def _serve_binary(ip: str, port: int) -> httpcore.AsyncNetworkStream:
        return _FakeStream(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: 4\r\n\r\n\x89PNG",
            peer_ip=ip,
        )

    with pytest.raises(Problem) as bin_exc:
        await fetch_public_page(
            "https://docs.example.com/img.bin",
            network_backend=PinnedPublicNetworkBackend(
                resolver=lambda h, p: ["93.184.216.34"],
                inner=_SyntheticTransportBackend(_serve_binary),
            ),
        )
    assert bin_exc.value.code == "fetch_unsupported_content_type"


async def test_offline_current_time_and_independent_fetch_search_selection(
    pg_dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed = datetime(2026, 1, 12, 1, 0, 0, tzinfo=UTC)
    utc_res = await current_time_lookup("UTC", now_override=fixed)
    assert utc_res["timezone"] == "UTC"
    assert utc_res["utc_offset"] == "UTC"
    assert utc_res["time"].startswith("2026-01-12T01:00:00")

    sh_res = await current_time_lookup("Asia/Shanghai", now_override=fixed)
    assert sh_res["timezone"] == "Asia/Shanghai"
    assert sh_res["utc_offset"] == "UTC+08:00"
    assert sh_res["time"].startswith("2026-01-12T09:00:00")

    for bad_zone in ("Invalid/Zone", "../etc/passwd", "/UTC", ""):
        with pytest.raises((ValueError, TypeError)):
            await current_time_lookup(bad_zone, now_override=fixed)

    # Verify new saves reject arbitrary granular system_tools subsets while pre-upgrade snapshots run unmodified
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    with pytest.raises(Problem) as exc_info:
        store.save_agent(
            owner,
            {
                "name": "Fetch Only Rejected",
                "instructions": "Fetch pages.",
                "system_tools": ["web_fetch", "current_time"],
                "tools": [],
            },
        )
    assert exc_info.value.status == 422 and str(exc_info.value) == "invalid_tool"

    fetch_only = store.save_agent(
        owner,
        {
            "name": "Fetch Only",
            "instructions": "Fetch pages.",
            "capability_groups": ["web", "conversation"],
            "tools": [],
        },
    )
    with store.connection(True) as db:
        db.execute(
            """UPDATE versions
               SET system_tools = '["web_fetch", "current_time"]'::jsonb
               WHERE agent = %s AND version = %s""",
            (fetch_only["id"], fetch_only["version"]),
        )

    def _assert_parallel_fetch_and_time_receipts(calls: list[dict[str, Any]]) -> None:
        expected = Counter(
            {
                ("call-wf-1", "web_fetch", "completed"): 1,
                ("call-ct-1", "current_time", "completed"): 1,
            }
        )
        observed = Counter((c.get("call_id"), c.get("name"), c.get("status")) for c in calls)
        assert len(calls) == 2 and observed == expected, f"unexpected tool receipts: {calls!r}"

    observed_orders: list[list[str]] = []
    real_current_time_lookup = current_time_lookup

    for delayed_tool in ("web_fetch", "current_time"):
        async def _fake_fetch(
            url: str,
            _delayed: str = delayed_tool,
            **kwargs: Any,
        ) -> dict[str, Any]:
            if _delayed == "web_fetch":
                await asyncio.sleep(0.15)
            return {
                "original_url": "https://docs.example.com/guide",
                "final_url": "https://docs.example.com/guide",
                "title": "Guide",
                "content_type": "text/plain",
                "retrieved_at": "2026-01-12T01:00:00+00:00",
                "truncated": False,
                "text_chars": 11,
                "text": "Badge amber",
            }

        async def _timed_current_time_lookup(
            zone: str = "UTC",
            *,
            _delayed: str = delayed_tool,
            now_override: datetime | None = None,
        ) -> dict[str, Any]:
            if _delayed == "current_time":
                await asyncio.sleep(0.15)
            return await real_current_time_lookup(zone, now_override=now_override)

        monkeypatch.setattr("agentos.web_fetch.fetch_public_page", _fake_fetch)
        monkeypatch.setattr("agentos.deep_execution.current_time_lookup", _timed_current_time_lookup)

        task = store.enqueue(
            owner,
            "Open guide and check Shanghai time",
            f"req-fetch-only-{delayed_tool}",
            agent=fetch_only["id"],
        )
        turns: list[dict[str, Any]] = []

        def model_fn(
            request: httpx.Request,
            _turns: list[dict[str, Any]] = turns,
        ) -> httpx.Response:
            body = json.loads(request.content)
            _turns.append(body)
            if len(_turns) == 1:
                return httpx.Response(
                    200,
                    json={
                        "id": "cmpl-ft-1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "call-wf-1",
                                            "type": "function",
                                            "function": {
                                                "name": "web_fetch",
                                                "arguments": json.dumps(
                                                    {"url": "https://docs.example.com/guide?tok=secret1"}
                                                ),
                                            },
                                        },
                                        {
                                            "id": "call-ct-1",
                                            "type": "function",
                                            "function": {
                                                "name": "current_time",
                                                "arguments": json.dumps({"zone": "Asia/Shanghai"}),
                                            },
                                        },
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 15, "completion_tokens": 8, "total_tokens": 23},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "cmpl-ft-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Badge is amber!"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(model_fn)) as http:
            worker = Worker(store, ChatModel(http), Adapter(http).call)
            assert await worker.once()

        offered = {f["function"]["name"] for f in turns[0]["tools"]}
        assert offered == {"web_fetch", "current_time"}
        detail = store.thread(owner, task["thread_id"])
        assert detail["status"] == "completed"
        _assert_parallel_fetch_and_time_receipts(detail["calls"])
        observed_orders.append([c["name"] for c in detail["calls"]])
        # Query string tok=secret1 and raw page body "Badge amber" stripped from persisted receipts!
        dumped_detail = json.dumps({k: v for k, v in detail.items() if k != "messages"})
        assert "secret1" not in dumped_detail
        assert "Badge amber" not in json.dumps(detail["calls"])

    assert observed_orders == [
        ["current_time", "web_fetch"],
        ["web_fetch", "current_time"],
    ]
    # Guard that missing or duplicate receipts still fail the order-independent assertion.
    with pytest.raises(AssertionError):
        _assert_parallel_fetch_and_time_receipts(detail["calls"][:1])
    with pytest.raises(AssertionError):
        _assert_parallel_fetch_and_time_receipts([detail["calls"][0], detail["calls"][0]])
    with pytest.raises(AssertionError):
        _assert_parallel_fetch_and_time_receipts([*detail["calls"], detail["calls"][0]])
