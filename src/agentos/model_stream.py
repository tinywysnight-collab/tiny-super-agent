"""Native model stream deadlines, transport failures and single-source NULL-safe usage extraction."""

from __future__ import annotations

from .store import Row

STREAM_FIRST_SECONDS = 60.0
STREAM_STALL_SECONDS = 120.0


class StreamFailure(Exception):
    def __init__(self, code: str, *, retryable: bool | None = None) -> None:
        super().__init__(code)
        self.retryable = retryable


def token_count(value: object) -> int | None:
    """Only project actual nonnegative integer counts that fit a receipt."""
    return value if type(value) is int and 0 <= value < 2**63 else None


def extract_usage(data: Row, protocol: str = "openai") -> tuple[int | None, int | None, int | None]:
    """Normalize raw wire usage snapshots once without re-adding SDK UsageMetadata."""
    usage = data["usage"] if isinstance(data.get("usage"), dict) else {}
    proto = str(protocol or "openai").strip().lower()

    if proto == "anthropic":
        base_in = token_count(usage.get("input_tokens"))
        out_toks = token_count(usage.get("output_tokens"))
        cached_read = (
            token_count(usage.get("cache_read_input_tokens"))
            if usage.get("cache_read_input_tokens") is not None
            else None
        )
        if base_in is None:
            return None, out_toks, cached_read
        cc_obj = usage.get("cache_creation")
        specific_ttl_sum = 0
        has_specific_ttl = False
        if isinstance(cc_obj, dict):
            for key, val in cc_obj.items():
                if isinstance(key, str) and key.startswith("ephemeral_") and key.endswith(
                    "_input_tokens"
                ):
                    tc = token_count(val)
                    if tc is not None and tc > 0:
                        specific_ttl_sum += tc
                        has_specific_ttl = True
        cache_write = (
            specific_ttl_sum
            if has_specific_ttl
            else (token_count(usage.get("cache_creation_input_tokens")) or 0)
        )
        return base_in + cache_write + (cached_read or 0), out_toks, cached_read

    if proto == "gemini":
        prompt_toks = token_count(usage.get("promptTokenCount"))
        tool_prompt_toks = token_count(usage.get("toolUsePromptTokenCount")) or 0
        total_in = (prompt_toks + tool_prompt_toks) if prompt_toks is not None else None
        cand_toks = (
            token_count(usage.get("candidatesTokenCount"))
            if usage.get("candidatesTokenCount") is not None
            else None
        )
        thought_toks = (
            token_count(usage.get("thoughtsTokenCount"))
            if usage.get("thoughtsTokenCount") is not None
            else None
        )
        out_toks = (
            (cand_toks or 0) + (thought_toks or 0)
            if (cand_toks is not None or thought_toks is not None)
            else None
        )
        raw_cached = (
            token_count(usage.get("cachedContentTokenCount"))
            if usage.get("cachedContentTokenCount") is not None
            else None
        )
        cached = (
            raw_cached
            if (raw_cached is not None and prompt_toks is not None and raw_cached <= prompt_toks)
            else None
        )
        return total_in, out_toks, cached

    details = usage.get("prompt_tokens_details")
    raw_openai_cached: object = None
    if isinstance(details, dict) and details.get("cached_tokens") is not None:
        raw_openai_cached = details.get("cached_tokens")
    elif usage.get("cached_tokens") is not None:
        raw_openai_cached = usage.get("cached_tokens")
    elif usage.get("prompt_cache_hit_tokens") is not None:
        raw_openai_cached = usage.get("prompt_cache_hit_tokens")
    return (
        token_count(usage.get("prompt_tokens")),
        token_count(usage.get("completion_tokens")),
        token_count(raw_openai_cached),
    )
