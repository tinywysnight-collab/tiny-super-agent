"""Run-scoped comparison of delivered calls and verified document snapshots."""

import hashlib
import json
import sqlite3
from collections.abc import Sequence

from langchain_core.messages import AIMessage, ToolCall, ToolMessage

from .store import Row


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def signature(call: ToolCall) -> str:
    return digest(json.dumps([call["name"], call["args"]], sort_keys=True, separators=(",", ":")))


def immutable_window(call: ToolCall, files: Row) -> bool:
    path = call["args"].get("file_path" if call["name"] == "read_file" else "path")
    return (
        call["name"] in {"read_file", "grep"}
        and isinstance(path, str)
        and path.startswith("/large_tool_results/")
        and path in files
    )


def source_snapshot(
    db: sqlite3.Connection, run: Row, turn: str, call: ToolCall, handle: str, content: str
) -> tuple[str, int]:
    """Establish a shared line system only for a complete, identical embedded resource.

    The URI comes from the actual server receipt. The revision is the digest of
    the complete captured representation. This never caches a remote invocation.
    """
    row = db.execute(
        """SELECT t.server,c.result FROM tool_calls c JOIN mcp_tools t ON t.id=c.name
                      WHERE c.run=? AND c.model_turn=? AND c.call_id=? AND t.active=1
                      AND c.name=? AND c.status='completed'""",
        (run["id"], turn, call["id"], call["name"]),
    ).fetchone()
    if row:
        blocks = json.loads(row["result"])
        if isinstance(blocks, list) and len(blocks) == 1 and isinstance(blocks[0], dict):
            resource = blocks[0].get("resource") if blocks[0].get("type") == "resource" else None
            if isinstance(resource, dict):
                uri, body = resource.get("uri"), resource.get("text")
                raw = handle.rsplit("/", 1)
                if (
                    isinstance(uri, str)
                    and uri
                    and "\n" not in uri
                    and isinstance(body, str)
                    and content == f"Original MCP blocks: {raw[0]}/raw/{raw[1]}\n{uri}\n{body}"
                ):
                    identity = [
                        row["server"],
                        uri,
                        resource.get("mimeType"),
                        digest(body),
                        "text-lines",
                    ]
                    return "snapshot:" + digest(json.dumps(identity)), 2
    return handle, 0


class TurnPatterns:
    """Keep the latest completed turn per signature and the non-productive suffix."""

    def __init__(self) -> None:
        self.last: dict[str, Row] = {}
        self.history: list[tuple[list[str], str]] = []
        self.cycle: list[str] = []

    def record(
        self, message: AIMessage, results: Sequence[ToolMessage], advanced: bool, files: Row
    ) -> Row:
        by_id = {result.tool_call_id: result for result in results}
        current: dict[str, Row] = {}
        names = []
        outcomes = []
        for call in message.tool_calls:
            result = by_id[str(call["id"])]
            names.append(call["name"])
            sig = signature(call)
            # A suppressed immutable call explicitly identifies the evidence it
            # replays. Never interpret the explanatory prefix as a new result.
            saved = result.additional_kwargs.get("source_result_digest")
            value = saved if isinstance(saved, str) else digest(result.text)
            outcomes.append(value)
            previous = self.last.get(sig, {})
            repeated = previous.get("digest") == value
            count = int(previous.get("repeats", 0)) + 1 if repeated else 0
            item = {
                "digest": value,
                "repeats": count,
                "call_id": call["id"],
                "immutable": immutable_window(call, files) and result.status != "error",
            }
            if sig in current and current[sig]["digest"] != value:
                item["repeats"] = 0
                item["immutable"] = False
            current[sig] = item
        return {
            "turn": message.id, "calls": current, "sequence": names,
            "outcomes": digest(json.dumps(outcomes)), "advanced": advanced,
        }

    def apply(self, data: Row) -> None:
        self.last = data["calls"]
        self.cycle = []
        if data["advanced"]:
            self.history.clear()
            return
        self.history.append((data["sequence"], data.get("outcomes", "")))
        for width in range(1, len(self.history) // 3 + 1):
            end = self.history[-width:]
            if (
                self.history[-2 * width : -width] == end == self.history[-3 * width : -2 * width]
                and len({name for turn, _ in end for name in turn}) > 1
            ):
                self.cycle = [name for turn, _ in end for name in turn]
                break
