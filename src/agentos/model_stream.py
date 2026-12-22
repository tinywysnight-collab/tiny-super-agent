"""Native model stream deadlines, transport failures and usage extraction."""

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


def extract_usage(data: Row) -> tuple[int | None, int | None, int | None]:
    usage = data["usage"] if isinstance(data.get("usage"), dict) else {}
    details = usage.get("prompt_tokens_details")
    cached = (details if isinstance(details, dict) else {}).get(
        "cached_tokens", usage.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
    )
    return (
        token_count(usage.get("prompt_tokens")),
        token_count(usage.get("completion_tokens")),
        token_count(cached),
    )
