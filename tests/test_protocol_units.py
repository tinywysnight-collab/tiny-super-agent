"""Unit TDD coverage for CJK-safe multi-protocol redaction, NULL-safe usage, and error classification."""

from __future__ import annotations

import codecs
import re

import anthropic
import httpx
import httpx2
import pytest
from google.genai import errors as genai_errors
from langchain_google_genai._common import GoogleGenerativeAIError
from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError

from agentos.model_recovery import _retry_after, classify
from agentos.model_stream import extract_usage
from agentos.redaction import REDACTED, StreamRedactor, redact_text, redact_value

CJK_CREDENTIAL_CASES: list[tuple[str, list[str]]] = [
    ("前Authorization: Bearer SAMPLEONLY123后", ["SAMPLEONLY123", "Bearer"]),
    ("前Cookie: a=EXAMPLEA; b=EXAMPLEB后", ["EXAMPLEA", "EXAMPLEB"]),
    ('前Cookie: a="EXAMPLEA"; b=EXAMPLEB后', ["EXAMPLEA", "EXAMPLEB"]),
    ('前Cookie: "EXAMPLEA"; b="EXAMPLEB"后', ["EXAMPLEA", "EXAMPLEB"]),
    ("前Set-Cookie: sid=SEC123; Path=/; Secure; HttpOnly后", ["SEC123", "HttpOnly"]),
    ("前x-api-key: secret_ant_val后", ["secret_ant_val"]),
    ("前x-goog-api-key: secret_goog_val后", ["secret_goog_val"]),
    ("前sk-ant-api03-TESTSECRET1234567890后", ["TESTSECRET1234567890", "sk-ant-"]),
    ("前AIzaSyTESTGOOGLEKEY123456789012345后", ["TESTGOOGLEKEY123456789012345", "AIzaSy"]),
]


@pytest.mark.parametrize(("sample", "forbidden"), CJK_CREDENTIAL_CASES)
def test_cjk_adjacent_credentials_across_all_five_streaming_modes(
    sample: str, forbidden: list[str]
) -> None:
    # Mode (a): full unsplit string
    full = redact_text(sample)
    assert full == f"前{REDACTED}后"
    for secret in forbidden:
        assert secret not in full

    # Mode (b): chunk boundaries split directly before/after spaces and semicolons
    parts = [p for p in re.split(r"(?=[ ;])|(?<=[ ;])", sample) if p]
    r_split = StreamRedactor()
    out_split = "".join(r_split.push(p) for p in parts) + r_split.finish()
    assert out_split == f"前{REDACTED}后"
    for secret in forbidden:
        assert secret not in out_split

    # Mode (c): 1-byte UTF-8 incremental chunk splits
    raw_utf8 = sample.encode("utf-8")
    dec = codecs.getincrementaldecoder("utf-8")()
    r_byte = StreamRedactor()
    pieces: list[str] = []
    for idx, b_val in enumerate(raw_utf8):
        ch = dec.decode(bytes([b_val]), final=(idx == len(raw_utf8) - 1))
        if ch:
            pieces.append(r_byte.push(ch))
    pieces.append(r_byte.finish())
    out_byte = "".join(pieces)
    assert out_byte == f"前{REDACTED}后"
    for secret in forbidden:
        assert secret not in out_byte

    # Mode (d): holdback buffer overflow (> max_holdback_chars)
    long_sample = sample[:-1] + ("X" * 80) + "后"
    r_ov = StreamRedactor(max_holdback_chars=64)
    out_ov = "".join(r_ov.push(ch) for ch in long_sample) + r_ov.finish()
    assert out_ov == f"前{REDACTED}后"
    for secret in forbidden:
        assert secret not in out_ov

    # 5. Mid-credential stream abort()
    cut = sample[:-3]
    r_ab = StreamRedactor()
    out_ab = "".join(r_ab.push(ch) for ch in cut) + r_ab.abort()
    assert out_ab == f"前{REDACTED}"
    for secret in forbidden:
        assert secret not in out_ab


@pytest.mark.parametrize(
    ("sample", "expected", "forbidden"),
    [
        (
            "前Authorization: Bearer SAMPLEONLY123 x-goog-api-key: GOOGSECRET456后",
            f"前{REDACTED} {REDACTED}后",
            ["SAMPLEONLY123", "GOOGSECRET456", "Bearer"],
        ),
        (
            '前Cookie: a="EXAMPLEA"; b=EXAMPLEB x-api-key: ANTSECRET789后',
            f"前{REDACTED} {REDACTED}后",
            ["EXAMPLEA", "EXAMPLEB", "ANTSECRET789"],
        ),
    ],
)
def test_compound_inline_headers_across_static_chunked_overflow_and_abort(
    sample: str, expected: str, forbidden: list[str]
) -> None:
    # Static full text
    assert redact_text(sample) == expected
    for secret in forbidden:
        assert secret not in redact_text(sample)

    # Split at spaces, semicolons, quotes, and colons
    parts = [p for p in re.split(r'(?=[ ;":])|(?<=[ ;":])', sample) if p]
    r_split = StreamRedactor()
    out_split = "".join(r_split.push(p) for p in parts) + r_split.finish()
    assert out_split == expected
    for secret in forbidden:
        assert secret not in out_split

    # 1-char streaming
    r_char = StreamRedactor()
    out_char = "".join(r_char.push(ch) for ch in sample) + r_char.finish()
    assert out_char == expected
    for secret in forbidden:
        assert secret not in out_char

    # Overflow inside second header AND overflow inside first header
    long_second = sample[:-1] + ("X" * 80) + "后"
    r_ov2 = StreamRedactor(max_holdback_chars=64)
    out_ov2 = "".join(r_ov2.push(ch) for ch in long_second) + r_ov2.finish()
    assert out_ov2.startswith("前") and out_ov2.endswith("后")
    for secret in forbidden:
        assert secret not in out_ov2

    first_overflow = (
        "前Authorization: Bearer SAMPLEONLY123"
        + ("X" * 80)
        + " x-goog-api-key: GOOGSECRET456后"
    )
    r_ov1 = StreamRedactor(max_holdback_chars=64)
    out_ov1 = "".join(r_ov1.push(ch) for ch in first_overflow) + r_ov1.finish()
    assert out_ov1.startswith("前") and out_ov1.endswith("后")
    assert "SAMPLEONLY123" not in out_ov1 and "GOOGSECRET456" not in out_ov1

    # Mid-second-header abort()
    cut = sample[:-4]
    r_ab = StreamRedactor()
    out_ab = "".join(r_ab.push(ch) for ch in cut) + r_ab.abort()
    assert out_ab == f"前{REDACTED} {REDACTED}"
    for secret in forbidden:
        assert secret not in out_ab


@pytest.mark.parametrize(
    ("chunk1", "chunk2", "forbidden"),
    [
        (
            "前Authorization: Bearer " + ("A" * 520),
            ' x-goog-api-key: "GOOGQUOTED999"后',
            ["GOOGQUOTED999", "AAAA"],
        ),
        (
            "前Authorization: Bearer " + ("A" * 520),
            ' Cookie: a="CKQUOTE1"; b=CKPLAIN2后',
            ["CKQUOTE1", "CKPLAIN2", "AAAA"],
        ),
        (
            '前Cookie: a="' + ("C" * 520),
            '"; b="CKQUOTE2" x-goog-api-key: "GOOGQUOTED888"后',
            ["CKQUOTE2", "GOOGQUOTED888", "CCCC"],
        ),
        (
            "前Authorization: Bearer " + ("T" * 490) + " ",
            'x-goog-api-key: "GOOGQUOTED999"后',
            ["GOOGQUOTED999", "TTTT"],
        ),
        (
            "前Authorization: Bearer " + ("T" * 490) + " ",
            'Cookie: a="CKQUOTE1"; b=CKPLAIN2后',
            ["CKQUOTE1", "CKPLAIN2", "TTTT"],
        ),
        (
            "前Authorization: Bearer " + ("T" * 487) + " x-g",
            'oog-api-key: "GOOGQUOTED999"后',
            ["GOOGQUOTED999", "TTTT"],
        ),
        (
            "前Authorization: Bearer " + ("T" * 487) + " Coo",
            'kie: a="CKQUOTE1"; b=CKPLAIN2后',
            ["CKQUOTE1", "CKPLAIN2", "TTTT"],
        ),
        (
            '前Cookie: a="' + ("C" * 500) + '" ',
            'x-goog-api-key: "GOOGQUOTED888"后',
            ["GOOGQUOTED888", "CCCC"],
        ),
        (
            '前Cookie: a="' + ("C" * 497) + '" x-g',
            'oog-api-key: "GOOGQUOTED888"后',
            ["GOOGQUOTED888", "CCCC"],
        ),
    ],
)
def test_overflow_first_header_followed_by_quoted_second_header_and_cookies(
    chunk1: str, chunk2: str, forbidden: list[str]
) -> None:
    combined = chunk1 + chunk2

    # 1. Single combined chunk
    r_one = StreamRedactor()
    out_one = r_one.push(combined) + r_one.finish()
    assert out_one == f"前{REDACTED} {REDACTED}后"
    for secret in forbidden:
        assert secret not in out_one

    # 2. Two-chunk split right after the >512-char overflowing first header
    r_two = StreamRedactor()
    p1 = r_two.push(chunk1)
    p2 = r_two.push(chunk2)
    p3 = r_two.finish()
    for frame in (p1, p2, p3):
        for secret in forbidden:
            assert secret not in frame
    assert (p1 + p2 + p3) == f"前{REDACTED} {REDACTED}后"

    # 3. Character-by-character streaming
    r_char = StreamRedactor()
    char_frames = [r_char.push(ch) for ch in combined]
    char_frames.append(r_char.finish())
    for frame in char_frames:
        for secret in forbidden:
            assert secret not in frame
    assert "".join(char_frames) == f"前{REDACTED} {REDACTED}后"

    # 4. Mid-second-header abort()
    cut_two = chunk2[:-4]
    r_ab = StreamRedactor()
    ab1 = r_ab.push(chunk1)
    ab2 = r_ab.push(cut_two)
    ab3 = r_ab.abort()
    for frame in (ab1, ab2, ab3):
        for secret in forbidden:
            assert secret not in frame
    assert (ab1 + ab2 + ab3) == f"前{REDACTED} {REDACTED}"


def test_overflow_sliding_window_across_all_512_boundary_offsets() -> None:
    """Sweep every overflow split offset across the 512-char holdback boundary (mid-token, space, partial header name)."""
    for pad_len in range(472, 522):
        samples = (
            (
                "前Authorization: Bearer " + ("T" * pad_len) + ' x-goog-api-key: "SWEEPGOOG777"后',
                ("SWEEPGOOG777", "TTTT"),
            ),
            (
                "前Authorization: Bearer " + ("T" * pad_len) + ' Cookie: a="SWEEPCK1"; b=SWEEPCK2后',
                ("SWEEPCK1", "SWEEPCK2", "TTTT"),
            ),
            (
                '前Cookie: a="' + ("C" * pad_len) + '"; b="SWEEPCK3" x-goog-api-key: "SWEEPGOOG888"后',
                ("SWEEPCK3", "SWEEPGOOG888", "CCCC"),
            ),
        )
        for text, forbidden in samples:
            # 1-char streaming hits the exact 513th-char overflow regardless of where it lands
            r_ch = StreamRedactor()
            frames = [r_ch.push(ch) for ch in text]
            frames.append(r_ch.finish())
            for f in frames:
                for sec in forbidden:
                    assert sec not in f, (pad_len, sec, f)
            assert "".join(frames) == f"前{REDACTED} {REDACTED}后", pad_len

            # Exact 2-chunk split at index 514 (1 leading CJK char + 513 pending chars)
            split_at = min(len(text) - 1, 514)
            r_sp = StreamRedactor()
            sp_frames = [r_sp.push(text[:split_at]), r_sp.push(text[split_at:]), r_sp.finish()]
            for f in sp_frames:
                for sec in forbidden:
                    assert sec not in f, (pad_len, split_at, sec, f)
            assert "".join(sp_frames) == f"前{REDACTED} {REDACTED}后", pad_len


def test_redact_value_sensitive_dict_keys_and_token_integer_preservation() -> None:
    payload = {
        "headers": {
            "x-goog-api-key": "AIzaSyHeaderSecret123456789012345",
            "x-api-key": "sk-ant-api03-HeaderSecret123456",
        },
        "usage": {"input_tokens": 400, "output_tokens": 300, "cached_tokens": 100},
        "note": '前"x-goog-api-key": "AIzaSyQuotedSecret123456789012345"后',
    }
    scrubbed = redact_value(payload)
    assert scrubbed["headers"]["x-goog-api-key"] == REDACTED
    assert scrubbed["headers"]["x-api-key"] == REDACTED
    assert scrubbed["usage"] == {"input_tokens": 400, "output_tokens": 300, "cached_tokens": 100}
    assert scrubbed["note"] == f"前{REDACTED}后"


def test_extract_usage_null_safe_across_openai_anthropic_and_gemini() -> None:
    # OpenAI: omitted cache -> None; explicit 0 -> 0
    assert extract_usage({"usage": {"prompt_tokens": 120, "completion_tokens": 30}}, "openai") == (
        120,
        30,
        None,
    )
    assert extract_usage(
        {
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 30,
                "prompt_tokens_details": {"cached_tokens": 0},
            }
        },
        "openai",
    ) == (120, 30, 0)

    # Anthropic: total input = input_tokens + cache_creation + cache_read; output from message_delta
    assert extract_usage(
        {
            "usage": {
                "input_tokens": 400,
                "cache_creation_input_tokens": 200,
                "cache_read_input_tokens": 1000,
                "output_tokens": 300,
            }
        },
        "anthropic",
    ) == (1600, 300, 1000)
    # Anthropic specific TTL breakdown avoids double counting cache_creation_input_tokens
    assert extract_usage(
        {
            "usage": {
                "input_tokens": 100,
                "cache_creation": {
                    "ephemeral_5m_input_tokens": 50,
                    "ephemeral_1h_input_tokens": 30,
                },
                "cache_creation_input_tokens": 80,
                "cache_read_input_tokens": 20,
                "output_tokens": 10,
            }
        },
        "anthropic",
    ) == (200, 10, 20)
    # Anthropic omitted cache_read_input_tokens stays None
    assert extract_usage({"usage": {"input_tokens": 400, "output_tokens": 50}}, "anthropic") == (
        400,
        50,
        None,
    )
    # Anthropic missing or null output_tokens stays None, while explicit 0 stays 0
    assert extract_usage({"usage": {"input_tokens": 400}}, "anthropic") == (400, None, None)
    assert extract_usage(
        {"usage": {"input_tokens": 400, "output_tokens": None}}, "anthropic"
    ) == (400, None, None)
    assert extract_usage({"usage": {"input_tokens": 400, "output_tokens": 0}}, "anthropic") == (
        400,
        0,
        None,
    )

    # Gemini Turn A: promptTokenCount + candidatesTokenCount + thoughtsTokenCount
    assert extract_usage(
        {
            "usage": {
                "promptTokenCount": 1200,
                "cachedContentTokenCount": 800,
                "candidatesTokenCount": 150,
                "thoughtsTokenCount": 250,
            }
        },
        "gemini",
    ) == (1200, 400, 800)
    # Gemini Turn B: explicit 0s preserved as 0 (not None)
    assert extract_usage(
        {
            "usage": {
                "promptTokenCount": 500,
                "cachedContentTokenCount": 0,
                "candidatesTokenCount": 0,
            }
        },
        "gemini",
    ) == (500, 0, 0)
    # Gemini Turn C: omitted cachedContentTokenCount -> None
    assert extract_usage(
        {"usage": {"promptTokenCount": 500, "candidatesTokenCount": 100}},
        "gemini",
    ) == (500, 100, None)
    # Gemini Turn D (tool-only turn): both candidatesTokenCount and thoughtsTokenCount omitted -> output is None!
    assert extract_usage({"usage": {"promptTokenCount": 500}}, "gemini") == (500, None, None)


def test_classify_anthropic_and_gemini_sdk_exceptions() -> None:
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp_credit = httpx.Response(
        429,
        request=req,
        json={
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": "Your credit balance is too low to access the Anthropic API.",
            },
        },
    )
    ant_credit = anthropic.RateLimitError(
        "credit low", response=resp_credit, body=resp_credit.json()
    )
    assert classify(ant_credit, False) == ("quota", "model_quota_credit", False)

    resp_529 = httpx.Response(
        529,
        request=req,
        json={"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
    )
    ant_529 = anthropic.InternalServerError("overloaded", response=resp_529, body=resp_529.json())
    assert classify(ant_529, False) == ("transport", "model_http_529", True)
    assert classify(ant_529, True) == ("transport", "model_http_529", False)

    ant_timeout = anthropic.APITimeoutError(request=req)
    assert classify(ant_timeout, False) == ("timeout", "model_timeout", True)

    # Google GenAI ClientError / ServerError wrapped inside ChatGoogleGenerativeAIError
    g_req = httpx.Request(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:streamGenerateContent",
    )
    g_resp_quota = httpx.Response(
        429,
        request=g_req,
        headers={"Retry-After": "600"},
        json={
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Quota exceeded for billing plan daily usage limit.",
            }
        },
    )
    g_quota_err = genai_errors.ClientError(429, g_resp_quota.json(), g_resp_quota)
    wrapped_quota = ChatGoogleGenerativeAIError("Gemini error")
    wrapped_quota.__cause__ = g_quota_err
    assert classify(wrapped_quota, False) == ("quota", "model_quota_usage", False)
    assert _retry_after(wrapped_quota) == pytest.approx(600.0)

    g_resp_rpm = httpx.Response(
        429,
        request=g_req,
        headers={"Retry-After": "45"},
        json={
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Resource exhausted: requests per minute rate limit reached.",
            }
        },
    )
    g_rpm_err = genai_errors.ClientError(429, g_resp_rpm.json(), g_resp_rpm)
    wrapped_rpm = GoogleGenerativeAIError("RPM error")
    wrapped_rpm.__cause__ = g_rpm_err
    assert classify(wrapped_rpm, False) == ("rate_limit", "model_http_429", True)
    assert _retry_after(wrapped_rpm) == pytest.approx(45.0)

    g_resp_503 = httpx.Response(
        503,
        request=g_req,
        json={"error": {"code": 503, "status": "UNAVAILABLE", "message": "Model overloaded"}},
    )
    g_503_err = genai_errors.ServerError(503, g_resp_503.json(), g_resp_503)
    assert classify(g_503_err, False) == ("transport", "model_http_503", True)

    # I-05: Free-tier per-minute quotaId with boilerplate quota/rate-limits text -> retryable rate_limit
    g_resp_free_rpm = httpx.Response(
        429,
        request=g_req,
        headers={"Retry-After": "1"},
        json={
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": (
                    "You exceeded your current quota, please check your plan and billing details. "
                    "For more information on this error, head to: https://ai.google.dev/gemini-api/docs/rate-limits."
                ),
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
    )
    g_free_rpm_err = genai_errors.ClientError(429, g_resp_free_rpm.json(), g_resp_free_rpm)
    assert classify(g_free_rpm_err, False) == ("rate_limit", "model_http_429", True)
    assert _retry_after(g_free_rpm_err) == pytest.approx(1.0)

    # I-05 reverse: Daily quota mentioning generic "rate limits" prose -> non-retryable quota cooldown
    g_resp_daily_prose = httpx.Response(
        429,
        request=g_req,
        json={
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
    )
    g_daily_err = genai_errors.ClientError(429, g_resp_daily_prose.json(), g_resp_daily_prose)
    assert classify(g_daily_err, False) == ("quota", "model_quota_usage", False)

    # I-10: Closed / unread streaming 302 response must classify as model_http_302 without ResponseNotRead
    class _UnreadRedirectStream(httpx.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            yield b"Moved"

    unread_302 = httpx.Response(
        302,
        headers={"Location": "https://evil.example/sink"},
        stream=_UnreadRedirectStream(),
        request=g_req,
    )
    redir_exc = httpx.HTTPStatusError("HTTP redirect 302 blocked", request=g_req, response=unread_302)
    assert classify(redir_exc, False) == ("content_rejection", "model_http_302", False)

    class _UnreadH2RedirectStream(httpx2.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            yield b"Moved"

    h2_req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    unread_h2_302 = httpx2.Response(
        302,
        headers={"Location": "https://evil.example/sink"},
        stream=_UnreadH2RedirectStream(),
        request=h2_req,
    )
    h2_redir_exc = httpx2.HTTPStatusError(
        "HTTP redirect 302 blocked", request=h2_req, response=unread_h2_302
    )
    assert classify(h2_redir_exc, False) == ("content_rejection", "model_http_302", False)
