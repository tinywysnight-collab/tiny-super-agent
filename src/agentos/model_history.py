"""Bound model-facing history while keeping the original graph transcript readable."""

import json
from collections.abc import Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

DEFAULT_WINDOW = 128000
# The older Worker path retains its previous defaults until rollout.
LEGACY_HISTORY_BUDGET = 0.8
LEGACY_SUMMARY_TRIGGER = 0.72
EARLY_CLEAR_FRACTION = 0.55
CLEAR_TARGET_FRACTION = 0.40
CLEAR_MIN_CHARS = 600
TRANSCRIPTS = "/run_history/"


def platform_status(text: str) -> HumanMessage:
    """Build changing guidance that is sent after the history and never checkpointed."""
    return HumanMessage(content=text, additional_kwargs={"platform_status": True})


def is_platform_status(message: BaseMessage) -> bool:
    return bool(message.additional_kwargs.get("platform_status"))


def detach_status(messages: list[BaseMessage]) -> tuple[list[BaseMessage], str]:
    """Separate the trailing status so compaction and turn checks see only the conversation."""
    if messages and is_platform_status(messages[-1]):
        return messages[:-1], messages[-1].text
    return messages, ""


def _message_weight(msg: BaseMessage) -> int:
    return len(msg.text.encode()) + (
        len(json.dumps(msg.tool_calls))
        + len(str(msg.additional_kwargs.get("reasoning_content", "")).encode())
        if isinstance(msg, AIMessage)
        else 0
    )


def clear_tool_output(result: ToolMessage, turn_id: str) -> tuple[ToolMessage, int]:
    """Preserve the message boundary, returning the replayable view and byte savings."""
    if len(result.text) <= CLEAR_MIN_CHARS:
        return result, 0
    meta = [
        ln[:180]
        for ln in result.text.splitlines()
        if ln.startswith(("Saved ", "Manifest:", "Unverified", "Error", "/large_tool_results/"))
    ][:3]
    parts = [
        *meta,
        str(result.additional_kwargs.get("evidence_path") or ""),
        (
            f"[Cleared old tool output ({len(result.text)} chars); "
            f"full turn: read_file {TRANSCRIPTS}{turn_id}]"
        ),
    ]
    text = "\n".join(dict.fromkeys(filter(None, parts)))
    saved = _message_weight(result) - len(text.encode())
    if saved <= 0:
        return result, 0
    return result.model_copy(update={"content": text}), saved


def _clear_round(projected: list[BaseMessage], idx: int, saved_only: bool = False) -> int:
    """Replace one round's verbose results with references and return the bytes saved."""
    ai = projected[idx]
    if not ai.id:
        return 0
    total = 0
    for pos in range(idx + 1, len(projected)):
        cur = projected[pos]
        if not isinstance(cur, ToolMessage):
            break
        if saved_only and (cur.status == "error" or not str(
            cur.additional_kwargs.get("evidence_path", "")
        ).startswith("/large_tool_results/")):
            continue
        projected[pos], saved = clear_tool_output(cur, ai.id)
        total += saved
    return total


def clear_old_tool_outputs(
    messages: list[BaseMessage],
    window: int,
    early_fraction: float = EARLY_CLEAR_FRACTION,
    target_fraction: float = CLEAR_TARGET_FRACTION,
    *, saved_only: bool = False,
) -> tuple[list[BaseMessage], int]:
    """Tier 1: clear old tool payloads in batches before full compaction.

    Every request projects the full transcript again. Replaying the earlier request
    boundaries keeps the cleared prefix identical until usage next crosses the trigger,
    so providers can reuse it and a replacement Worker derives the same history.
    """
    trigger = max(1, int(window * early_fraction * 3))
    target = max(1, int(window * min(early_fraction, target_fraction) * 3))
    projected = list(messages)
    rounds: list[int] = []
    size = oldest = cleared = 0
    for pos in range(len(messages) + 1):
        msg = messages[pos] if pos < len(messages) else None
        # A model request ended just before each assistant message, and one is due now.
        if size > trigger and (msg is None or isinstance(msg, AIMessage)):
            # Keep the two most recent tool rounds completely intact.
            while size > target and oldest < len(rounds) - 2:
                saved = _clear_round(projected, rounds[oldest], saved_only)
                oldest += 1
                size -= saved
                cleared += saved > 0
        if msg is None:
            break
        if isinstance(msg, AIMessage) and msg.tool_calls and msg.id:
            rounds.append(pos)
        size += _message_weight(msg)
    return projected, cleared


def needs_semantic_compaction(
    messages: list[BaseMessage], window: int, fraction: float
) -> tuple[bool, int]:
    """Return (needed, evicted_turn_count) when Tier-1-cleared history still exceeds 72% window."""
    trigger = max(1, int(window * min(fraction, LEGACY_SUMMARY_TRIGGER) * 3))
    size = sum(_message_weight(m) for m in messages)
    if size <= trigger:
        return False, 0
    groups = [
        i for i, m in enumerate(messages) if isinstance(m, AIMessage) and m.tool_calls and m.id
    ]
    if len(groups) < 4:
        return False, 0
    return True, len(groups) - 2


def transcript_text(turn: AIMessage, results: Sequence[BaseMessage]) -> str:
    lines: list[str] = [turn.text]
    if turn.tool_calls:
        lines.append(json.dumps(turn.tool_calls, ensure_ascii=False))
    lines.extend(result.text for result in results)
    return "\n".join(lines)


def read_transcript(messages: Sequence[BaseMessage], turn_id: str, offset: int, limit: int) -> str:
    for idx, message in enumerate(messages):
        if isinstance(message, AIMessage) and message.id == turn_id:
            following: list[BaseMessage] = []
            for entry in messages[idx + 1 :]:
                if not isinstance(entry, ToolMessage):
                    break
                following.append(entry)
            text = transcript_text(message, following)
            # Wrap long compact JSON lines so a window always has a bounded payload.
            rows = [
                line[start : start + 512]
                for line in text.splitlines()
                for start in range(0, max(1, len(line)), 512)
            ]
            return "\n".join(rows[offset : offset + min(limit, 120)])
    return "Transcript turn unavailable."


def compact_history(
    messages: list[BaseMessage], window: int, fraction: float, *, keep_rounds: int = 1
) -> tuple[list[BaseMessage], int]:
    # A conservative byte estimate also gives non-Latin text an appropriate weight.
    budget = max(1, int(window * fraction * 3))

    weight = _message_weight
    size = sum(map(weight, messages))
    if size <= budget:
        return messages, 0
    groups = [
        i for i, m in enumerate(messages) if isinstance(m, AIMessage) and m.tool_calls and m.id
    ]
    projected = list(messages)
    count = 0
    # Keep complete recent batches intact, including every parallel result.
    for idx in groups[:-keep_rounds]:
        ai = messages[idx]
        assert isinstance(ai, AIMessage)
        abbreviated = ai.model_copy(
            update={
                "additional_kwargs": {
                    k: v for k, v in ai.additional_kwargs.items() if k != "reasoning_content"
                },
                "tool_calls": [c | {"args": {}} for c in ai.tool_calls],
            }
        )
        old_size = weight(ai)
        replacement: list[BaseMessage] = [abbreviated]
        for msg in messages[idx + 1 :]:
            if not isinstance(msg, ToolMessage):
                break
            old_size += weight(msg)
            # Keep findings at the edges and the range/limitation metadata injected by the harness.
            lines = msg.text.splitlines()
            metadata = [
                line[:220]
                for line in lines
                if line.startswith(
                    (
                        "Saved ",
                        "Delivered ",
                        "Unread ",
                        "Unverified ",
                        "Next ",
                        "/large_tool_results/",
                    )
                )
            ]
            ref = msg.additional_kwargs.get("evidence_path")
            summary = "\n".join(
                dict.fromkeys(
                    filter(
                        None,
                        [
                            json.dumps(
                                [c["args"] for c in ai.tool_calls if c["id"] == msg.tool_call_id],
                                ensure_ascii=False,
                            )[:256],
                            msg.text[:200],
                            *metadata[:4],
                            str(ref or ""),
                            msg.text[-160:],
                            f"Full turn: read_file {TRANSCRIPTS}{ai.id}",
                        ],
                    )
                )
            )
            replacement.append(msg.model_copy(update={"content": summary}))
        savings = old_size - sum(map(weight, replacement))
        if savings <= 0:
            continue
        projected[idx : idx + len(replacement)] = replacement
        count += 1
        size -= savings
        if size <= budget:
            break
    if size > budget and len(groups) > keep_rounds:
        # Second-tier condensation for deep parallel runs: condense oldest abbreviated
        # turns first, stopping as soon as budget is met without splitting the recent batches.
        for idx in groups[:-keep_rounds]:
            ai = messages[idx]
            assert isinstance(ai, AIMessage)
            call_by_id = {c["id"]: c["args"] for c in ai.tool_calls}
            pos = idx + 1
            while pos < len(projected) and isinstance(projected[pos], ToolMessage):
                cur = projected[pos]
                orig = messages[pos]
                assert isinstance(cur, ToolMessage) and isinstance(orig, ToolMessage)
                raw_args = call_by_id.get(orig.tool_call_id, {})
                keys = ",".join(sorted(raw_args)) if isinstance(raw_args, dict) else ""
                ref = orig.additional_kwargs.get("evidence_path") or (
                    (raw_args.get("file_path") or raw_args.get("path"))
                    if isinstance(raw_args, dict)
                    else ""
                )
                notice = next(
                    (
                        line[:140]
                        for line in orig.text.splitlines()
                        if line.startswith(("Unverified", "Error", "error", '{"error"'))
                    ),
                    "",
                )
                pointer = " | ".join(
                    part
                    for part in (
                        f"args({keys})" if keys else "",
                        str(ref or ""),
                        notice,
                        f"Full turn: read_file {TRANSCRIPTS}{ai.id}",
                    )
                    if part
                )
                if len(pointer) < len(cur.text):
                    tighter = cur.model_copy(update={"content": pointer})
                    size -= weight(cur) - weight(tighter)
                    projected[pos] = tighter
                pos += 1
            if size <= budget:
                break
    # User instructions and the latest exchange stay intact. If tool-turn savings were
    # insufficient, abbreviate earlier assistant prose and keep its transcript readable.
    assistant_turns = [i for i, msg in enumerate(messages) if isinstance(msg, AIMessage)]
    for idx in assistant_turns[:-1]:
        if size <= budget:
            break
        turn = messages[idx]
        assert isinstance(turn, AIMessage)
        if turn.tool_calls or not turn.id:
            continue
        questions = [line[:240] for line in turn.text.splitlines() if line.endswith(("?", "？"))]
        snapshot = "\n".join(
            dict.fromkeys(
                [
                    turn.text[:350],
                    *questions[-4:],
                    turn.text[-240:],
                    f"Full turn: read_file {TRANSCRIPTS}{turn.id}",
                ]
            )
        )
        compressed = turn.model_copy(
            update={
                "content": snapshot,
                "additional_kwargs": {
                    k: v for k, v in turn.additional_kwargs.items() if k != "reasoning_content"
                },
            }
        )
        savings = weight(turn) - weight(compressed)
        if savings > 0:
            projected[idx] = compressed
            size -= savings
            count += 1
    return projected, count
