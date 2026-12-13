"""Account for saved evidence and bound collection within one leased run."""

import asyncio
import json
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from itertools import groupby
from typing import Any, cast

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
    ModelRetryMiddleware,
)
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.runtime import Runtime
from langgraph.types import Command

from . import batch_budget
from .context_budget import remaining_notice
from .deep_model import BusinessToolError, RejectedToolBatch, reserved_summary, retry_status
from .evidence_text import MAX_CITATION_CHARS, MAX_CITATION_LINES, source_segments
from .execution_log import record
from .model_history import platform_status
from .run_guards import TurnPatterns, digest, immutable_window, signature, source_snapshot
from .store import Row, Store, mcp_execution_member
from .tool_batch import dispatch_step

INPUT_LIMIT = batch_budget.DEFAULT_INPUT
TURN_LIMIT = batch_budget.DEFAULT_TURNS
COLLECTION_SECONDS = 1800.0
FINALIZATION_SECONDS = 600.0
TOOL_LIMIT = 64
SUBAGENT_BUDGET_FRACTION = 0.8
PREFIX = "/large_tool_results/"
WORKING_NOTES_PATH = "/working_notes.md"
WORKING_NOTES_LIMIT = 12000
_LOCAL_READERS = frozenset(
    {"ls", "read_file", "glob", "grep", "read_child_evidence", "read_shared_evidence", "query_saved_result"}
)
_FRAMEWORK_READONLY = _LOCAL_READERS | {"read_skill"}


def failure_limit(db: sqlite3.Connection, run: Row, code: str) -> Row | None:
    """Project a limit from this run's receipts, including on lease recovery."""
    def latest(kind: str) -> Row:
        row = db.execute(
            "SELECT data,created FROM run_events WHERE run=? AND kind=? ORDER BY seq DESC LIMIT 1",
            (run["id"], kind),
        ).fetchone()
        return {**json.loads(row[0]), "_created": row[1]} if row else {}

    kinds = {
        "run_turn_limit": "turns", "step_limit": "steps",
        "review_input_budget": "input", "batch_input_budget": "shared_input",
        "model_context_exhausted": "context", "model_output_truncated": "output",
        "model_first_data_timeout": "first_output", "model_stream_stalled": "stall",
        "collection_deadline": "time", "run_deadline": "time",
    }
    stop = latest("review_synthesis")
    trigger = stop.get("reason")
    reason = code if code in kinds else trigger
    if reason not in kinds:
        return None
    kind = kinds[reason]
    detail: Row = {"stage": "summary" if stop else "collection", "kind": kind}
    if trigger in kinds or trigger in ("review_no_progress", "repeated_signature", "tool_cycle"):
        detail["trigger"] = trigger
    limits = run.get("harness_limits") or {}
    if kind == "turns":
        detail["limit"] = stop.get("turn_limit") or limits.get("turn_limit") or TURN_LIMIT
        detail["used"] = stop.get("model_turns")
        if detail["used"] is None:
            detail["used"] = db.execute(
                "SELECT COUNT(*) FROM run_events WHERE run=? AND kind='model_request'",
                (run["id"],),
            ).fetchone()[0]
    elif kind in ("input", "shared_input"):
        denial = latest(reason)
        source = denial if reason == code else stop
        detail.update(used=source.get("input_tokens"), limit=source.get("input_limit"),
                      estimated_input=denial.get("estimated_input"))
    elif kind == "context":
        detail["limit"] = latest("history_limit").get("context_window")
    elif kind == "output":
        detail["used"] = latest("model_response").get("output")
    elif kind in ("first_output", "stall"):
        request = latest("model_request")
        detail["limit"] = request.get(f"{kind}_seconds")
        detail["estimated_input"] = request.get("estimated_input")
    elif kind == "time":
        started = db.execute(
            "SELECT MIN(created) FROM run_events WHERE run=? AND kind='started'", (run["id"],)
        ).fetchone()[0]
        collection = limits.get("collection_seconds") or COLLECTION_SECONDS
        final = limits.get("finalization_seconds") or FINALIZATION_SECONDS
        if reason == "collection_deadline":
            detail.update(limit=collection, used=stop.get("_created", time.time()) - started)
        elif stop:
            elapsed = stop["_created"] - started
            detail.update(limit=min(final, collection + final - elapsed),
                          used=time.time() - stop["_created"])
        else:
            detail.update(limit=collection + final, used=time.time() - started)
    # Never forward arbitrary event fields or provider values.
    for key in ("used", "limit", "estimated_input"):
        value = detail.pop(key, None)
        if type(value) in (int, float) and 0 <= value < float("inf"):
            detail[key] = int(value)
    return detail


def intervals(lines: set[int]) -> list[list[int]]:
    """Sorted half-open intervals of one-based display line numbers."""
    groups = groupby(enumerate(sorted(lines)), key=lambda pair: pair[1] - pair[0])
    result = []
    for _, group in groups:
        values = [line for _, line in group]
        result.append([values[0], values[-1] + 1])
    return result


def delivered_window(text: str) -> range:
    """Take the framework's read header after any notices, before verbatim file data."""
    for header in text.splitlines():
        if header.startswith("[") and header.endswith("]"):
            continue
        span = re.match(r"^(?:@@ )?lines (\d+)-(\d+) of (\d+)\b", header)
        if span and "truncated mid-line" not in header:
            lo, hi, total = map(int, span.groups())
            if 1 <= lo <= hi <= total:
                return range(lo, hi + 1)
        break
    return range(0)


def _saved_source(
    path: str, files: Row, item_views: dict[str, tuple[str, int]]
) -> tuple[str, int]:
    """Item files expose a slice of the root, not an independent source."""
    if path.startswith(PREFIX + "items/") and path not in item_views:
        name = path.removeprefix(PREFIX + "items/").partition("/")[0]
        manifest = files.get(f"{PREFIX}manifest/{name}.json", {}).get("content")
        if isinstance(manifest, str):
            for entry in json.loads(manifest)["items"]:
                if "source_offset" in entry and entry["path"].startswith(PREFIX + "items/"):
                    item_views[entry["path"]] = (PREFIX + name, entry["source_offset"])
    return item_views.get(path, (path, 0))


def _reference(source: sqlite3.Row, window: range | None) -> str | None:
    """Offer one bounded excerpt within a real, contiguous source segment."""
    widest, reference = 0, None
    for start, text in source_segments(source["result"], mcp=bool(source["server"])):
        if not start or (window and start >= window.stop):
            continue
        first = max(start, window.start) if window else start
        stop = first + MAX_CITATION_LINES
        if window:
            stop = min(stop, window.stop)
        # The verifier counts physical newlines, not Unicode display separators.
        lines = text.split("\n")[first - start : stop - start]
        used, last = 0, None
        for number, line in enumerate(lines, first):
            used += len(line) + int(number > first)
            if used > MAX_CITATION_CHARS:
                break
            if line.strip():
                last = number
        # A structured page can start with a one-line identifier before its body.
        if last and last - first + 1 > widest:
            widest = last - first + 1
            reference = f"[R{source['seq']}:L{first}-L{last}]"
            if not window or widest == MAX_CITATION_LINES:
                break
    return reference


class EvidenceHarness(AgentMiddleware[Any, Any, Any]):
    def __init__(
        self,
        store: Store,
        run: Row,
        servers: set[str],
        readonly_plugins: set[str] | None = None,
        *,
        subagent: bool = False,
    ):
        self.store = store
        self.run = run
        self.servers = sorted(servers)
        self.readonly_plugins = readonly_plugins or set()
        self.subagent = subagent
        limits = {k: v for k, v in (run.get("harness_limits") or {}).items() if v is not None}
        self.input_limit = int(limits.get("input_limit", INPUT_LIMIT))
        self.turn_limit = int(limits.get("turn_limit", TURN_LIMIT))
        self.sub_turn_limit = min(12, max(4, self.turn_limit // 3))
        self.sub_turns = 0
        self.collection_seconds = float(limits.get("collection_seconds", COLLECTION_SECONDS))
        self.finalization_seconds = float(limits.get("finalization_seconds", FINALIZATION_SECONDS))
        self.tool_limit = int(limits.get("tool_call_limit", TOOL_LIMIT))
        self.tool_limits = limits.get("tool_call_limits", {})
        self.collection_deadline = float("inf")
        self.patterns = TurnPatterns()
        self.headers: dict[str, int] = {}
        self.warned: set[str] = set()
        self.limit_tools: set[str] = set()
        self.finish_note = ""
        self.gaps: list[str] = []
        self.scope = ""
        self.aliases: dict[str, str] = {}
        self.coverage: dict[str, set[int]] = {}
        self.matches: set[str] = set()
        self.streak = 0
        self.last_references: list[str] = []
        self.turns: set[str] = set()
        self.receipt_hints: dict[str, str] = {}

    def for_subagent(self) -> "EvidenceHarness":
        child = EvidenceHarness(
            self.store, self.run, set(self.servers), set(self.readonly_plugins), subagent=True
        )
        child.collection_deadline = self.collection_deadline
        return child

    async def abefore_agent(self, state: Any, runtime: Runtime[Any]) -> Row | None:
        # Native todos are omitted from graph inputs. Only reset a prior root
        # plan on a new turn, never when resuming a clarification or delegation.
        if (not self.subagent and self.run.get("native_harness") and self.run.get("checkpoint_ref")
                and not self.run.get("interrupt_id") and state.get("todos")):
            return {"todos": []}
        return None

    def restore(self, *, verifying: bool = False) -> bool:
        """Return false if the previous lease already reserved its final model call."""
        with self.store.connection() as db:
            reserved = db.execute(
                "SELECT 1 FROM run_events WHERE run=? AND kind='review_synthesis'",
                (self.run["id"],),
            ).fetchone()
            started = db.execute(
                "SELECT MIN(created) FROM run_events WHERE run=? AND kind='started'",
                (self.run["id"],),
            ).fetchone()[0]
            self.collection_deadline = (started or time.time()) + self.collection_seconds
            for kind, data in db.execute(
                "SELECT kind,data FROM run_events WHERE run=? AND kind IN "
                "('budget_warning','tool_limit')",
                (self.run["id"],),
            ):
                payload = json.loads(data)
                if kind == "budget_warning":
                    self.warned.update(payload["remaining"])
                else:
                    self.limit_tools.add(payload["tool"])
        if reserved and not verifying:
            self.store.trace(
                self.run, "review_summary_failed", {"error": "review_summary_interrupted"}
            )
            self.store.finish(self.run, "failed", "review_summary_interrupted")
            return False
        return True

    def acting_scope(self, db: sqlite3.Connection) -> str:
        member = mcp_execution_member(self.run)
        revisions = dict(
            db.execute("SELECT server,revision FROM mcp_credentials WHERE member=?", (member,))
        )
        parts: list[object] = [
            self.run["id"],
            member,
            [(server, revisions.get(server)) for server in self.servers],
        ]
        if self.subagent:
            parts.extend(["subagent", dispatch_step() or "task"])
        return json.dumps(parts)

    def _remember_references(
        self, message: AIMessage, results: list[ToolMessage], files: Row
    ) -> None:
        """Only use accepted, scoped tool receipts. Never infer identity from a path."""
        outputs = {}
        for result in results:
            call_id = result.tool_call_id
            self.receipt_hints.pop(call_id, None)
            if (
                result.status == "success"
                and (result.name == "read_file" or result.name in self.readonly_plugins)
                and not result.additional_kwargs.get("evidence_path")  # A preview or manifest.
                and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", call_id)
            ):
                outputs[call_id] = result
        if not outputs:
            return
        items: dict[str, tuple[str, int]] = {}
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT c.call_id, c.framework,
                          CASE WHEN c.framework THEN json_extract(c.args, '$.path') END AS path,
                          s.seq, s.name, s.result, t.server
                   FROM tool_calls c JOIN tool_calls s ON s.run=c.run AND s.seq=CASE
                     WHEN c.framework THEN json_extract(c.args, '$.source_receipt') ELSE c.seq END
                   LEFT JOIN mcp_tools t ON t.id=s.name
                   WHERE c.run=? AND c.model_turn=? AND c.status='completed'
                     AND (NOT c.framework OR c.name='read_file')
                     AND c.call_id IN (SELECT value FROM json_each(?))
                     AND s.status='completed' AND NOT s.framework
                     AND s.model_turn IN (SELECT value FROM json_each(?))
                   ORDER BY c.seq""",
                (
                    self.run["id"], message.id,
                    json.dumps(list(outputs)), json.dumps(list(self.turns)),
                ),
            )
            for row in rows:
                call_id = row["call_id"]
                if row["name"] not in self.readonly_plugins:
                    continue
                window = None
                if row["framework"]:
                    path = row["path"]
                    if not isinstance(path, str) or not path.startswith(PREFIX) or path not in files:
                        continue
                    root, offset = _saved_source(path, files, items)
                    span = delivered_window(outputs[call_id].text)
                    if not span or "/" in root.removeprefix(PREFIX):
                        continue
                    window = range(span.start + offset, span.stop + offset)
                if reference := _reference(row, window):
                    self.receipt_hints[call_id] = reference
                    if len(self.receipt_hints) > 8:
                        self.receipt_hints.pop(next(iter(self.receipt_hints)))

    def observe(
        self, message: AIMessage | None, results: list[ToolMessage], files: Row
    ) -> tuple[str, bool]:
        with self.store.connection(True) as db:
            if not self.store._holds_lease(db, self.run):
                raise BusinessToolError("superseded")
            scope = self.acting_scope(db)
            if scope != self.scope:
                self.aliases.clear()
                self.coverage.clear()
                self.turns.clear()
                self.receipt_hints.clear()
                self.headers.clear()
                self.patterns = TurnPatterns()
                self.last_references.clear()
                self.matches.clear()
                self.streak = 0
                self.scope = scope
                if not self.subagent:
                    for kind, payload in db.execute(
                        "SELECT kind,data FROM run_events WHERE run=? AND kind IN ('review_coverage','tool_turn') ORDER BY seq",
                        (self.run["id"],),
                    ):
                        event = json.loads(payload)
                        if event["scope"] == scope:
                            if kind == "review_coverage":
                                self.apply(event)
                            else:
                                self.turns.add(event["turn"])
                                self.patterns.apply(event)
            if (
                message
                and message.id
                and message.id not in self.turns
                and db.execute(
                    "SELECT 1 FROM model_calls WHERE run=? AND id=?", (self.run["id"], message.id)
                ).fetchone()
            ):
                if db.execute(
                    "SELECT 1 FROM run_events WHERE run=? AND kind='tool_turn' AND json_extract(data,'$.turn')=?",
                    (self.run["id"], message.id),
                ).fetchone():
                    return "", False
                if {c["id"] for c in message.tool_calls} != {r.tool_call_id for r in results}:
                    return "", False
                if db.execute(
                    "SELECT 1 FROM run_events WHERE run=? AND kind='tool_dispatch' "
                    "AND json_extract(data,'$.turn')=? AND json_extract(data,'$.scope')<>?",
                    (self.run["id"], message.id, scope),
                ).fetchone():
                    return "", False
                event = self.batch(message, results, files, db)
                advanced = bool(event and event["streak"] == 0)
                turn = self.patterns.record(message, results, advanced, files) | {"scope": scope}
                self.turns.add(message.id)
                self.patterns.apply(turn)
                record(db, self.run["id"], "tool_turn", turn)
                if self.patterns.cycle:
                    record(db, self.run["id"], "tool_cycle", {"sequence": self.patterns.cycle})
                for sig, outcome in self.patterns.last.items():
                    if outcome["repeats"] == 2:
                        record(
                            db, self.run["id"], "tool_repeat", {"signature": sig, "tier": "observe"}
                        )
                if event:
                    self.apply(event)
                    record(db, self.run["id"], "review_coverage", event)
        if (
            self.run.get("native_harness") and not self.subagent and message
            and message.id in self.turns and results
        ):
            self._remember_references(message, results, files)
        # Give one current handle per source and bound the model-facing index.
        handles = {source: path for path, source in self.aliases.items()
                   if not path.startswith(PREFIX + "items/")}
        overview = []
        if self.receipt_hints:
            refs = ", ".join(f"{key} {ref}" for key, ref in self.receipt_hints.items())
            overview.append(
                "When the format permits, prefer a precise receipt citation beside each "
                "material claim. Narrow the one-based root lines to the supporting passage. "
                f"Citations are optional. Preserve strict formats. Available receipt ranges by call ID: {refs}"
            )
        self.gaps.clear()
        recent = set(list(handles)[-12:])
        earlier_unread = 0
        for key, handle in handles.items():
            seen = self.coverage.get(key, set())
            content = files.get(handle, {}).get("content", "")
            if not isinstance(content, str):
                continue
            header = self.headers.get(handle, 0)
            total = max(0, len(content.splitlines()) - header)
            missing = next((line for line in range(1, total + 1) if line not in seen), None)
            if missing is not None:
                self.gaps.append(f"{handle} offset={missing - 1 + header}")
                if key not in recent:
                    earlier_unread += 1
            if key in recent:
                shown = ", ".join(f"{lo}-{hi - 1}" for lo, hi in intervals(seen)[-8:])
                next_page = f"next offset={missing - 1 + header}" if missing else "complete"
                overview.append(
                    f"{handle}: {total} lines; delivered {shown or 'none'}; {next_page}"
                )
        if earlier_unread:
            overview.append(f"Earlier saved results with unread lines: {earlier_unread}")
        if self.streak == 2:
            refs = ", ".join(self.last_references)
            overview.append(
                f"Two turns produced no new evidence. Repeated references: {refs}. "
                "Read an outstanding window or summarize the evidence already available."
            )
        # The native reviewer decides whether a reread resolved an open question.
        # A normal answer must remain eligible for rubric feedback and correction.
        legacy_stop = not self.run.get("native_harness") and self.streak >= 3
        return "\n".join(overview), legacy_stop or bool(self.patterns.cycle)

    def collection_usage(self, db: sqlite3.Connection) -> tuple[int, int]:
        """Use the same receipt and reservation totals for guidance and stopping."""
        used, turns = db.execute(
            "SELECT COALESCE(SUM(input),0), COUNT(*) FROM model_calls WHERE run=?", (self.run["id"],)
        ).fetchone()
        if self.run.get("native_harness"):
            used = batch_budget.used_for_run(db, self.run)
        return used, turns

    def reserve_summary(
        self, stalled: bool = False, repeated: bool = False, *, denied: bool = False
    ) -> Row:
        run = self.run["id"]
        with self.store.connection(True) as db:
            if not self.store._holds_lease(db, self.run):
                raise BusinessToolError("superseded")
            if not self.subagent and db.execute(
                "SELECT 1 FROM run_events WHERE run=? AND kind='review_synthesis'", (run,)
            ).fetchone():
                raise BusinessToolError("review_summary_interrupted")
            total, turns = self.collection_usage(db)
            cap = self.input_limit
            if self.run.get("budget_batch") and (
                (spent := batch_budget.used(db, self.run)) >= batch_budget.ceiling(self.run) or denied
            ):
                reason = "batch_input_budget"
                total, cap = spent, batch_budget.ceiling(self.run)
            elif total >= self.input_limit:
                reason = "review_input_budget"
            elif turns >= self.turn_limit:
                reason = "run_turn_limit"
            elif self.subagent and self.sub_turns > self.sub_turn_limit:
                reason = "subagent_turn_limit"
            elif time.time() >= self.collection_deadline:
                reason = "collection_deadline"
            elif repeated and self.acting_scope(db) == self.scope:
                reason = "repeated_signature"
            elif self.patterns.cycle:
                reason = "tool_cycle"
            elif stalled:
                reason = "review_no_progress"
            else:
                return {}
            data = {
                "model_turns": turns,
                "turn_limit": self.turn_limit,
                "reason": reason,
                "input_tokens": total,
                "input_limit": cap,
                "streak": self.streak,
            }
            record(db, run, "subagent_synthesis" if self.subagent else "review_synthesis", data)
            return data

    def apply(self, event: Row) -> None:
        self.turns.add(event["turn"])
        self.aliases.update(event["aliases"])
        self.headers.update(event.get("headers", {}))
        self.matches.update(event.get("matches", []))
        for key, spans in event["ranges"].items():
            seen = self.coverage.setdefault(key, set())
            for lo, hi in spans:
                seen.update(range(lo, hi))
        self.streak = event["streak"]
        self.last_references = event.get("references", [])

    def batch(
        self, message: AIMessage, results: list[ToolMessage], files: Row, db: sqlite3.Connection
    ) -> Row:
        calls = {c["id"]: c for c in message.tool_calls}
        if set(calls) != {m.tool_call_id for m in results}:
            return {}
        aliases: dict[str, str] = {}
        delivered: dict[str, set[int]] = {}
        known = set(self.aliases.values())
        headers: dict[str, int] = {}

        item_views: dict[str, tuple[str, int]] = {}

        def source(path: str) -> tuple[str, int]:
            return _saved_source(path, files, item_views)

        def add(path: str, positions: range) -> None:
            path, offset = source(path)
            positions = range(positions.start + offset, positions.stop + offset)
            key = aliases.get(path) or self.aliases.get(path) or path
            header = headers.get(path, self.headers.get(path, 0))
            delivered.setdefault(key, set()).update(n - header for n in positions if n > header)

        matches: set[str] = set()
        references: set[str] = set()
        evidence = False
        for result in results:
            call = calls[result.tool_call_id]
            name, args = call["name"], call["args"]
            text = result.text
            path = args.get("file_path") or args.get("path") or "/"
            handle = result.additional_kwargs.get("evidence_path")
            if isinstance(handle, str) and handle in files:
                evidence = True
                content = files[handle]["content"]
                if not isinstance(content, str) or result.status == "error":
                    continue
                key, headers[handle] = source_snapshot(
                    db, self.run, str(message.id), call, handle, content
                )
                aliases[handle] = key
                if text == content:
                    add(handle, range(1, len(content.splitlines()) + 1))
                elif text.startswith("Saved evidence:") and not result.additional_kwargs.get("manifest_preview"):
                    add(handle, range(1, text.partition("\n")[2].count("\n") + 1))
                continue
            if name == "query_saved_result":
                evidence = True
                references.add(str(path))
                if result.status != "error" and text.strip():
                    matches.add(f"query:{path}:{digest(text)}")
                continue
            if name not in ("read_file", "grep") or not isinstance(path, str):
                continue
            if (
                name == "read_file"
                and path.startswith("/run_history/")
                and result.status != "error"
                and text.strip()
                and text != "Transcript turn unavailable."
            ):
                raw_offset = args.get("offset", 0)
                start = max(0, raw_offset if isinstance(raw_offset, int) else 0) + 1
                add(path, range(start, start + len(text.splitlines())))
                continue
            # A new run can open a saved handle already present in its thread checkpoint.
            # Start its coverage here; no earlier run's intervals are imported.
            if path.startswith(PREFIX) and path in files and path not in self.aliases:
                root, _ = source(path)
                aliases[root] = self.aliases.get(root, root)
                aliases[path] = aliases[root]
            if (
                path not in self.aliases
                and path not in aliases
                and not (
                    self.aliases and name == "grep" and path.rstrip("/.") == "/large_tool_results"
                )
            ):
                continue
            evidence = True
            references.add(path)
            if result.status == "error":
                continue
            if name == "read_file":
                # The backend reports the delivered (clipped) window in its header.
                add(path, delivered_window(text))
            elif args.get("output_mode") == "content":
                current = None
                for line in text.splitlines():
                    if line.startswith(PREFIX) and line.endswith(":"):
                        # A grep hit can be the first access to an item view.
                        # Credit its root coordinates exactly once, as read_file does.
                        target = line[:-1]
                        origin, _ = source(target)
                        current = target if origin in self.aliases or origin in aliases else None
                    elif current and (match := re.match(r"^\s+(\d+)[:-] ", line)):
                        add(current, range(int(match[1]), int(match[1]) + 1))
            else:
                for row in text.splitlines():
                    match_path = (
                        row.rsplit(": ", 1)[0] if args.get("output_mode") == "count" else row
                    )
                    if match_path in self.aliases:
                        matches.add(self.aliases[match_path])
        if not evidence and not delivered:
            return {}
        new = {key: lines - self.coverage.get(key, set()) for key, lines in delivered.items()}
        count = sum(map(len, new.values()))
        new_matches = matches - self.matches
        if not evidence and not count:
            return {}
        advanced = count or set(aliases.values()) - known or new_matches
        return {
            "scope": self.scope,
            "turn": message.id,
            "aliases": aliases,
            "headers": headers,
            "ranges": {k: intervals(v) for k, v in new.items() if v},
            "matches": sorted(new_matches),
            "receipts": len(results),
            "references": sorted(references)[:12],
            "new_lines": count,
            "streak": 0 if advanced else (self.streak + 1 if evidence else self.streak),
        }

    def format_gaps(self, limit: int = 12) -> str:
        unique = list(dict.fromkeys(self.gaps))
        if len(unique) <= limit:
            return ", ".join(unique)
        extra = len(unique) - limit
        suffix = f" (+{extra} 处未列出)" if self.run.get("locale") == "zh-CN" else f" (+{extra} more)"
        return ", ".join(unique[:limit]) + suffix

    @property
    def stop_note(self) -> str:
        parts = [self.finish_note] if self.finish_note else []
        if self.limit_tools:
            label = (
                "工具调用已达到上限"
                if self.run["locale"] == "zh-CN"
                else "Tool dispatch limit reached"
            )
            parts.append(label + ": " + ", ".join(sorted(self.limit_tools)))
        return "\n".join(parts)

    def budget_status(
        self, *, finalizing: bool = False, decision_warnings: set[str] | None = None
    ) -> tuple[str, str]:
        """Return the transient status and any first crossing of a soft limit."""
        with self.store.connection(True) as db:
            if not self.store._holds_lease(db, self.run):
                raise BusinessToolError("superseded")
            used, turns = self.collection_usage(db)
            native = self.run.get("native_harness")
            rem_turns = max(0, self.turn_limit - turns)
            pct = min(100, int((used * 100) / self.input_limit)) if self.input_limit else 0
            status = (
                f"[Budget: turn {turns}/{self.turn_limit} ({rem_turns} left) | "
                f"input {used:,}/{self.input_limit:,} ({pct}%)]"
            )
            remaining = {}
            shared = None
            if self.run.get("budget_batch"):
                spent = batch_budget.used(db, self.run)
                cap = batch_budget.ceiling(self.run, final=finalizing)
                status += f" [Delegation input including reservations: {spent:,}/{cap:,}]"
                shared = max(0, cap - spent)
                if native and shared <= cap // 5:
                    remaining["shared_input_tokens"] = shared
            seconds = self.collection_deadline - time.time()
            if native:
                steps = rem_turns
                if self.subagent:
                    steps = min(steps, self.sub_turn_limit - self.sub_turns + 1)
                status += "\n" + remaining_notice(
                    stage="final summary" if finalizing else "collection",
                    steps=1 if finalizing else steps,
                    input_tokens=self.input_limit - used,
                    seconds=(self.finalization_seconds + min(0.0, seconds)
                             if finalizing else min(self.collection_seconds, seconds)),
                    shared_tokens=shared,
                )
                if finalizing:
                    return status, ""
            if turns and self.turn_limit - turns <= max(1, self.turn_limit // 5):
                remaining["turns"] = self.turn_limit - turns
            if used and self.input_limit - used <= self.input_limit // 5:
                remaining["input_tokens"] = max(0, self.input_limit - used)
            if seconds <= self.collection_seconds / 5:
                remaining["seconds"] = max(0, int(seconds))
            new = {k: v for k, v in remaining.items() if k not in self.warned}
            if new:
                self.warned.update(new)
                record(db, self.run["id"], "budget_warning", {"remaining": new})
        if decision_warnings is not None:
            # Retry the warning with current amounts, without recording the crossing twice.
            decision_warnings.update(new)
            new = {k: v for k, v in remaining.items() if k in decision_warnings}
        warn = ""
        if new:
            warn = (
                "Remaining collection budget: "
                + json.dumps(new)
                + ". Wrap up evidence collection in 1-2 focused turns, avoid starting new subagents, "
                "and list anything unverified explicitly rather than guessing."
            )
        return status, warn

    def warning(self) -> str:
        _, warn = self.budget_status()
        return warn

    def dispatch_decision(self, request: ToolCallRequest) -> str:
        call = request.tool_call
        name = call["name"]
        with self.store.connection(True) as db:
            if not self.store._holds_lease(db, self.run):
                raise BusinessToolError("superseded")
            if time.time() >= self.collection_deadline:
                return "Collection deadline reached."
            if name == "task":
                if self.subagent:
                    record(
                        db,
                        self.run["id"],
                        "subagent_blocked",
                        {"tool": name, "reason": "nested_subagent", "scope": self.acting_scope(db)},
                    )
                    return (
                        "Nested subagent delegation is not allowed; complete this subtask "
                        "directly and return your findings."
                    )
                used, turns = db.execute(
                    "SELECT COALESCE(SUM(input),0), COUNT(*) FROM model_calls WHERE run=?",
                    (self.run["id"],),
                ).fetchone()
                elapsed = self.collection_seconds - (self.collection_deadline - time.time())
                if (
                    used >= int(self.input_limit * SUBAGENT_BUDGET_FRACTION)
                    or turns >= max(1, int(self.turn_limit * SUBAGENT_BUDGET_FRACTION))
                    or elapsed >= self.collection_seconds * SUBAGENT_BUDGET_FRACTION
                ):
                    record(
                        db,
                        self.run["id"],
                        "subagent_blocked",
                        {
                            "tool": name,
                            "reason": "late_budget",
                            "input_tokens": used,
                            "input_limit": self.input_limit,
                            "model_turns": turns,
                            "turn_limit": self.turn_limit,
                        },
                    )
                    return (
                        "Remaining run budget is too low to start a new subagent; synthesize "
                        "your findings directly from the evidence already gathered."
                    )
            sig = signature(call)
            prior = self.patterns.last.get(sig)
            if (
                prior
                and self.acting_scope(db) == self.scope
                and prior["immutable"]
                and prior["repeats"] >= 2
                and immutable_window(call, cast(Row, request.state).get("files", {}))
            ):
                record(
                    db,
                    self.run["id"],
                    "tool_repeat",
                    {"tool": name, "signature": sig, "tier": "block", "previous": prior["call_id"]},
                )
                return "repeat"
            if name in self.tool_limits or name not in _LOCAL_READERS:
                count = db.execute(
                    "SELECT COUNT(*) FROM run_events WHERE run=? AND kind='tool_dispatch' "
                    "AND json_extract(data,'$.tool')=?",
                    (self.run["id"], name),
                ).fetchone()[0]
                limit = self.tool_limits.get(name, self.tool_limit)
                if count >= limit:
                    self.limit_tools.add(name)
                    record(db, self.run["id"], "tool_limit", {"tool": name, "limit": limit})
                    return "Dispatch limit reached for this tool. Other authorized tools are still available."
            record(
                db,
                self.run["id"],
                "tool_dispatch",
                {
                    "tool": name,
                    "call": call["id"],
                    "scope": self.acting_scope(db),
                    "turn": request.state["messages"][-1].id,
                },
            )
            readonly = (
                name in _FRAMEWORK_READONLY
                or name in self.readonly_plugins
                or db.execute("SELECT 1 FROM mcp_readonly_tools WHERE tool=?", (name,)).fetchone()
            )
            return "dispatch_read" if readonly else "dispatch_other"

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        decision = await asyncio.to_thread(self.dispatch_decision, request)
        call = request.tool_call
        if decision.startswith("dispatch_"):
            # Let an in-flight effect acknowledge itself until the absolute
            # deadline. Read-only collection reserves the finalization interval.
            end = self.collection_deadline
            if decision == "dispatch_other":
                end += self.finalization_seconds
            timer = asyncio.timeout(end - time.time())
            try:
                async with timer:
                    return await handler(request)
            except TimeoutError as exc:
                if not timer.expired():
                    raise
                await asyncio.to_thread(
                    self.store.trace,
                    self.run,
                    "tool_deadline",
                    {"tool": call["name"], "id": call["id"]},
                )
                if decision == "dispatch_other":
                    raise BusinessToolError(
                        "run_deadline",
                        partial_text=(
                            "The run deadline expired while a tool was in-flight. Check its outcome."
                            if self.run["locale"] != "zh-CN"
                            else "本轮执行超时，请核实执行中工具的结果。"
                        ),
                    ) from exc
                decision = "Read timed out at the collection deadline."
        metadata: Row = {}
        if decision == "repeat":
            prior = self.patterns.last[signature(call)]
            metadata["source_result_digest"] = prior["digest"]
            decision = "Repeating this immutable window will not change its result."
            # The immediately preceding message batch remains in the checkpoint,
            # including when old history was compacted for provider transmission.
            prev = next(
                (
                    m
                    for m in reversed(request.state["messages"])
                    if isinstance(m, ToolMessage) and m.tool_call_id == prior["call_id"]
                ),
                None,
            )
            if prev:
                body = prev.text.removeprefix(decision + "\n")
                decision += "\n" + body
        return ToolMessage(
            content=decision,
            name=call["name"],
            tool_call_id=str(call["id"]),
            additional_kwargs=metadata,
        )

    def _working_notes(self, files: Row) -> str:
        entry = files.get(WORKING_NOTES_PATH)
        content = entry.get("content", "") if isinstance(entry, dict) else ""
        if not isinstance(content, str) or not content.strip():
            return ""
        text = content.strip()
        if len(text) > WORKING_NOTES_LIMIT:
            return text[:WORKING_NOTES_LIMIT] + "\n...[truncated]"
        return text

    def _subagent_handoff(self, files: Row) -> str:
        native = self.run.get("native_harness")
        notes = "" if native else self._working_notes(files)
        handles = [
            p
            for p in files
            if isinstance(p, str)
            and p.startswith(PREFIX)
            and not p.startswith(PREFIX + "raw/")
        ][-16:]
        parts: list[str] = []
        if notes:
            parts.append(f"Parent working notes ({WORKING_NOTES_PATH}):\n{notes}")
        if handles:
            parts.append("Saved local evidence handles: " + ", ".join(handles))
        if not parts:
            return ""
        parts.append(
            "Use read_file/grep on relevant saved handles before fetching the same data again."
            if native else
            "Skip items already verified in the working notes; use read_file/grep on saved local "
            "handles for your assigned slice instead of re-fetching external tools."
        )
        return "\n".join(parts)

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        msgs = request.state["messages"]
        if self.subagent and len(msgs) <= 1:
            self.sub_turns = 0
            self.streak = 0
            self.patterns = TurnPatterns()
            self.aliases.clear()
            self.coverage.clear()
            self.headers.clear()
            self.matches.clear()
            self.last_references.clear()
            self.gaps.clear()
            self.finish_note = ""
        if self.subagent:
            self.sub_turns += 1
        outputs: list[ToolMessage] = []
        idx = len(msgs) - 1
        while idx >= 0 and isinstance(item := msgs[idx], ToolMessage):
            outputs.append(item)
            idx -= 1
        ai = item if idx >= 0 and isinstance(item, AIMessage) else None
        overview, finish = await asyncio.to_thread(
            self.observe, ai, list(reversed(outputs)), cast(Row, request.state).get("files", {})
        )
        stop = await asyncio.to_thread(self.reserve_summary, finish)
        files = cast(Row, request.state).get("files", {})
        if not stop:
            # The system prompt stays constant so providers can reuse the history prefix.
            extras = []
            native = self.run.get("native_harness")
            if overview:
                extras.append("Delivered evidence and outstanding windows:\n" + overview)
            if self.subagent and len(msgs) <= 1 and (request.tools or not native):
                handoff = self._subagent_handoff(files)
                if handoff:
                    extras.append(handoff)
            if native and request.tools and self.streak < 4:
                todos = cast(Row, request.state).get("todos", [])
                has_notes = bool(files.get(WORKING_NOTES_PATH))
                if self.aliases or has_notes or todos:
                    pending = sum(t.get("status") != "completed" for t in todos)
                    action = (
                        f"Consult relevant {WORKING_NOTES_PATH} entries with read_file before repeating "
                        "settled work after a summary, pause or stall. Update with edit_file."
                        if has_notes else f"For long tasks, create {WORKING_NOTES_PATH} with write_file."
                    )
                    extras.append(
                        f"{pending} open todos. {action} Keep brief decisions, evidence locations, "
                        "contrary evidence and next checks. Update write_todos at milestones. "
                        "Notes are leads, not source evidence."
                    )
            elif not native and not self.subagent and self.aliases:
                extras.append(f"You can save working notes in {WORKING_NOTES_PATH}.")
            if native and self.streak >= 4:
                extras.append(
                    "The focused recheck added no new coverage. Return your answer now without "
                    "tools. Report what the recheck confirmed or changed and any remaining gaps."
                )
            elif native and self.streak == 3:
                extras.append(
                    "Three batches added no new coverage. Decide whether the evidence resolves "
                    "the question. Finish normally if it does. Otherwise identify the claim "
                    "and contrary evidence to check in your plan or notes and make one focused "
                    "recheck. If inconclusive, finish with limitations."
                )
            elif self.streak == 2:
                gap = f" Unread window: {self.gaps[0]}." if self.gaps else ""
                extras.append(
                    "Two checks found no new coverage."
                    + ("" if native else " Another unchanged evidence batch closes tools.")
                    + gap + " If an open item still needs evidence, use a relevant unread window. "
                    "If a recheck resolved it, record the outcome and finish now for normal grading. "
                    "Disclose unresolved work."
                )
            decision_warnings: set[str] = set()

            def status_for_attempt() -> str:
                line, warning = self.budget_status(decision_warnings=decision_warnings)
                parts = [line, *extras]
                if not native:
                    parts.insert(0, "Platform status (not a new user request; continue the current task):")
                if warning:
                    parts.append(warning)
                return "\n".join(parts)

            rejected: RejectedToolBatch | None = None

            async def decide(view: ModelRequest[Any]) -> ModelResponse[Any]:
                nonlocal rejected
                if rejected:
                    if self.subagent:
                        if self.sub_turns >= self.sub_turn_limit:
                            raise rejected
                        self.sub_turns += 1
                    extras.append(rejected.feedback)
                status = platform_status(await asyncio.to_thread(status_for_attempt))
                with retry_status(status_for_attempt, rejected.request_id if rejected else None):
                    try:
                        return await handler(view.override(messages=[*view.messages, status]))
                    except RejectedToolBatch as exc:
                        rejected = exc
                        raise

            try:
                async with asyncio.timeout(self.collection_deadline - time.time()):
                    retry = ModelRetryMiddleware(
                        max_retries=1, retry_on=(RejectedToolBatch,), initial_delay=0, on_failure="error"
                    )
                    response = cast(ModelResponse[Any], await retry.awrap_model_call(request, decide))
            except BusinessToolError as exc:
                if str(exc) != "batch_input_budget" or not self.run.get("budget_batch"):
                    raise
                stop = await asyncio.to_thread(self.reserve_summary, denied=True)
            except TimeoutError:
                if time.time() < self.collection_deadline:
                    raise
                stop = await asyncio.to_thread(self.reserve_summary)
            else:
                proposed = [
                    call
                    for m in response.result
                    if isinstance(m, AIMessage)
                    for call in m.tool_calls
                ]
                if not proposed:
                    return response
                files = cast(Row, request.state).get("files", {})
                repeated = any(
                    immutable_window(call, files)
                    and self.patterns.last.get(signature(call), {}).get("repeats", 0) >= 5
                    for call in proposed
                )
                # Only reserve forced synthesis if the reviewer asks for more tools
                # after using the recheck. Never dispatch that excess batch.
                exhausted = bool(native and self.streak >= 4)
                stop = await asyncio.to_thread(self.reserve_summary, exhausted, repeated)
                if not stop:
                    return response
        if stop["reason"] == "batch_input_budget":
            self.finish_note = (
                "已停止收集资料，为本次委派的汇总和核验预留输入额度。"
                if self.run["locale"] == "zh-CN"
                else "Collection stopped to reserve shared input for synthesis and verification."
            )
        elif stop["reason"] == "review_input_budget":
            count = f"{stop['input_tokens']:,} / {self.input_limit:,}"
            self.finish_note = (
                f"已停止取证：本轮累计输入达到预算（{count} tokens）。"
                if self.run["locale"] == "zh-CN"
                else f"Evidence collection stopped at the run input budget ({count} tokens)."
            )
        elif stop["reason"] == "run_turn_limit":
            self.finish_note = (
                f"已达到本轮模型调用上限（{self.turn_limit}）。"
                if self.run["locale"] == "zh-CN"
                else f"Evidence collection stopped at the run turn limit ({self.turn_limit})."
            )
        elif stop["reason"] == "subagent_turn_limit":
            self.finish_note = (
                f"子任务已达到单次调用上限（{self.sub_turn_limit}），请汇总已有证据返回给主任务。"
                if self.run["locale"] == "zh-CN"
                else f"Subagent reached its turn limit ({self.sub_turn_limit}); summarize available findings for the parent."
            )
        elif stop["reason"] in {"tool_cycle", "repeated_signature", "collection_deadline"}:
            reasons = {
                "tool_cycle": (
                    "工具调用顺序反复出现，未取得新证据。",
                    "Repeated tool sequence without new coverage.",
                ),
                "repeated_signature": (
                    "多次重复读取相同的已保存结果。",
                    "Repeated reads of the same immutable result.",
                ),
                "collection_deadline": (
                    "本轮已达到取证时限。",
                    "The run reached its collection deadline.",
                ),
            }
            self.finish_note = reasons[stop["reason"]][0 if self.run["locale"] == "zh-CN" else 1]
        else:
            self.finish_note = (
                "已停止取证：连续三轮未获得新证据。"
                if self.run["locale"] == "zh-CN"
                else "Evidence collection stopped after three turns without new evidence."
            )
        if self.gaps:
            label = (
                "尚未读取的证据位置"
                if self.run["locale"] == "zh-CN"
                else "Unread evidence positions"
            )
            self.finish_note += "\n" + label + ": " + self.format_gaps()
        instruction = (
            "\nUse what is already available to deliver the original request in the user's requested "
            "format. Be clear about anything you could not finish. The thread records the stop reason."
        )
        notes = self._working_notes(files)
        closing_text = (
            self.stop_note
            + ("\n" + overview if overview else "")
            + (f"\nWorking notes ({WORKING_NOTES_PATH}):\n{notes}" if notes else "")
            + "\nTool execution is closed for this run (no tools are available). "
            "Deliver the complete final answer for the user's original request now in the user's requested "
            "format. Synthesize directly from your working notes and already-verified findings above "
            "without re-deriving or re-verifying raw details from scratch. Do NOT present unverified or "
            "inferred claims as confirmed facts; place anything you could not directly verify in an "
            "explicit 'Unverified / Low Confidence' section. Do not say you are still checking or going "
            "to inspect anything further."
        )
        if self.run.get("native_harness"):
            status, _ = await asyncio.to_thread(self.budget_status, finalizing=True)
            system = request.system_message
            closing = platform_status(closing_text + instruction + "\n" + status)
        else:
            system = SystemMessage(
                content=(request.system_prompt or "") + "\n" + self.stop_note + instruction
            )
            closing = HumanMessage(content=closing_text)
        timer = asyncio.timeout(
            min(
                self.finalization_seconds,
                self.collection_deadline + self.finalization_seconds - time.time(),
            )
        )
        try:
            async with timer:
                with reserved_summary():
                    summary = await handler(
                        request.override(
                            tools=[],
                            tool_choice=None,
                            system_message=system,
                            messages=[*request.messages, closing],
                        )
                    )
            if not any(isinstance(m, AIMessage) and m.text.strip() for m in summary.result):
                raise BusinessToolError("empty_summary", partial_text=self.stop_note)
            return summary
        except Exception as exc:
            from .runtime import run_failure_code

            if isinstance(exc, TimeoutError) and timer.expired():
                code = "run_deadline"
            else:
                code = str(exc) if isinstance(exc, BusinessToolError) else run_failure_code(exc)
            await asyncio.to_thread(
                self.store.trace,
                self.run,
                "review_summary_failed",
                {"reason": stop["reason"], "error": code},
            )
            if self.subagent:
                fallback = f"Subagent summary failed ({code}). {self.stop_note}".strip()
                if notes:
                    fallback += f"\nWorking notes ({WORKING_NOTES_PATH}) remain available."
                return ModelResponse(result=[AIMessage(content=fallback)])
            if code == "run_deadline":
                raise BusinessToolError(code, partial_text=self.stop_note) from exc
            raise
