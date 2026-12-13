"""Build a bounded provider view without modifying the native rubric graph."""

import json

from langchain_core.messages import BaseMessage, trim_messages

from .context_budget import NOTICE_TOKENS, context_band, context_notice, remaining_notice
from .store import Row

# Minimum space at admission. The provider controls the actual completion length.
GENERATION_HEADROOM = 2048


def timeout_notice(policy: Row) -> str:
    if policy["stream"]:
        return f"[Stream: first output {policy['first_output_seconds']:g}s | idle {policy['stall_seconds']:g}s]"
    return f"[Request timeout: {max(0, int(policy['timeout_seconds']))}s]"


def estimated_tokens(size: int) -> int:
    return (size + 2) // 3 + 64


def _size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _batch_starts(messages: list[Row]) -> list[int]:
    return [i for i, msg in enumerate(messages) if msg["role"] == "assistant"]


def _trim_batches(messages: list[Row], excess: int) -> int:
    """Keep original wire fields, including reasoning not in the message text."""
    starts = _batch_starts(messages)
    if len(starts) < 2:
        return 0
    tail = messages[starts[0]:]
    weights = [(_size(msg) + 3) // 3 for msg in tail]

    def count(items: list[BaseMessage]) -> int:
        # With strategy=last and no partials, every candidate is a suffix.
        return sum(weights[len(weights) - len(items):])

    kept = trim_messages(
        tail, strategy="last", start_on="ai", allow_partial=False,
        max_tokens=max(0, sum(weights) - excess), token_counter=count,
    )
    # Even when the soft target is too small, protect the latest whole exchange.
    cut = min(starts[-1], len(messages) - len(kept))
    del messages[starts[0]:cut]
    return sum(start < cut for start in starts)


def guide_revision(
    body: Row, *, window: int, input_tokens: int, shared_tokens: int | None, seconds: float, timing: Row,
) -> Row:
    """Decorate only the wire copy. A timeout replacement starts from the same draft."""
    remaining = remaining_notice(
        stage="revision", steps=1, input_tokens=input_tokens, shared_tokens=shared_tokens, seconds=seconds,
    )
    tail = body["messages"][-1]
    tail["content"] += (
        f"\n\n{remaining} {timeout_notice(timing)} Focus on the identified gaps. "
        "Return the complete answer in the requested format now."
    )
    projected = estimated_tokens(_size(body)) + NOTICE_TOKENS
    tail["content"] += "\n" + context_notice(projected, window, closing=True)
    return {"context_window": window, "projected_input": projected}


def guide_grading(
    body: Row, *, window: int, limit: int, steps: int, input_tokens: int,
    shared_tokens: int | None, seconds: float, timing: Row, removed: int, feedback: str = "", recheck: bool = False,
) -> Row:
    """Apply advisory pressure before the transport rechecks exact admission."""
    messages = body["messages"]
    if removed:
        # The native graph still has the full validated transcript. Never add
        # discarded batches back to the pressure estimate of a later decision.
        starts = _batch_starts(messages)
        del messages[starts[0]:starts[removed]]

    def notice(slots: int) -> str:
        return remaining_notice(
            stage="recheck" if recheck else "initial grading", steps=slots,
            input_tokens=input_tokens, shared_tokens=shared_tokens, seconds=seconds,
        )

    balance = input_tokens if shared_tokens is None else min(input_tokens, shared_tokens)
    suffix = f" {timeout_notice(timing)} At most {limit} model requests per round, including the verdict."
    if feedback:
        suffix += " Correction: The rejected batch did not run."
    estimate = estimated_tokens(_size(body) + len(notice(steps)) + len(suffix) + len(feedback)) + NOTICE_TOKENS
    band = context_band(estimate, window)
    closing = steps <= 1 or band >= 90 or balance < 2 * estimate
    suffix = notice(1 if closing else steps) + suffix
    if feedback and not closing:
        suffix += " " + feedback
    if closing:
        body["tools"] = [
            t for t in body.get("tools", []) if t["function"]["name"] == "GraderResponse"
        ]
        suffix += " Final step. Return GraderResponse now. Mark unsupported claims as gaps."
    elif steps == 2 or balance < 3 * estimate:
        suffix += " Prioritize decisive gaps. Grade now if ready."
    if messages[-1]["role"] == "user":
        messages[-1]["content"] += "\n\n" + suffix
    else:
        messages.append({"role": "user", "content": suffix})

    projected = estimated_tokens(_size(body)) + NOTICE_TOKENS
    target = min(window - GENERATION_HEADROOM, balance)
    if band >= 85:
        target = min(target, window * 3 // 4)
    if projected > target:
        removed += _trim_batches(messages, projected - target)
    if removed:
        messages[-1]["content"] += " Earlier inspections omitted. Rely only on visible evidence."
        projected = estimated_tokens(_size(body)) + NOTICE_TOKENS
    messages[-1]["content"] += "\n" + context_notice(projected, window, closing=closing)
    return {
        "context_window": window, "projected_input": estimate, "removed_batches": removed,
        "verdict_only": closing,
    }
