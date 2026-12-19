"""Deterministic V1 Watchdog reducer, virtual scope availability, and read-only span replay."""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import json
import os
import posixpath
import secrets
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from .redaction import redact_text

WATCHDOG_POLICY_VERSION = "v1"
MAX_HISTORY_TURNS = 12
MAX_OPS_PER_TURN = 64
HIGH_INPUT_TOKEN_THRESHOLD = 50_000
SLOW_CALL_THRESHOLD_SECONDS = 180.0

WorkerWatchdogMode = Literal["observe", "nudge", "enforce"]
AgentWatchdogMode = Literal["inherit", "observe", "nudge", "enforce"]
WatchdogAction = Literal["path_correction", "nudge", "wrap_up", "child_returned", "pause"]

WORKER_MODES: frozenset[str] = frozenset({"observe", "nudge", "enforce"})
AGENT_MODES: frozenset[str] = frozenset({"inherit", "observe", "nudge", "enforce"})

_MODE_RANK: dict[str, int] = {"observe": 0, "nudge": 1, "enforce": 2}
_ACTION_RANK: dict[str, int] = {
    "path_correction": 1,
    "nudge": 2,
    "wrap_up": 3,
    "child_returned": 4,
    "pause": 5,
}
_REASON_PRIORITY: dict[str, int] = {
    "cycle": 6,
    "repeat_error": 5,
    "scope_unavailable": 5,
    "repeat_delegation": 4,
    "repeat_read": 3,
    "high_input": 2,
    "no_progress": 1,
    "slow_call": 0,
}
_WEAK_REASONS: frozenset[str] = frozenset({"no_progress", "high_input", "slow_call"})
_TRANSIENT_ERROR_PREFIXES = (
    "rate_limit",
    "tool_http_429",
    "tool_http_502",
    "tool_http_503",
    "tool_http_504",
    "mcp_http_429",
    "mcp_http_502",
    "mcp_http_503",
    "mcp_http_504",
    "timeout",
    "tool_timeout",
)
_POLLING_STATES = frozenset({"pending", "queued", "running", "in_progress", "starting", "waiting"})
_VOLATILE_RESULT_KEYS = frozenset(
    {"request_id", "trace_id", "span_id", "timestamp", "checked_at", "fetched_at", "server_time"}
)
_DEFAULT_DROP_ARGS: dict[str, Any] = {"offset": 0, "limit": None}

WATCHDOG_RECOVERY_OPTIONS: tuple[dict[str, str], ...] = (
    {"value": "Continue", "label_key": "wdOptContinue"},
    {"value": "Finish with available evidence", "label_key": "wdOptFinishEvidence"},
)


def parse_worker_watchdog_mode(raw: str | None = None) -> WorkerWatchdogMode:
    """Parse `AGENTOS_WATCHDOG_MODE`, defaulting unset to `observe` and rejecting invalid values."""
    if raw is None:
        if "AGENTOS_WATCHDOG_MODE" not in os.environ:
            return "observe"
        raw = os.environ["AGENTOS_WATCHDOG_MODE"]
    cleaned = raw.strip().lower()
    if cleaned not in WORKER_MODES:
        raise ValueError(f"invalid_watchdog_mode: {raw!r}")
    return cast(WorkerWatchdogMode, cleaned)


def resolve_effective_mode(
    worker_mode: WorkerWatchdogMode,
    agent_mode: str | None,
    *,
    caller_effective_mode: WorkerWatchdogMode | None = None,
    is_general_purpose_subagent: bool = False,
) -> WorkerWatchdogMode:
    """Resolve effective mode for main, built-in `general-purpose`, or specialist invocations."""
    if is_general_purpose_subagent and caller_effective_mode is not None:
        eff = caller_effective_mode
        return worker_mode if _MODE_RANK[worker_mode] < _MODE_RANK[eff] else eff
    norm = (agent_mode or "inherit").strip().lower()
    if norm == "inherit" or norm not in WORKER_MODES:
        return worker_mode
    candidate = cast(WorkerWatchdogMode, norm)
    return worker_mode if _MODE_RANK[worker_mode] <= _MODE_RANK[candidate] else candidate


def _normalize_vpath(raw: str | None) -> str:
    if not raw or not raw.strip():
        return "/"
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    norm = posixpath.normpath(cleaned)
    return "/" if norm in ("", ".") else norm


def _canonical_json(value: Any, *, drop_volatile: bool = False) -> str:
    def _clean(obj: Any) -> Any:
        if isinstance(obj, Mapping):
            out: dict[str, Any] = {}
            for k in sorted(obj.keys(), key=str):
                ks = str(k)
                v = obj[k]
                if drop_volatile and ks in _VOLATILE_RESULT_KEYS:
                    continue
                if not drop_volatile and ks in _DEFAULT_DROP_ARGS and v == _DEFAULT_DROP_ARGS[ks]:
                    continue
                if not drop_volatile and ks in ("path", "file_path") and isinstance(v, str):
                    out[ks] = _normalize_vpath(v)
                else:
                    out[ks] = _clean(v)
            return out
        if isinstance(obj, (list, tuple)):
            return [_clean(item) for item in obj]
        return obj

    return json.dumps(_clean(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _looks_like_polling(tool_name: str, result: Any, error_class: str | None) -> bool:
    if error_class and error_class.lower().startswith(_TRANSIENT_ERROR_PREFIXES):
        return True
    low_tool = tool_name.lower()
    if any(tok in low_tool for tok in ("poll", "status", "check_run", "workflow_run")):
        if isinstance(result, Mapping):
            st = str(result.get("status") or result.get("state") or "").strip().lower()
            if st in _POLLING_STATES:
                return True
        elif isinstance(result, str) and result.strip().lower() in _POLLING_STATES:
            return True
    return False


@dataclass(frozen=True)
class PathAvailability:
    available: bool
    unavailable_root: str | None = None
    permission_denied: bool = False
    ambiguous: bool = False
    suggested_handles: tuple[str, ...] = ()
    suggested_tools: tuple[str, ...] = ()


def check_virtual_path_availability(
    *,
    tool_name: str,
    args: Mapping[str, Any],
    state_files: Mapping[str, Any],
    authorized_mounts: set[str],
    denied_globs: Sequence[str] = (),
    enabled_tools: Sequence[str] = (),
    read_only_tools: set[str] | None = None,
) -> PathAvailability:
    """Distinguish a provably unmounted virtual root from a valid negative search or denied mount."""
    if tool_name not in {"ls", "read_file", "grep", "glob"}:
        return PathAvailability(available=True)

    raw_path = args.get("file_path" if tool_name == "read_file" else "path")
    if raw_path is not None and not isinstance(raw_path, str):
        return PathAvailability(available=True, ambiguous=True)

    norm_path = _normalize_vpath(raw_path if isinstance(raw_path, str) else "/")
    pattern = str(args.get("pattern") or "")

    # Root searches or wildcard paths have ambiguous intent and remain ordinary searches
    if norm_path == "/" or any(ch in norm_path for ch in ("*", "?", "[")):
        return PathAvailability(available=True, ambiguous=True)
    if tool_name == "glob" and norm_path == "/" and "**" in pattern:
        return PathAvailability(available=True, ambiguous=True)

    # Respect denied scopes without probing or revealing hidden mounts
    for pat in denied_globs:
        clean_pat = pat.rstrip("/")
        if fnmatch.fnmatch(norm_path, pat) or (
            clean_pat.endswith("/**") and norm_path == clean_pat[:-3]
        ):
            allowed_override = any(
                norm_path == m.rstrip("/") or norm_path.startswith(m.rstrip("/") + "/")
                for m in authorized_mounts
            )
            if not allowed_override:
                return PathAvailability(available=True, permission_denied=True)

    # Collect visible directories from authorized mounts and state files (plus implied parents)
    known_dirs: set[str] = {"/"}
    known_files: set[str] = set()
    for mount in authorized_mounts:
        m_clean = _normalize_vpath(mount)
        cur = m_clean
        while cur and cur != "/":
            known_dirs.add(cur)
            cur = posixpath.dirname(cur)

    handles: list[str] = []
    for fpath in state_files:
        nf = _normalize_vpath(str(fpath))
        known_files.add(nf)
        if nf.startswith("/large_tool_results/"):
            handles.append(nf)
        parent = posixpath.dirname(nf)
        while parent and parent != "/":
            known_dirs.add(parent)
            parent = posixpath.dirname(parent)

    # Built-in read-only virtual prefixes are always valid harness directories
    known_dirs.update({"/large_tool_results", "/conversation_history"})

    # Check if the target (or parent directory for read_file) lies in any existing or mounted tree
    if norm_path in known_files or norm_path in known_dirs:
        return PathAvailability(available=True)
    if any(norm_path.startswith(m.rstrip("/") + "/") for m in authorized_mounts):
        return PathAvailability(available=True)
    if tool_name == "read_file" and posixpath.dirname(norm_path) in known_dirs:
        # Missing filename inside an existing visible directory is a normal negative file lookup
        return PathAvailability(available=True)
    if tool_name in {"grep", "glob", "ls"} and posixpath.dirname(norm_path) in known_dirs and posixpath.dirname(norm_path) != "/":
        return PathAvailability(available=True)

    first_seg = "/" + norm_path.lstrip("/").split("/", 1)[0]
    ro_set = read_only_tools if read_only_tools is not None else set(enabled_tools)
    repo_candidates = tuple(
        t
        for t in enabled_tools
        if t in ro_set
        and any(
            kw in t.lower()
            for kw in ("repo", "file", "diff", "pull", "pr", "tree", "code", "search", "readme")
        )
    )
    return PathAvailability(
        available=False,
        unavailable_root=first_seg,
        suggested_handles=tuple(sorted(handles)[:4]),
        suggested_tools=repo_candidates[:4],
    )


def build_scope_unavailable_response(
    *,
    requested_path: str,
    availability: PathAvailability,
) -> str:
    """Build a safe, recoverable first-miss explanation without claiming repository absence."""
    safe_req = redact_text(requested_path)[:200]
    root = availability.unavailable_root or _normalize_vpath(requested_path)
    parts = [
        (
            f"Virtual path '{safe_req}' (root '{root}') is not mounted in this thread's virtual filesystem, "
            "so searching here cannot establish whether files or matches exist in an external repository."
        )
    ]
    alts: list[str] = []
    if availability.suggested_handles:
        alts.append("saved virtual results (" + ", ".join(availability.suggested_handles) + ")")
    if availability.suggested_tools:
        alts.append("authorized read tools (" + ", ".join(availability.suggested_tools) + ")")
    if alts:
        parts.append("Use " + " or ".join(alts) + " instead.")
    else:
        parts.append("Inspect `/` with `ls` to see mounted virtual files or summarize using available evidence.")
    return " ".join(parts)


@dataclass(frozen=True)
class OperationFact:
    tool_name: str
    args: Mapping[str, Any] = field(default_factory=dict)
    status: str = "ok"
    error_class: str | None = None
    result: Any = None
    span_id: str = ""
    mcp_server: str | None = None
    read_only: bool = True
    immutable_read: bool = True
    is_todo: bool = False
    is_delegation: bool = False
    is_file_mutation: bool = False
    scope_unavailable_root: str | None = None
    is_polling_or_transient: bool = False
    target_label: str | None = None
    outcome_label: str | None = None


@dataclass(frozen=True)
class TurnFact:
    turn_index: int
    chat_span_id: str
    input_tokens: int | None
    operations: tuple[OperationFact, ...] = ()
    is_final_answer: bool = False
    overflowed: bool = False
    incomplete_provenance: bool = False


@dataclass
class NormalizedOpRecord:
    tool_name: str
    target_label: str
    outcome_label: str
    status: str
    error_class: str | None
    span_id: str
    is_todo: bool
    is_delegation: bool
    is_file_mutation: bool
    immutable_read: bool
    scope_unavailable_root: str | None
    is_polling_or_transient: bool


@dataclass
class SettledTurnRecord:
    turn_index: int
    chat_span_id: str
    input_tokens: int | None
    ops: tuple[NormalizedOpRecord, ...]
    made_progress: bool
    has_gap: bool
    all_polling_or_transient: bool


@dataclass(frozen=True)
class WatchdogDecision:
    decision_id: str
    episode_id: str
    policy_version: str
    worker_mode: WorkerWatchdogMode
    effective_mode: WorkerWatchdogMode
    stage: str
    turn_index: int
    primary_reason: str
    reasons: tuple[str, ...]
    observed_value: int
    threshold: int
    evidence_span_ids: tuple[str, ...]
    disposition: Literal["observed", "pending_action", "outcome"]
    pending_action: Literal["nudge", "wrap_up", "pause", "child_returned"] | None = None
    proposed_action: str | None = None
    outcome: str | None = None
    suggested_alternatives: tuple[str, ...] = ()
    timestamp: float = field(default_factory=time.time)

    def to_pending_state(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "episode_id": self.episode_id,
            "policy_version": self.policy_version,
            "effective_mode": self.effective_mode,
            "stage": self.stage,
            "turn_index": self.turn_index,
            "primary_reason": self.primary_reason,
            "reasons": list(self.reasons),
            "observed_value": self.observed_value,
            "threshold": self.threshold,
            "evidence_span_ids": list(self.evidence_span_ids),
            "kind": self.pending_action,
            "suggested_alternatives": list(self.suggested_alternatives),
            "timestamp": self.timestamp,
        }


@dataclass
class _ActiveEpisode:
    episode_id: str
    primary_reason: str
    anchor_target: str
    strong_confirmed: bool
    hint_dispatched: bool = False
    wrap_up_dispatched: bool = False
    post_hint_stale: int = 0
    last_decision_id: str = ""


class InvocationWatchdog:
    """Bounded per-invocation deterministic progress reducer (max 12 turns, 64 ops/turn)."""

    def __init__(
        self,
        *,
        invocation_id: str,
        stage: str,
        effective_mode: WorkerWatchdogMode,
        worker_mode: WorkerWatchdogMode,
        is_child: bool = False,
        suggested_alternatives: Sequence[str] = (),
    ) -> None:
        self.invocation_id = invocation_id
        self.stage = stage
        self.effective_mode = effective_mode
        self.worker_mode = worker_mode
        self.is_child = is_child
        self.policy_version = WATCHDOG_POLICY_VERSION
        self.suggested_alternatives: tuple[str, ...] = tuple(suggested_alternatives)

        self._salt = secrets.token_bytes(16)
        self._target_labels: dict[str, str] = {}
        self._outcome_labels: dict[str, str] = {}
        self._seen_success_pairs: set[tuple[str, str]] = set()
        self._seen_valid_negative_targets: set[str] = set()
        self._turns: list[SettledTurnRecord] = []
        self._episode: _ActiveEpisode | None = None
        self._pending_decisions: dict[str, WatchdogDecision] = {}
        self._corrected_roots: set[str] = set()
        self.last_reduced_msg_id: str | None = None
        self._seq = 0

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        raw = f"{self.invocation_id}:{prefix}:{self._seq}".encode()
        return f"{prefix}_{hashlib.sha256(raw).hexdigest()[:12]}"

    def reset_window(self) -> None:
        """Start a fresh counting window on new user instructions, accepted answers, or grading feedback."""
        self._turns.clear()
        self._episode = None
        self._pending_decisions.clear()

    def should_correct_unavailable_root(self, root: str) -> tuple[bool, str]:
        """Determine whether to rewrite a virtual scope miss and return `(apply_rewrite, disposition)`."""
        is_first = root not in self._corrected_roots
        if self.effective_mode == "observe":
            return False, "observed"
        if is_first:
            self._corrected_roots.add(root)
            return True, "path_correction"
        # Subsequent misses remain explicit as recoverable tool responses without double-counting path_correction
        return True, "repeat_scope_miss"

    def _label_target(self, op: OperationFact) -> str:
        if op.target_label:
            return op.target_label
        if op.scope_unavailable_root:
            raw_key = f"scope_unavailable:{op.scope_unavailable_root}"
        else:
            raw_key = f"{op.tool_name}:{op.mcp_server or ''}:{_canonical_json(op.args)}"
        digest = hashlib.blake2b(raw_key.encode("utf-8"), key=self._salt, digest_size=16).hexdigest()
        if digest not in self._target_labels:
            self._target_labels[digest] = f"t#{len(self._target_labels) + 1}"
        return self._target_labels[digest]

    def _label_outcome(self, op: OperationFact) -> str:
        if op.outcome_label:
            return op.outcome_label
        if op.status != "ok":
            raw_key = f"err:{op.error_class or 'tool_error'}"
        elif op.scope_unavailable_root:
            raw_key = f"unavail:{op.scope_unavailable_root}"
        else:
            raw_key = f"ok:{_canonical_json(op.result, drop_volatile=True)}"
        digest = hashlib.blake2b(raw_key.encode("utf-8"), key=self._salt, digest_size=16).hexdigest()
        if digest not in self._outcome_labels:
            self._outcome_labels[digest] = f"o#{len(self._outcome_labels) + 1}"
        return self._outcome_labels[digest]

    def normalize_operation(self, op: OperationFact) -> NormalizedOpRecord:
        polling = (
            op.is_polling_or_transient
            or op.tool_name == "sleep"
            or _looks_like_polling(op.tool_name, op.result, op.error_class)
        )
        immutable_ro = bool(
            op.immutable_read
            and not polling
            and op.tool_name
            not in {"current_time", "context_info", "read_todos", "sleep", "send_update"}
        )
        return NormalizedOpRecord(
            tool_name=op.tool_name,
            target_label=self._label_target(op),
            outcome_label=self._label_outcome(op),
            status="error" if (op.status != "ok" or op.scope_unavailable_root) else "ok",
            error_class=op.error_class or ("scope_unavailable" if op.scope_unavailable_root else None),
            span_id=op.span_id,
            is_todo=op.is_todo or op.tool_name in {"write_todos", "send_update"},
            is_delegation=op.is_delegation or op.tool_name == "task",
            is_file_mutation=op.is_file_mutation
            or op.tool_name in {"write_file", "edit_file", "delete", "apply_patch"},
            immutable_read=immutable_ro,
            scope_unavailable_root=op.scope_unavailable_root,
            is_polling_or_transient=polling,
        )

    def confirm_action_dispatched(
        self,
        decision_id: str,
        *,
        restored_pending: Mapping[str, Any] | None = None,
    ) -> WatchdogDecision | None:
        """Mark a pending `nudge` or `wrap_up` as actually delivered to the provider."""
        dec = self._pending_decisions.pop(decision_id, None)
        if self._episode is None and restored_pending is not None:
            r_kind = str(restored_pending.get("kind") or "")
            if r_kind in ("nudge", "wrap_up"):
                self._episode = _ActiveEpisode(
                    episode_id=str(restored_pending.get("episode_id") or self._next_id("ep")),
                    primary_reason=str(restored_pending.get("primary_reason") or "repeat_error"),
                    anchor_target="*",
                    strong_confirmed=(r_kind == "wrap_up"),
                    hint_dispatched=True,
                    wrap_up_dispatched=(r_kind == "wrap_up"),
                    post_hint_stale=0,
                    last_decision_id=decision_id,
                )
            return dec
        if dec is None or self._episode is None:
            return dec
        if self._episode.episode_id != dec.episode_id:
            return dec
        if dec.pending_action == "nudge":
            self._episode.hint_dispatched = True
            self._episode.post_hint_stale = 0
        elif dec.pending_action == "wrap_up":
            self._episode.wrap_up_dispatched = True
        return dec

    def evaluate_settled_turn(self, turn: TurnFact) -> WatchdogDecision | None:
        """Reduce one settled logical turn and emit an observation, pending action, or recovery outcome."""
        if turn.is_final_answer or not turn.operations:
            if turn.is_final_answer and self._episode is not None and self._episode.wrap_up_dispatched:
                ep = self._episode
                self._episode = None
                return WatchdogDecision(
                    decision_id=self._next_id("wd"),
                    episode_id=ep.episode_id,
                    policy_version=self.policy_version,
                    worker_mode=self.worker_mode,
                    effective_mode=self.effective_mode,
                    stage=self.stage,
                    turn_index=turn.turn_index,
                    primary_reason=ep.primary_reason,
                    reasons=(ep.primary_reason,),
                    observed_value=1,
                    threshold=1,
                    evidence_span_ids=(turn.chat_span_id,) if turn.chat_span_id else (),
                    disposition="outcome",
                    outcome="answered",
                )
            return None

        has_gap = turn.overflowed or turn.incomplete_provenance or len(turn.operations) > MAX_OPS_PER_TURN
        bounded_ops = tuple(self.normalize_operation(op) for op in turn.operations[:MAX_OPS_PER_TURN])

        # Determine whether any operation in this batch produced materially new evidence
        made_progress = False
        for nop in bounded_ops:
            if nop.is_todo:
                continue
            if nop.status != "ok" or nop.scope_unavailable_root:
                continue
            pair = (nop.target_label, nop.outcome_label)
            if nop.is_file_mutation and pair not in self._seen_success_pairs:
                self._seen_success_pairs.add(pair)
                made_progress = True
            elif pair not in self._seen_success_pairs:
                # First successful read/search/delegation of a distinct target or changed outcome counts as progress
                self._seen_success_pairs.add(pair)
                made_progress = True

        all_polling = bool(bounded_ops) and all(nop.is_polling_or_transient for nop in bounded_ops)
        rec = SettledTurnRecord(
            turn_index=turn.turn_index,
            chat_span_id=turn.chat_span_id,
            input_tokens=turn.input_tokens,
            ops=bounded_ops,
            made_progress=made_progress,
            has_gap=has_gap,
            all_polling_or_transient=all_polling,
        )
        self._turns.append(rec)
        if len(self._turns) > MAX_HISTORY_TURNS:
            self._turns = self._turns[-MAX_HISTORY_TURNS:]

        # Mixed or standalone progress wins over duplicates and clears active escalation!
        if made_progress:
            if self._episode is not None:
                prev_ep = self._episode
                self._episode = None
                self._pending_decisions.clear()
                # Clear escalation streak by retaining only this turn as the new window anchor
                self._turns = [rec]
                ev_ids = tuple(
                    x for x in (turn.chat_span_id, *(o.span_id for o in bounded_ops)) if x
                )
                return WatchdogDecision(
                    decision_id=self._next_id("wd"),
                    episode_id=prev_ep.episode_id,
                    policy_version=self.policy_version,
                    worker_mode=self.worker_mode,
                    effective_mode=self.effective_mode,
                    stage=self.stage,
                    turn_index=turn.turn_index,
                    primary_reason=prev_ep.primary_reason,
                    reasons=(prev_ep.primary_reason,),
                    observed_value=1,
                    threshold=1,
                    evidence_span_ids=ev_ids[:8],
                    disposition="outcome",
                    outcome="recovered",
                )
            return None

        # Detect all active signals on the trailing non-gap window
        valid_tail: list[SettledTurnRecord] = []
        for t_rec in reversed(self._turns):
            if t_rec.has_gap:
                break
            valid_tail.append(t_rec)
        valid_tail.reverse()
        if not valid_tail:
            return None

        findings: list[tuple[str, int, int, str, tuple[str, ...], bool]] = []
        # tuple: (reason, observed, threshold, anchor_target, evidence_span_ids, strong_eligible)

        # 1. Cycle: last 6 turns form A B A B A B with 2 distinct stable single-op pairs and no progress after pair 1
        if len(valid_tail) >= 6:
            last6 = valid_tail[-6:]
            if all(len(x.ops) == 1 and not x.ops[0].is_todo for x in last6) and not any(
                x.made_progress for x in last6[2:]
            ):
                pairs6 = [(x.ops[0].target_label, x.ops[0].outcome_label) for x in last6]
                if (
                    pairs6[0] != pairs6[1]
                    and pairs6[0] == pairs6[2] == pairs6[4]
                    and pairs6[1] == pairs6[3] == pairs6[5]
                ):
                    strong_cyc = not any(x.all_polling_or_transient for x in last6)
                    ev = tuple(
                        s
                        for x in last6
                        for s in (x.chat_span_id, x.ops[0].span_id)
                        if s
                    )
                    findings.append(
                        (
                            "cycle",
                            6,
                            6,
                            f"{pairs6[0][0]}+{pairs6[1][0]}",
                            ev,
                            strong_cyc,
                        )
                    )

        # 2. Repeat error / scope_unavailable: 3 consecutive non-progress turns with same target & recoverable error
        if len(valid_tail) >= 3:
            last3 = valid_tail[-3:]
            common_err_targets: set[tuple[str, str]] | None = None
            if all(not x.made_progress for x in last3):
                for x in last3:
                    t_errs = {
                        (o.target_label, o.error_class or "tool_error")
                        for o in x.ops
                        if o.status == "error"
                    }
                    common_err_targets = (
                        t_errs if common_err_targets is None else (common_err_targets & t_errs)
                    )
            if common_err_targets:
                tgt_lbl, err_cls = min(common_err_targets)
                is_transient = any(x.all_polling_or_transient for x in last3) or err_cls.lower().startswith(
                    _TRANSIENT_ERROR_PREFIXES
                )
                reason_name = "repeat_error"
                ev = tuple(
                    s
                    for x in last3
                    for s in (x.chat_span_id, *(o.span_id for o in x.ops if o.target_label == tgt_lbl))
                    if s
                )
                findings.append((reason_name, 3, 3, tgt_lbl, ev, not is_transient))

        # 3. Repeat read / repeat delegation: 3 equivalent requests & outcomes in last 5 turns without intervening progress
        window5: list[SettledTurnRecord] = []
        for idx_rev, x in enumerate(reversed(valid_tail[-5:])):
            window5.append(x)
            if x.made_progress and idx_rev > 0:
                # An anchor read with `made_progress=True` can start the 3-repeat sequence, so include it and stop
                break
        window5.reverse()
        if len(window5) >= 3:
            pair_turns: dict[tuple[str, str, bool, bool], list[SettledTurnRecord]] = {}
            for x in window5:
                seen_in_turn: set[tuple[str, str, bool, bool]] = set()
                for o in x.ops:
                    if o.status != "ok" or o.is_todo or o.is_file_mutation:
                        continue
                    key = (o.target_label, o.outcome_label, o.is_delegation, o.immutable_read)
                    if key not in seen_in_turn:
                        seen_in_turn.add(key)
                        pair_turns.setdefault(key, []).append(x)
            for (tgt_lbl, _out_lbl, is_del, is_imm), matched_turns in pair_turns.items():
                if len(matched_turns) >= 3:
                    r_name = "repeat_delegation" if is_del else "repeat_read"
                    strong_rep = (is_imm or is_del) and not any(
                        mt.all_polling_or_transient for mt in matched_turns
                    )
                    ev = tuple(
                        s
                        for mt in matched_turns[-3:]
                        for s in (
                            mt.chat_span_id,
                            *(o.span_id for o in mt.ops if o.target_label == tgt_lbl),
                        )
                        if s
                    )
                    findings.append((r_name, len(matched_turns), 3, tgt_lbl, ev, strong_rep))

        # 4. Weak stagnation: 4 consecutive settled turns with no progress (+ high_input if 4 reported inputs >= 50,000)
        no_prog_tail: list[SettledTurnRecord] = []
        for x in reversed(valid_tail):
            if x.made_progress:
                break
            no_prog_tail.append(x)
        no_prog_tail.reverse()
        if len(no_prog_tail) >= 4:
            last4 = no_prog_tail[-4:]
            ev4 = tuple(
                s for x in last4 for s in (x.chat_span_id, *(o.span_id for o in x.ops)) if s
            )
            findings.append(("no_progress", len(no_prog_tail), 4, "stagnation", ev4, False))
            if all(x.input_tokens is not None for x in last4):
                tok_sum = sum(int(x.input_tokens or 0) for x in last4)
                if tok_sum >= HIGH_INPUT_TOKEN_THRESHOLD:
                    findings.append(
                        ("high_input", tok_sum, HIGH_INPUT_TOKEN_THRESHOLD, "stagnation", ev4, False)
                    )

        if not findings:
            # Break post-hint confirmation streak if this turn did not match an established problem
            if self._episode is not None and self._episode.hint_dispatched:
                self._episode.post_hint_stale = 0
            return None

        # Sort findings by priority descending
        findings.sort(key=lambda item: _REASON_PRIORITY.get(item[0], 0), reverse=True)
        primary_reason, obs_val, thresh_val, anchor_tgt, primary_ev, _ = findings[0]
        all_reasons = tuple(dict.fromkeys(f[0] for f in findings))
        any_strong = any(f[5] for f in findings)
        strong_finding = next((f for f in findings if f[5]), None)

        # Episode state transition
        if self._episode is None:
            ep_id = self._next_id("ep")
            self._episode = _ActiveEpisode(
                episode_id=ep_id,
                primary_reason=primary_reason,
                anchor_target=strong_finding[3] if strong_finding else anchor_tgt,
                strong_confirmed=any_strong,
            )
            if self.effective_mode == "observe":
                return WatchdogDecision(
                    decision_id=self._next_id("wd"),
                    episode_id=ep_id,
                    policy_version=self.policy_version,
                    worker_mode=self.worker_mode,
                    effective_mode=self.effective_mode,
                    stage=self.stage,
                    turn_index=turn.turn_index,
                    primary_reason=primary_reason,
                    reasons=all_reasons,
                    observed_value=obs_val,
                    threshold=thresh_val,
                    evidence_span_ids=primary_ev[:12],
                    disposition="observed",
                    proposed_action="nudge",
                    suggested_alternatives=self.suggested_alternatives,
                )
            dec = WatchdogDecision(
                decision_id=self._next_id("wd"),
                episode_id=ep_id,
                policy_version=self.policy_version,
                worker_mode=self.worker_mode,
                effective_mode=self.effective_mode,
                stage=self.stage,
                turn_index=turn.turn_index,
                primary_reason=primary_reason,
                reasons=all_reasons,
                observed_value=obs_val,
                threshold=thresh_val,
                evidence_span_ids=primary_ev[:12],
                disposition="pending_action",
                pending_action="nudge",
                suggested_alternatives=self.suggested_alternatives,
            )
            self._episode.last_decision_id = dec.decision_id
            self._pending_decisions[dec.decision_id] = dec
            return dec

        # Existing active episode
        ep = self._episode
        if _REASON_PRIORITY.get(primary_reason, 0) > _REASON_PRIORITY.get(ep.primary_reason, 0):
            ep.primary_reason = primary_reason

        # Upgrade weak-initial episode if strong repetition threshold is now reached
        if not ep.strong_confirmed and strong_finding is not None:
            ep.strong_confirmed = True
            ep.anchor_target = strong_finding[3]
            ep.post_hint_stale = 0

        same_strong_problem = (
            strong_finding is not None
            and (
                ep.anchor_target == "*"
                or strong_finding[3] == ep.anchor_target
                or (strong_finding[0] == "cycle" and ep.anchor_target in strong_finding[3])
            )
        )

        if self.effective_mode in ("observe", "nudge") or not ep.strong_confirmed or not same_strong_problem:
            if not same_strong_problem:
                ep.post_hint_stale = 0
            # Emit an observation when a higher-priority reason (e.g. cycle after repeat_read) or observe mode triggers
            return WatchdogDecision(
                decision_id=self._next_id("wd"),
                episode_id=ep.episode_id,
                policy_version=self.policy_version,
                worker_mode=self.worker_mode,
                effective_mode=self.effective_mode,
                stage=self.stage,
                turn_index=turn.turn_index,
                primary_reason=primary_reason,
                reasons=all_reasons,
                observed_value=obs_val,
                threshold=thresh_val,
                evidence_span_ids=primary_ev[:12],
                disposition="observed",
                suggested_alternatives=self.suggested_alternatives,
            )

        # Enforce mode with confirmed persistent strong problem
        if not ep.hint_dispatched:
            return None

        if not ep.wrap_up_dispatched:
            ep.post_hint_stale += 1
            if ep.post_hint_stale < 2:
                return None
            dec = WatchdogDecision(
                decision_id=self._next_id("wd"),
                episode_id=ep.episode_id,
                policy_version=self.policy_version,
                worker_mode=self.worker_mode,
                effective_mode=self.effective_mode,
                stage=self.stage,
                turn_index=turn.turn_index,
                primary_reason=strong_finding[0] if strong_finding else primary_reason,
                reasons=all_reasons,
                observed_value=ep.post_hint_stale,
                threshold=2,
                evidence_span_ids=primary_ev[:12],
                disposition="pending_action",
                pending_action="wrap_up",
                suggested_alternatives=self.suggested_alternatives,
            )
            ep.last_decision_id = dec.decision_id
            self._pending_decisions[dec.decision_id] = dec
            return dec

        # Wrap-up was already dispatched, and the next turn still repeated the confirmed blocker!
        terminal_action: Literal["pause", "child_returned"] = (
            "child_returned" if self.is_child else "pause"
        )
        dec = WatchdogDecision(
            decision_id=self._next_id("wd"),
            episode_id=ep.episode_id,
            policy_version=self.policy_version,
            worker_mode=self.worker_mode,
            effective_mode=self.effective_mode,
            stage=self.stage,
            turn_index=turn.turn_index,
            primary_reason=strong_finding[0] if strong_finding else primary_reason,
            reasons=all_reasons,
            observed_value=1,
            threshold=1,
            evidence_span_ids=primary_ev[:12],
            disposition="pending_action",
            pending_action=terminal_action,
            suggested_alternatives=self.suggested_alternatives,
        )
        ep.last_decision_id = dec.decision_id
        self._pending_decisions[dec.decision_id] = dec
        return dec


def build_watchdog_prompt_notice(pending: Mapping[str, Any]) -> str:
    """Render a deterministic, credential-free ephemeral tail notice for `nudge` or `wrap_up`."""
    kind = str(pending.get("kind") or "nudge")
    reason = str(pending.get("primary_reason") or "no_progress")
    alts = [redact_text(str(x))[:80] for x in (pending.get("suggested_alternatives") or ()) if x]
    alt_clause = (
        f" Try authorized alternatives ({', '.join(alts[:4])}) or saved virtual files."
        if alts
        else " Use already recorded evidence or change your approach instead of repeating the same call."
    )
    if kind == "wrap_up":
        return (
            f"\n\n[Watchdog wrap-up ({reason}): Repeated unproductive turns persisted after guidance. "
            "Do not repeat the blocked operation again; synthesize your best partial answer now from "
            "verified evidence and explicitly note any unverified gaps or limitations.]"
        )
    return (
        f"\n\n[Watchdog hint ({reason}): Recent turns repeated the same unproductive outcome without "
        f"new evidence.{alt_clause}]"
    )


def build_child_early_return_text(pending: Mapping[str, Any]) -> str:
    """Build a bounded partial response returned locally to the parent `task` tool on `child_returned`."""
    reason = str(pending.get("primary_reason") or "repeat_error")
    decision_id = str(pending.get("decision_id") or "")
    ev = [str(x) for x in (pending.get("evidence_span_ids") or ()) if x][:4]
    ev_note = f" (evidence spans: {', '.join(ev)})" if ev else ""
    return (
        f"[Watchdog partial subagent return · reason={reason}"
        + (f" · decision={decision_id}" if decision_id else "")
        + f"]: Stopped repeating blocked subagent work after wrap-up{ev_note}. "
        "Synthesize using verified evidence collected so far and report this limitation if material."
    )


def build_watchdog_interrupt_payload(pending: Mapping[str, Any]) -> dict[str, Any]:
    """Build structured `interrupt(...)` metadata for a safe main-Agent Watchdog pause."""
    reason = str(pending.get("primary_reason") or "repeat_error")
    decision_id = str(pending.get("decision_id") or "")
    ev_ids = [str(x) for x in (pending.get("evidence_span_ids") or ()) if x][:8]
    text = (
        f"Watchdog paused execution because `{reason}` persisted after wrap-up guidance. "
        "Choose Continue, Finish with available evidence, or provide new instructions."
    )
    return {
        "kind": "watchdog",
        "text": text,
        "options": [opt["value"] for opt in WATCHDOG_RECOVERY_OPTIONS],
        "option_defs": [dict(opt) for opt in WATCHDOG_RECOVERY_OPTIONS],
        "watchdog": {
            "decision_id": decision_id,
            "episode_id": str(pending.get("episode_id") or ""),
            "reason": reason,
            "reasons": list(pending.get("reasons") or [reason]),
            "observed_value": pending.get("observed_value"),
            "threshold": pending.get("threshold"),
            "evidence_span_ids": ev_ids,
            "policy_version": str(pending.get("policy_version") or WATCHDOG_POLICY_VERSION),
        },
    }


def reconcile_checkpoint_pending_decision(
    pending: Mapping[str, Any] | None,
    *,
    current_effective_mode: WorkerWatchdogMode,
    is_rerun: bool,
) -> dict[str, Any] | None:
    """Re-evaluate a checkpointed `watchdog_pending` decision across `rerun` or mode downgrades."""
    if not pending or not isinstance(pending, Mapping):
        return None
    kind = str(pending.get("kind") or "")
    if not kind:
        return None
    if current_effective_mode == "observe":
        return None
    if current_effective_mode == "nudge":
        if kind in ("wrap_up", "pause", "child_returned"):
            return None
        return dict(pending) | {"effective_mode": current_effective_mode}
    # current_effective_mode == "enforce"
    if is_rerun and kind in ("pause", "child_returned"):
        # Reset checkpointed terminal stop on a fresh rerun so at least one new turn runs under fresh budget
        return None
    return dict(pending) | {"effective_mode": current_effective_mode}


@dataclass
class RunWatchdogCollector:
    """Thread-safe run-scoped collector tracking per-invocation Watchdog state and canonical summary."""

    run_id: str
    worker_mode: WorkerWatchdogMode
    main_effective_mode: WorkerWatchdogMode
    policy_version: str = WATCHDOG_POLICY_VERSION
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _invocations: dict[str, InvocationWatchdog] = field(default_factory=dict)
    _observed_events: list[dict[str, Any]] = field(default_factory=list)
    _confirmed_actions: list[dict[str, Any]] = field(default_factory=list)
    _outcomes: list[dict[str, Any]] = field(default_factory=list)
    _paused: bool = False
    _pause_decision_id: str | None = None
    _last_event_at: float | None = None

    def get_or_create_invocation(
        self,
        invocation_id: str,
        *,
        stage: str,
        effective_mode: WorkerWatchdogMode,
        is_child: bool,
        suggested_alternatives: Sequence[str] = (),
    ) -> InvocationWatchdog:
        with self._lock:
            existing = self._invocations.get(invocation_id)
            if existing is not None:
                return existing
            inv = InvocationWatchdog(
                invocation_id=invocation_id,
                stage=stage,
                effective_mode=effective_mode,
                worker_mode=self.worker_mode,
                is_child=is_child,
                suggested_alternatives=suggested_alternatives,
            )
            self._invocations[invocation_id] = inv
            return inv

    def drop_invocation(self, invocation_id: str) -> None:
        with self._lock:
            self._invocations.pop(invocation_id, None)

    def record_observation(
        self,
        *,
        decision_id: str,
        reason: str,
        stage: str,
        timestamp: float | None = None,
        span_id: str | None = None,
    ) -> dict[str, Any]:
        ts = timestamp if timestamp is not None else time.time()
        with self._lock:
            if not any(x["decision_id"] == decision_id for x in self._observed_events):
                self._observed_events.append(
                    {
                        "decision_id": decision_id,
                        "reason": reason,
                        "stage": stage,
                        "timestamp": ts,
                        "span_id": span_id,
                    }
                )
                self._last_event_at = max(self._last_event_at or ts, ts)
            return self._build_summary_unlocked()

    def record_confirmed_action(
        self,
        *,
        decision_id: str,
        action: WatchdogAction,
        reason: str,
        stage: str,
        timestamp: float | None = None,
        outcome: str | None = None,
    ) -> dict[str, Any]:
        ts = timestamp if timestamp is not None else time.time()
        with self._lock:
            if not any(x["decision_id"] == decision_id and x["action"] == action for x in self._confirmed_actions):
                self._confirmed_actions.append(
                    {
                        "decision_id": decision_id,
                        "action": action,
                        "reason": reason,
                        "stage": stage,
                        "timestamp": ts,
                    }
                )
                self._last_event_at = max(self._last_event_at or ts, ts)
            if action == "pause":
                self._paused = True
                self._pause_decision_id = decision_id
            if outcome:
                self._outcomes.append(
                    {"decision_id": decision_id, "outcome": outcome, "timestamp": ts}
                )
            return self._build_summary_unlocked()

    def record_outcome(
        self,
        *,
        decision_id: str,
        outcome: str,
        timestamp: float | None = None,
    ) -> dict[str, Any]:
        ts = timestamp if timestamp is not None else time.time()
        with self._lock:
            self._outcomes.append({"decision_id": decision_id, "outcome": outcome, "timestamp": ts})
            return self._build_summary_unlocked()

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return self._build_summary_unlocked()

    def _build_summary_unlocked(self) -> dict[str, Any]:
        highest_act: str | None = None
        primary_reason: str | None = None
        target_decision_id: str | None = None
        best_rank = -1
        best_ts = -1.0

        for act in self._confirmed_actions:
            r = _ACTION_RANK.get(act["action"], 0)
            ts = float(act["timestamp"])
            if r > best_rank or (r == best_rank and ts >= best_ts):
                best_rank = r
                best_ts = ts
                highest_act = str(act["action"])
                primary_reason = str(act["reason"])
                target_decision_id = str(act["decision_id"])

        if primary_reason is None and self._observed_events:
            # Pick highest-priority / latest observation when zero actions occurred
            best_obs = max(
                self._observed_events,
                key=lambda e: (_REASON_PRIORITY.get(str(e["reason"]), 0), float(e["timestamp"])),
            )
            primary_reason = str(best_obs["reason"])
            target_decision_id = str(best_obs["decision_id"])

        latest_outcome = (
            "waiting"
            if self._paused
            else (str(self._outcomes[-1]["outcome"]) if self._outcomes else None)
        )
        if self._pause_decision_id:
            target_decision_id = self._pause_decision_id

        return {
            "coverage": "full",
            "policy_version": self.policy_version,
            "worker_mode": self.worker_mode,
            "mode": self.main_effective_mode,
            "observed_count": len(self._observed_events),
            "action_count": len(self._confirmed_actions),
            "highest_action": highest_act,
            "primary_reason": primary_reason,
            "outcome": latest_outcome,
            "decision_id": target_decision_id,
            "paused": self._paused,
            "last_event_at": self._last_event_at,
        }


def aggregate_task_watchdog_summary(run_summaries: Sequence[Mapping[str, Any] | None]) -> dict[str, Any]:
    """Aggregate canonical per-run `watchdog_summary` objects into one task-level summary."""
    present = [
        s
        for s in run_summaries
        if isinstance(s, Mapping) and s.get("coverage") in ("full", "partial")
    ]
    if not present:
        return {
            "coverage": "unavailable",
            "observed_count": 0,
            "action_count": 0,
            "highest_action": None,
            "primary_reason": None,
            "outcome": None,
            "decision_id": None,
            "trace_id": None,
            "paused": False,
        }
    coverage = (
        "full"
        if len(present) == len(run_summaries) and all(s.get("coverage") == "full" for s in present)
        else "partial"
    )
    obs_total = sum(int(s.get("observed_count") or 0) for s in present)
    act_total = sum(int(s.get("action_count") or 0) for s in present)
    any_paused = any(bool(s.get("paused")) for s in present)

    best_rank = -1
    best_ts = -1.0
    highest_action: str | None = None
    primary_reason: str | None = None
    decision_id: str | None = None
    trace_id: str | None = None
    latest_outcome: str | None = None

    for s in present:
        act = s.get("highest_action")
        ts = float(s.get("last_event_at") or 0.0)
        if isinstance(act, str) and act in _ACTION_RANK:
            rk = _ACTION_RANK[act]
            if rk > best_rank or (rk == best_rank and ts >= best_ts):
                best_rank = rk
                best_ts = ts
                highest_action = act
                primary_reason = str(s["primary_reason"]) if s.get("primary_reason") else None
                decision_id = str(s["decision_id"]) if s.get("decision_id") else None
                trace_id = str(s["trace_id"]) if s.get("trace_id") else None
        elif best_rank < 0 and int(s.get("observed_count") or 0) > 0 and ts >= best_ts:
            best_ts = ts
            primary_reason = str(s["primary_reason"]) if s.get("primary_reason") else primary_reason
            decision_id = str(s["decision_id"]) if s.get("decision_id") else decision_id
            trace_id = str(s["trace_id"]) if s.get("trace_id") else trace_id
        if s.get("outcome"):
            latest_outcome = str(s["outcome"])

    return {
        "coverage": coverage,
        "observed_count": obs_total,
        "action_count": act_total,
        "highest_action": highest_action,
        "primary_reason": primary_reason,
        "outcome": latest_outcome,
        "decision_id": decision_id,
        "trace_id": trace_id,
        "paused": any_paused,
    }


def replay_watchdog_from_spans(
    spans: Sequence[Mapping[str, Any]],
    *,
    simulate_mode: WorkerWatchdogMode = "enforce",
) -> dict[str, Any]:
    """Deterministically replay V1 rules over canonical `trace_spans` metadata without payloads."""
    canonical = [s for s in spans if s.get("status") != "superseded"]
    if not canonical:
        return {
            "simulated": True,
            "rule_version": WATCHDOG_POLICY_VERSION,
            "simulate_mode": simulate_mode,
            "coverage": "unavailable",
            "findings": [],
            "first_divergence": None,
        }

    root = next(
        (s for s in canonical if s.get("operation") == "invoke_agent" and s.get("stage") == "run"),
        None,
    )
    root_attrs = dict(root.get("attributes") or {}) if root else {}
    has_wd_root = bool(root_attrs.get("agentos.watchdog.policy_version"))

    chats = sorted(
        (
            s
            for s in canonical
            if s.get("operation") == "chat"
            and str(s.get("stage") or "agent") not in ("router", "grader", "summarizer")
        ),
        key=lambda s: float(s.get("started_at") or 0.0),
    )
    if not chats:
        return {
            "simulated": True,
            "rule_version": WATCHDOG_POLICY_VERSION,
            "simulate_mode": simulate_mode,
            "coverage": "full" if has_wd_root else "unavailable",
            "findings": [],
            "first_divergence": None,
        }

    tools_by_parent: dict[str, list[Mapping[str, Any]]] = {}
    for s in canonical:
        if s.get("operation") == "execute_tool":
            pid = str(s.get("parent_span_id") or "")
            tools_by_parent.setdefault(pid, []).append(s)
    for bucket in tools_by_parent.values():
        bucket.sort(key=lambda s: (int((s.get("attributes") or {}).get("agentos.watchdog.call_order") or 0), float(s.get("started_at") or 0.0)))

    # Group chat spans by owning invocation (`parent_span_id` points to root or child `invoke_agent`)
    inv_reducers: dict[str, InvocationWatchdog] = {}
    coverage = "full" if has_wd_root else "partial"
    findings_out: list[dict[str, Any]] = []
    first_divergence: dict[str, Any] | None = None
    turn_counters: dict[str, int] = {}

    for chat_span in chats:
        c_id = str(chat_span.get("span_id") or "")
        inv_id = str(chat_span.get("parent_span_id") or "root")
        stage = str(chat_span.get("stage") or "agent")
        c_attrs = dict(chat_span.get("attributes") or {})
        in_tok_raw = c_attrs.get("gen_ai.usage.input_tokens")
        in_tok = int(in_tok_raw) if isinstance(in_tok_raw, int) else None

        if inv_id not in inv_reducers:
            inv_reducers[inv_id] = InvocationWatchdog(
                invocation_id=inv_id,
                stage=stage,
                effective_mode=simulate_mode,
                worker_mode=simulate_mode,
                is_child=stage.startswith("sub:"),
            )
        reducer = inv_reducers[inv_id]
        t_idx = turn_counters.get(inv_id, 0) + 1
        turn_counters[inv_id] = t_idx

        recorded_action = c_attrs.get("agentos.watchdog.delivered_action")
        child_tools = tools_by_parent.get(c_id, [])
        if not child_tools:
            dec = reducer.evaluate_settled_turn(
                TurnFact(
                    turn_index=t_idx,
                    chat_span_id=c_id,
                    input_tokens=in_tok,
                    operations=(),
                    is_final_answer=(chat_span.get("status") == "ok"),
                )
            )
            continue

        ops: list[OperationFact] = []
        incomplete_turn = False
        for idx_op, t_span in enumerate(child_tools):
            t_attrs = dict(t_span.get("attributes") or {})
            t_name = str(t_attrs.get("gen_ai.tool.name") or t_span.get("name") or "tool")
            tgt_lbl = t_attrs.get("agentos.watchdog.target_label")
            out_lbl = t_attrs.get("agentos.watchdog.outcome_label")
            avail_flag = t_attrs.get("agentos.watchdog.scope_available")
            unavail_root = (
                str(t_attrs["agentos.watchdog.unavailable_root"])
                if t_attrs.get("agentos.watchdog.unavailable_root")
                else None
            )

            # Empty-result flags alone cannot prove an unavailable virtual scope!
            if avail_flag is False and unavail_root:
                findings_Entry = {
                    "turn_index": t_idx,
                    "stage": stage,
                    "reason": "scope_unavailable",
                    "proposed_action": "path_correction" if simulate_mode != "observe" else "observe",
                    "evidence_span_ids": [str(t_span.get("span_id") or "")],
                    "conditional": first_divergence is not None,
                }
                if not any(
                    f["reason"] == "scope_unavailable" and f.get("root") == unavail_root
                    for f in findings_out
                ):
                    findings_Entry["root"] = unavail_root
                    findings_out.append(findings_Entry)
                    rec_tool_act = t_attrs.get("agentos.watchdog.action")
                    if first_divergence is None and simulate_mode != "observe" and rec_tool_act != "path_correction":
                        first_divergence = {
                            "turn_index": t_idx,
                            "span_id": str(t_span.get("span_id") or ""),
                            "reason": "scope_unavailable",
                            "would_apply": "path_correction",
                            "recorded_action": rec_tool_act,
                        }

            if not isinstance(tgt_lbl, str) or not isinstance(out_lbl, str):
                coverage = "partial"
                # Rebuild legacy check ONLY when structured VFS path/pattern or error_code suffices
                vfs_path = t_attrs.get("agentos.vfs.path")
                err_code = t_span.get("error_code")
                if isinstance(vfs_path, str):
                    pat = str(t_attrs.get("agentos.vfs.pattern") or t_attrs.get("agentos.vfs.glob") or "")
                    off = t_attrs.get("agentos.vfs.offset")
                    lim = t_attrs.get("agentos.vfs.limit")
                    tgt_lbl = f"legacy:{t_name}:{_normalize_vpath(vfs_path)}:{pat}:{off}:{lim}"
                    if t_span.get("status") == "error" or err_code:
                        out_lbl = f"legacy_err:{err_code or 'error'}"
                    elif t_attrs.get("agentos.vfs.empty_result") is True:
                        out_lbl = "legacy_ok:empty"
                    else:
                        incomplete_turn = True
                        tgt_lbl = f"unknown_t_{c_id}_{idx_op}"
                        out_lbl = f"unknown_o_{c_id}_{idx_op}"
                else:
                    incomplete_turn = True
                    tgt_lbl = f"unknown_t_{c_id}_{idx_op}"
                    out_lbl = f"unknown_o_{c_id}_{idx_op}"

            ops.append(
                OperationFact(
                    tool_name=t_name,
                    status="error" if t_span.get("status") == "error" else "ok",
                    error_class=str(t_span.get("error_code") or "") or None,
                    span_id=str(t_span.get("span_id") or ""),
                    target_label=tgt_lbl,
                    outcome_label=out_lbl,
                    scope_unavailable_root=unavail_root if avail_flag is False else None,
                    immutable_read=bool(t_attrs.get("agentos.watchdog.immutable_read", True)),
                    is_polling_or_transient=bool(t_attrs.get("agentos.watchdog.polling", False)),
                    is_todo=(t_name == "write_todos"),
                    is_delegation=(t_name == "task"),
                    is_file_mutation=(t_name in {"write_file", "edit_file", "delete"}),
                )
            )

        dec = reducer.evaluate_settled_turn(
            TurnFact(
                turn_index=t_idx,
                chat_span_id=c_id,
                input_tokens=in_tok,
                operations=tuple(ops),
                incomplete_provenance=incomplete_turn,
            )
        )
        if dec is not None and dec.disposition in ("observed", "pending_action"):
            sim_act = dec.pending_action or dec.proposed_action or "observe"
            is_cond = first_divergence is not None
            findings_out.append(
                {
                    "turn_index": t_idx,
                    "stage": stage,
                    "reason": dec.primary_reason,
                    "reasons": list(dec.reasons),
                    "observed_value": dec.observed_value,
                    "threshold": dec.threshold,
                    "proposed_action": sim_act,
                    "evidence_span_ids": list(dec.evidence_span_ids),
                    "conditional": is_cond,
                }
            )
            if dec.pending_action in ("nudge", "wrap_up"):
                reducer.confirm_action_dispatched(dec.decision_id)
            if first_divergence is None and dec.pending_action and recorded_action != dec.pending_action:
                first_divergence = {
                    "turn_index": t_idx,
                    "span_id": c_id,
                    "reason": dec.primary_reason,
                    "would_apply": dec.pending_action,
                    "recorded_action": recorded_action,
                }

    return {
        "simulated": True,
        "rule_version": WATCHDOG_POLICY_VERSION,
        "simulate_mode": simulate_mode,
        "coverage": coverage,
        "findings": findings_out,
        "first_divergence": first_divergence,
    }


class FakeMonotonicClock:
    """Deterministic fake monotonic clock for below/at/above 180s slow-call unit tests."""

    def __init__(self, *, initial: float = 0.0) -> None:
        self._now = float(initial)
        self._waiters: list[tuple[float, asyncio.Event]] = []

    def now(self) -> float:
        return self._now

    async def sleep_until(self, target: float) -> None:
        if target <= self._now:
            return
        ev = asyncio.Event()
        self._waiters.append((target, ev))
        await ev.wait()

    async def sleep(self, seconds: float) -> None:
        await self.sleep_until(self._now + max(0.0, float(seconds)))

    async def advance(self, seconds: float) -> None:
        import asyncio

        self._now += max(0.0, float(seconds))
        due = [ev for fire_at, ev in self._waiters if fire_at <= self._now]
        self._waiters = [(fire_at, ev) for fire_at, ev in self._waiters if fire_at > self._now]
        for ev in due:
            ev.set()
        # Yield to let woken monitor tasks run deterministically before returning
        await asyncio.sleep(0)
        await asyncio.sleep(0)


class InFlightSlowCallMonitor:
    """Cancellable single-shot diagnostic timer for an in-flight provider stream or tool dispatch."""

    def __init__(
        self,
        *,
        threshold_seconds: float = SLOW_CALL_THRESHOLD_SECONDS,
        on_slow: Callable[[float], Awaitable[None]],
        clock: FakeMonotonicClock | None = None,
    ) -> None:
        self.threshold_seconds = max(0.001, float(threshold_seconds))
        self._on_slow = on_slow
        self._clock = clock
        self._started_at = clock.now() if clock is not None else time.monotonic()
        self._task: asyncio.Task[None] | None = None
        self.triggered = False

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        import asyncio

        if self._task is not None:
            return
        self._started_at = self._clock.now() if self._clock is not None else time.monotonic()
        loop = asyncio.get_running_loop()
        self._task = loop.create_task(self._watch())

    async def _watch(self) -> None:
        if self._clock is not None:
            await self._clock.sleep_until(self._started_at + self.threshold_seconds)
            elapsed = self._clock.now() - self._started_at
        else:
            await asyncio.sleep(self.threshold_seconds)
            elapsed = time.monotonic() - self._started_at
        if not self.triggered:
            self.triggered = True
            await self._on_slow(elapsed)

    async def aclose(self) -> None:
        import asyncio

        task = self._task
        self._task = None
        if task is not None:
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task
