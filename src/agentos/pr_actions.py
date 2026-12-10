"""Thread member actions on synchronized PRs."""

import asyncio
import re
from typing import Literal

import httpx

from .execution_log import record
from .pr_tracking import github_api, renew_sync, sync_grant
from .store import Problem, Row, Store, one, uid


def member_track(store: Store, user: Row, track: int) -> Row:
    with store.connection() as db:
        return one(
            db,
            """SELECT p.*,t.thread_id FROM pr_tracks p JOIN tasks t ON p.task=t.id
            JOIN effective_task_members m ON m.task=t.id WHERE p.id=? AND p.ws=? AND m.member=?""",
            (track, user["ws"], user["id"]),
        )


async def takeover(store: Store, user: Row, track: int, client: httpx.AsyncClient) -> Row:
    candidate = await asyncio.to_thread(member_track, store, user, track)
    if not candidate["pause"]:
        raise Problem(409, "tracking_active")

    def credential() -> bytes:
        with store.connection() as db:
            row = db.execute(
                "SELECT credential FROM github_sync_connections WHERE ws=? AND member=?",
                (user["ws"], user["id"]),
            ).fetchone()
            if not row:
                raise Problem(409, "sync_connection_required")
            return bytes(row[0])

    encrypted = await asyncio.to_thread(credential)
    grant = sync_grant(encrypted)
    token = grant["access_token"]
    target = f"{github_api()}/repos/{candidate['repo']}/pulls/{candidate['number']}"
    response = await client.get(
        target, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False
    )
    if response.status_code == 401 and grant.get("refresh_token"):
        token, encrypted = await renew_sync(store, client, user["ws"], user["id"], encrypted)
        response = await client.get(
            target, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False
        )
    if not response.is_success:
        raise Problem(403, "sync_access_required")

    def accept() -> None:
        with store.connection(True) as db:
            if not db.execute(
                """UPDATE pr_tracks SET pause=NULL,sync_owner=?,next_due=0,lease=NULL,
                lease_until=NULL WHERE id=? AND pause IS NOT NULL AND ws=? AND EXISTS (
                SELECT 1 FROM effective_task_members m WHERE m.task=pr_tracks.task AND m.member=?)
                AND EXISTS(SELECT 1 FROM github_sync_connections c WHERE c.ws=pr_tracks.ws
                AND c.member=? AND c.credential=?)""",
                (user["id"], track, user["ws"], user["id"], user["id"], encrypted),
            ).rowcount:
                raise Problem(409, "tracking_changed")
            record(db, candidate["source_run"], "pr_sync_resumed", {"member": user["username"]})

    await asyncio.to_thread(accept)
    return {"ok": True}


def decide(
    store: Store,
    user: Row,
    message: int,
    action: Literal["refer", "ignore", "approve"],
    destination: Literal["thread", "pr"],
) -> Row:
    with store.connection(True) as db:
        item = one(
            db,
            """SELECT a.*,p.repo,p.number,p.source_run,p.task,t.thread_id,t.question_id,m.text
            FROM pr_actions a JOIN messages m ON m.seq=a.message JOIN pr_tracks p ON p.id=a.track
            JOIN tasks t ON t.id=p.task JOIN effective_task_members member ON member.task=t.id
            WHERE a.message=? AND member.member=? AND t.ws=?""",
            (message, user["id"], user["ws"]),
        )
        if action == "refer" and item["state"] == "available":
            db.execute("UPDATE pr_actions SET state='pending' WHERE message=?", (message,))
        elif action == "ignore" and item["state"] == "pending":
            db.execute(
                "UPDATE pr_actions SET state='ignored',approver=? WHERE message=?",
                (user["id"], message),
            )
        elif action == "approve" and item["state"] == "pending":
            if item["question_id"]:
                raise Problem(409, "stale_question")
            target = f"https://github.com/{item['repo']}/pull/{item['number']}"
            instruction = (
                "Publish the review as one comment on that PR."
                if destination == "pr"
                else "Return the review only in this workspace thread."
            )
            prompt = (
                f"Review {target}. {instruction}\nExternal comment for context:\n{item['text']}"
            )
            request = uid()
            store.enqueue(user, prompt, request, thread=item["thread_id"], transaction=db)
            run = one(
                db, "SELECT id FROM runs WHERE author=? AND request_id=?", (user["id"], request)
            )["id"]
            db.execute(
                "UPDATE pr_actions SET state='approved',approver=?,destination=?,run=? WHERE message=?",
                (user["id"], destination, run, message),
            )
            db.execute("INSERT INTO pr_approval_runs VALUES(?,?)", (run, message))
        else:
            raise Problem(409, "action_already_handled")
        record(
            db,
            item["source_run"],
            "pr_action",
            {"message": message, "action": action, "member": user["username"]},
        )
        return {"ok": True}


def approved_tool(scope: Row, entry: Row | None, args: Row) -> bool:
    if entry is None or not entry["github"]:
        return False
    repo = str(args.get("repo", "")).lower()
    if args.get("owner"):
        repo = f"{args['owner']}/{repo}".lower()
    number = args.get("pullNumber", args.get("issue_number", args.get("number")))
    if repo != scope["repo"] or str(number) != str(scope["number"]):
        return False
    if entry["name"] in ("read_pr", "read_diff", "pull_request_read"):
        return True
    return scope["destination"] == "pr" and entry["name"] in ("add_issue_comment", "post_comment")


def routing_target(text: str) -> str | None:
    match = re.search(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*", text, re.ASCII)
    return match[0] if match else None
