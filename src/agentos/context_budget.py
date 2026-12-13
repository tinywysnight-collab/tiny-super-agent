"""Transient, task-independent guidance for native model decisions."""

# A conservative allowance for the context line itself, in estimated tokens.
NOTICE_TOKENS = 96
_CUES = {
    90: "Conclude now with available evidence. State any unresolved gaps.",
    85: "Prepare to finish. Prioritize only decisive gaps and leave room for the answer.",
    75: "Narrow the next step to unresolved questions. Prefer targeted excerpts.",
    60: "Avoid repeated work and broad tool results.",
    0: "",
}


def context_band(estimated: int, window: int) -> int:
    return next(level for level in _CUES if 100 * estimated >= level * window)


def context_notice(estimated: int, window: int, *, closing: bool = False) -> str:
    free = max(0, window - estimated)
    cue = "" if closing else _CUES[context_band(estimated, window)]
    return f"[Context: ~{free:,}/{window:,} tokens free] {cue}".rstrip()


def remaining_notice(
    *, stage: str, steps: int, input_tokens: int, seconds: float, shared_tokens: int | None = None,
) -> str:
    """Show the balance before this request, including the current step."""
    shared = "" if shared_tokens is None else f" | shared {max(0, shared_tokens):,}"
    return (
        f"[Available: {max(0, steps)} {'step' if steps == 1 else 'steps'} incl. current"
        f" | input {max(0, input_tokens):,}"
        f"{shared} | {max(0, int(seconds))}s] [Stage: {stage}]"
    )
