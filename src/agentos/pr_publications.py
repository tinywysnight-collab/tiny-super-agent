"""Reconcile uncertain review comments using the original target and authorization."""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable

from .pending_writes import Dispatch
from .pr_actions import approved_tool
from .store import Problem, Row, Store, mcp_execution_member, uid

MAX_LOOKUP_PAGES = 10


def reserve(
    store: Store, run: Row, entry: Row, repo: str, number: int, body: str, dispatch: Dispatch
) -> tuple[str, bool, Row | None]:
    scope = run.get("approval_scope")
    action = scope["message"] if scope else None
    digest = hashlib.sha256(body.encode()).hexdigest()
    member = mcp_execution_member(run)
    key = (run["task"], entry["server"], member, repo, number)
    with store.connection(True) as db:
        if not store._holds_lease(db, run):
            raise Problem(409, "superseded")
        prior = dispatch.prior(db)
        if prior is not None:
            return "", False, prior
        if dispatch.key:
            same_step = db.execute(
                "SELECT binding FROM pr_publication_attempts WHERE dispatch_key=?", (dispatch.key,)
            ).fetchone()
            if same_step and same_step["binding"] != dispatch.binding:
                raise Problem(409, "tool_outcome_unknown")
        pending = db.execute(
            """SELECT marker,action,body_digest FROM pr_publication_attempts
            WHERE (task,server,member,repo,number)=(?,?,?,?,?) AND confirmed=0""",
            key,
        ).fetchone()
        if pending:
            if pending["action"] != action or pending["body_digest"] not in (None, digest):
                raise Problem(409, "publication_unconfirmed")
            return str(pending["marker"]), False, None
        if (
            action
            and not db.execute(
                "INSERT OR IGNORE INTO pr_publications VALUES(?)", (action,)
            ).rowcount
        ):
            raise Problem(409, "action_already_handled")
        marker = "<!-- super-agent-publication-" + uid() + " -->"
        db.execute(
            """INSERT INTO pr_publication_attempts(marker,task,server,member,repo,number,action,body_digest,dispatch_key,binding)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (marker, *key, action, digest, dispatch.key or None, dispatch.binding),
        )
        return marker, True, None


def release_unsent(store: Store, marker: str) -> None:
    with store.connection(True) as db:
        row = db.execute(
            "DELETE FROM pr_publication_attempts WHERE marker=? AND confirmed=0 RETURNING action",
            (marker,),
        ).fetchone()
        if row and row["action"] is not None:
            db.execute("DELETE FROM pr_publications WHERE action=?", (row["action"],))


async def reconcile(
    store: Store,
    run: Row,
    entry: Row,
    repo: str,
    number: int,
    marker: str,
    body: str,
    read: Callable[[Row, Row], Awaitable[object]],
) -> Row:
    from .mcp_connections import catalog

    owner, name = repo.split("/", 1)
    args: Row = {
        "method": "get_comments",
        "owner": owner,
        "repo": name,
        "pullNumber": number,
        "perPage": 100,
        "page": 1,
    }
    readers = await asyncio.to_thread(catalog, store, run["ws"])
    reader = next(
        (
            r
            for r in readers
            if r["server"] == entry["server"]
            and r["id"] in run["tools"]
            and r["name"] == "pull_request_read"
        ),
        None,
    )
    if reader and (
        not run.get("approval_scope") or approved_tool(run["approval_scope"], reader, args)
    ):
        seen_pages: set[bytes] = set()
        for page in range(1, MAX_LOOKUP_PAGES + 1):
            args["page"] = page
            try:
                comments = await read(reader, args)
                if (
                    isinstance(comments, list)
                    and comments
                    and isinstance(comments[0], dict)
                    and comments[0].get("type") == "text"
                ):
                    comments = json.loads(comments[0]["text"])
                if isinstance(comments, dict):
                    comments = comments.get("comments")
                if not isinstance(comments, list):
                    break
                for comment in comments:
                    if isinstance(comment, dict) and comment.get("body") == f"{body}\n\n{marker}":
                        return {"status": "publication_confirmed", "comment_id": comment.get("id")}
                if len(comments) < 100:
                    break
                fingerprint = hashlib.sha256(json.dumps(comments, sort_keys=True).encode()).digest()
                if fingerprint in seen_pages:
                    break
                seen_pages.add(fingerprint)
            except Problem as exc:
                if exc.code == "mcp_connection_required":
                    raise
                break
            except ValueError:
                break
    raise Problem(409, "publication_unconfirmed")
