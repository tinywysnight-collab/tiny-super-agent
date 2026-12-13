"""Recognize explicit Conductor requests and resolve an authorized saved revision."""

import re
import sqlite3
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from .store import Problem, Row
from .workflow_definitions import CURRENT, Validator, describe, workspace_agents

Start = Callable[[sqlite3.Connection, Row, str, str, str], None]


@dataclass(frozen=True)
class Assignment:
    agent_id: str
    start: Start | None = None


@dataclass(frozen=True)
class Handler:
    validate: Validator
    prepare: Callable[[Row, str], Assignment]
    eligible: Callable[[sqlite3.Connection, Row, Row], bool] | None = None


_COMMAND = re.compile(r"^/[ \t]*workflow(?=\s|$)", re.IGNORECASE)
_EN = re.compile(
    r'^use\s+(?:the\s+)?(?:(?P<name>[^\n]{1,362}?)\s+workflow\b'
    r'|workflow\s+(?P<quoted>"[^"\n]+"))\s*[,，:]?\s*(?:to\b\s*)?', re.IGNORECASE
)
_ZH = re.compile(
    r'^(?:请\s*)?(?:使用|用)\s*(?:(?P<name>[^\n]{1,362}?)\s*(?:工作流|workflow(?![a-z]))'
    r'|(?:工作流|workflow)\s*(?P<quoted>"[^"\n]+"))\s*[,，:：]?\s*(?:来|去)?\s*', re.IGNORECASE
)


def _key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _exact(name: str) -> str:
    if name.startswith('"'):
        if not name.endswith('"') or len(name) == 1:
            raise Problem(422, "workflow_required")
        name = name[1:-1]
    return _key(name)


def _command(tail: str, choices: dict[str, Row]) -> tuple[Row | None, str]:
    if tail.startswith('"'):
        quoted = re.match(r'^"([^"]+)"(?=\s|$)', tail)
        if not quoted:
            raise Problem(422, "workflow_required")
        return choices.get(_key(quoted[1])), tail[quoted.end():].lstrip()
    # Match normalized keys but slice the original text so the payload is never normalized.
    longest = max(map(len, choices), default=0)
    matches = []
    for part in re.finditer(r"\S+", tail):
        key = _key(tail[:part.end()])
        if len(key) > longest:
            break
        if key in choices:
            matches.append((choices[key], tail[part.end():].lstrip()))
    if len(matches) > 1:
        raise Problem(422, "workflow_ambiguous")
    return matches[0] if matches else (None, "")


@dataclass(frozen=True)
class Request:
    handlers: dict[str, Handler]
    method: str
    payload: str
    selector: Row | None = None
    name: str = ""

    def matches(self, accepted: Row) -> bool:
        return self.method == accepted["method"] and (
            not self.selector or all(accepted[k] == v for k, v in self.selector.items())
        )

    def resolve(self, db: sqlite3.Connection, user: Row) -> tuple[Row, Assignment, str]:
        ws = user["ws"]
        sql, args = CURRENT, [ws]
        if self.selector:
            sql += " AND d.id=?"
            args.append(self.selector["id"])
        agents = workspace_agents(db, ws)
        choices = {}
        for row in db.execute(sql, args):
            choice = describe(row, self.handlers, agents, db, user, details=True)
            if choice:
                choices[_key(choice["name"])] = choice
        text = self.payload
        selected: Row | None
        if self.selector:
            selected = next(iter(choices.values()), None)
            if not selected or not self.matches(selected | {"method": self.method}):
                raise Problem(409, "workflow_unavailable")
        elif self.method == "command":
            selected, text = _command(text, choices)
        else:
            selected = choices.get(_exact(self.name))
        if not selected:
            raise Problem(422, "workflow_required")
        if not text.strip():
            raise Problem(422, "workflow_input_required")
        identity = {key: selected[key] for key in ("id", "name", "revision")}
        identity["method"] = self.method
        assignment = self.handlers[selected["type"]].prepare(selected["configuration"], text)
        return identity, assignment, text


def recognize(handlers: dict[str, Handler], text: str, agent: str | None,
              selector: Row | None) -> Request | None:
    if selector:
        return Request(handlers, "picker", text, selector)
    if agent:
        return None
    command = _COMMAND.match(text)
    if command:
        return Request(handlers, "command", text[command.end():].lstrip())
    phrase = _EN.match(text) or _ZH.match(text)
    if phrase:
        return Request(handlers, "instruction", text[phrase.end():], name=phrase["name"] or phrase["quoted"])
    return None
