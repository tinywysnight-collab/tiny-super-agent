"""Disposable loopback-only MCP/OAuth provider for manual and browser acceptance."""

import argparse
import asyncio
import base64
import hashlib
import json
import secrets
import time
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from urllib.parse import urlencode

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)

app = FastAPI()
codes = {}
grants = {}
ledger = []
revoked = set()
titles = {17: "Fix checkout totals", 18: "Update documentation"}


clock_path = None
permissions = {17: {"alice"}, 18: {"alice", "bob", "sam"}}
writes = set()
merged = set()
prefixes = {"east": "E-", "west": "W-"}
comments = {17: [], 18: []}
heads = {17: "commit-17", 18: "commit-18"}
commit_history = {n: [sha] for n, sha in heads.items()}
extra_tools = []
resource_control: dict[str, object] = {
    "unsupported_methods": False,
    "counts": {},
    "image_effects": {"generate_icon": 0, "edit_icon": 0},
    "assets": {},
}


def _bump_resource_stat(mode: str, method: str) -> None:
    counts = resource_control.setdefault("counts", {})
    assert isinstance(counts, dict)
    bucket = counts.setdefault(mode, {})
    assert isinstance(bucket, dict)
    bucket[method] = int(bucket.get(method, 0)) + 1


def _make_png_b64(rgb: tuple[int, int, int], size: tuple[int, int] = (16, 16)) -> str:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")

tokens = {
    f"{who}-{purpose}": who
    for who in ("alice", "bob", "sam")
    for purpose in ("read", "sync", "write")
}
grants["alice-sync-refresh"] = "alice"
channel_items: dict[str, list[dict]] = {}
channel_issue_comments: dict[str, list[dict]] = {}
channel_pull_comments: dict[str, list[dict]] = {}
channel_control: dict[str, object] = {
    "auth_tokens": {"pat-demo-valid"},
    "force_status": None,
    "retry_after": None,
    "page_size": 100,
}


def _default_endpoint_state(reply: str = "ok") -> dict[str, object]:
    return {
        "status": 200,
        "delay_ms": 0,
        "reply": reply,
        "body": None,
        "calls": 0,
        "script": [],
        "reasoning_chunks": None,
        "content_chunks": None,
        "tool_calls": None,
        "chunk_delay_ms": 0,
        "usage": None,
        "retry_after": None,
    }


model_control: dict[str, dict[str, object]] = {
    "default": _default_endpoint_state("ok"),
    "primary": _default_endpoint_state("ok"),
    "fallback": _default_endpoint_state("served by fallback"),
}


def _normalize_fixture_tool_calls(raw_calls: object) -> list[dict[str, object]]:
    if not isinstance(raw_calls, list):
        return []
    formatted: list[dict[str, object]] = []
    for idx, item in enumerate(raw_calls):
        if not isinstance(item, dict):
            continue
        if "function" in item and isinstance(item["function"], dict):
            fn = item["function"]
            name = str(fn.get("name") or "")
            args_raw = fn.get("arguments", "{}")
            args_str = (
                json.dumps(args_raw, ensure_ascii=False)
                if isinstance(args_raw, dict)
                else str(args_raw)
            )
        else:
            name = str(item.get("name") or "")
            args_raw = item.get("args", item.get("arguments", {}))
            args_str = (
                json.dumps(args_raw, ensure_ascii=False)
                if isinstance(args_raw, dict)
                else str(args_raw)
            )
        formatted.append(
            {
                "id": str(item.get("id") or f"call_fix_{idx + 1}"),
                "type": "function",
                "function": {"name": name, "arguments": args_str},
            }
        )
    return formatted


async def _serve_simulated_chat(slot: str, request: Request) -> Response:
    req_payload = await request.json()
    want_stream = bool(isinstance(req_payload, dict) and req_payload.get("stream"))
    cfg = model_control[slot]
    cfg["calls"] = int(cfg.get("calls", 0)) + 1
    call_num = int(cfg["calls"])

    script_list = cfg.get("script")
    step: dict[str, object]
    if isinstance(script_list, list) and script_list:
        head = script_list[0]
        if isinstance(head, dict) and head.get("repeat"):
            step = head
        else:
            popped = script_list.pop(0)
            step = popped if isinstance(popped, dict) else cfg
    else:
        step = cfg

    delay_ms = int(step.get("delay_ms", cfg.get("delay_ms", 0)) or 0)
    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)
    status = int(step.get("status", 200) or 200)
    if status >= 400:
        err_body = step.get("body") or cfg.get("body") or {
            "error": {"message": "insufficient_quota", "type": "insufficient_quota"}
        }
        headers: dict[str, str] = {}
        retry_after = step.get("retry_after", cfg.get("retry_after"))
        if retry_after is not None:
            headers["Retry-After"] = str(retry_after)
        return JSONResponse(err_body, status_code=status, headers=headers)

    r_chunks_raw = step.get("reasoning_chunks")
    r_chunks = (
        [str(x) for x in r_chunks_raw]
        if isinstance(r_chunks_raw, list)
        else ([str(step["reasoning_content"])] if step.get("reasoning_content") else [])
    )
    c_chunks_raw = step.get("content_chunks")
    if isinstance(c_chunks_raw, list):
        c_chunks = [str(x) for x in c_chunks_raw]
    elif "reply" in step and step["reply"] is not None:
        c_chunks = [str(step["reply"])]
    elif step is not cfg and step.get("tool_calls"):
        c_chunks = []
    else:
        c_chunks = [str(cfg.get("reply", "ok"))]

    t_calls = _normalize_fixture_tool_calls(step.get("tool_calls"))
    finish_reason = str(
        step.get("finish_reason") or ("tool_calls" if t_calls else "stop")
    )
    usage_obj = (
        dict(step["usage"])
        if isinstance(step.get("usage"), dict)
        else {"prompt_tokens": 24, "completion_tokens": 8, "total_tokens": 32}
    )
    chunk_delay_ms = int(step.get("chunk_delay_ms", 0) or 0)
    use_sse = want_stream and bool(
        step.get("stream")
        or isinstance(r_chunks_raw, list)
        or isinstance(c_chunks_raw, list)
        or chunk_delay_ms > 0
    )
    model_id = str(step.get("model") or f"glm-{slot}")
    cmpl_id = f"chatcmpl-{slot}-{call_num}"

    if use_sse:
        async def _sse_gen():
            def _evt(obj: dict[str, object]) -> bytes:
                return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode()

            yield _evt(
                {
                    "id": cmpl_id,
                    "object": "chat.completion.chunk",
                    "model": model_id,
                    "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
                }
            )
            for piece in r_chunks:
                if chunk_delay_ms > 0:
                    await asyncio.sleep(chunk_delay_ms / 1000.0)
                if piece:
                    yield _evt(
                        {
                            "id": cmpl_id,
                            "object": "chat.completion.chunk",
                            "model": model_id,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"reasoning_content": piece},
                                    "finish_reason": None,
                                }
                            ],
                        }
                    )
            for piece in c_chunks:
                if chunk_delay_ms > 0:
                    await asyncio.sleep(chunk_delay_ms / 1000.0)
                if piece:
                    yield _evt(
                        {
                            "id": cmpl_id,
                            "object": "chat.completion.chunk",
                            "model": model_id,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"content": piece},
                                    "finish_reason": None,
                                }
                            ],
                        }
                    )
            if t_calls:
                stream_calls = [
                    {"index": idx, **tc} for idx, tc in enumerate(t_calls)
                ]
                yield _evt(
                    {
                        "id": cmpl_id,
                        "object": "chat.completion.chunk",
                        "model": model_id,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"tool_calls": stream_calls},
                                "finish_reason": None,
                            }
                        ],
                    }
                )
            yield _evt(
                {
                    "id": cmpl_id,
                    "object": "chat.completion.chunk",
                    "model": model_id,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
                    "usage": usage_obj,
                }
            )
            yield b"data: [DONE]\n\n"

        return StreamingResponse(_sse_gen(), media_type="text/event-stream")

    msg_obj: dict[str, object] = {"role": "assistant", "content": "".join(c_chunks)}
    if r_chunks:
        msg_obj["reasoning_content"] = "".join(r_chunks)
    if t_calls:
        msg_obj["tool_calls"] = t_calls
    return JSONResponse(
        {
            "id": cmpl_id,
            "object": "chat.completion",
            "model": model_id,
            "choices": [
                {
                    "index": 0,
                    "message": msg_obj,
                    "finish_reason": finish_reason,
                }
            ],
            "usage": usage_obj,
        }
    )


@app.get("/fixture/model/state")
def get_fixture_model_state() -> dict[str, object]:
    return {
        "default_calls": model_control["default"]["calls"],
        "primary_calls": model_control["primary"]["calls"],
        "fallback_calls": model_control["fallback"]["calls"],
        "endpoints": model_control,
    }


@app.post("/fixture/model/state")
async def set_fixture_model_state(request: Request) -> dict[str, object]:
    data = await request.json()
    if data.get("reset_counts"):
        for slot_cfg in model_control.values():
            slot_cfg["calls"] = 0
    for slot in ("default", "primary", "fallback"):
        if isinstance(data.get(slot), dict):
            patch = data[slot]
            target = model_control[slot]
            for key in (
                "status",
                "delay_ms",
                "reply",
                "body",
                "reasoning_chunks",
                "content_chunks",
                "tool_calls",
                "chunk_delay_ms",
                "usage",
                "retry_after",
            ):
                if key in patch:
                    target[key] = patch[key]
            if "script" in patch:
                target["script"] = list(patch["script"]) if isinstance(patch["script"], list) else []
            if "calls" in patch:
                target["calls"] = int(patch["calls"])
    for key in (
        "status",
        "delay_ms",
        "reply",
        "body",
        "reasoning_chunks",
        "content_chunks",
        "tool_calls",
        "chunk_delay_ms",
        "usage",
        "retry_after",
    ):
        if key in data:
            model_control["default"][key] = data[key]
    if "script" in data:
        model_control["default"]["script"] = (
            list(data["script"]) if isinstance(data["script"], list) else []
        )
    return get_fixture_model_state()


@app.post("/v1/primary/chat/completions")
async def primary_chat_completions(request: Request) -> Response:
    return await _serve_simulated_chat("primary", request)


@app.post("/v1/fallback/chat/completions")
async def fallback_chat_completions(request: Request) -> Response:
    return await _serve_simulated_chat("fallback", request)


def install_default_model_route() -> None:
    if any(getattr(r, "path", None) == "/v1/chat/completions" for r in app.routes):
        return

    @app.post("/v1/chat/completions")
    async def default_chat_completions(request: Request) -> Response:
        return await _serve_simulated_chat("default", request)


def clock():
    return float(clock_path.read_text()) if clock_path else time.time()


def add_comment(number, body, who):
    seq = len(comments[number]) + 1
    comments[number].append(
        {
            "id": seq,
            "body": body,
            "user": {"login": who},
            "updated_at": datetime.fromtimestamp(clock(), UTC).isoformat(),
            "html_url": f"https://github.com/demo/billing/pull/{number}#issuecomment-{seq}",
        }
    )


@app.post("/fixture/change")
async def change(request: Request):
    data = await request.form()
    op, number, who = data["op"], int(data["number"]), str(data["who"])
    if op in prefixes:
        prefixes[op] = str(data["text"])
    elif op == "comment":
        add_comment(number, str(data["text"]), who)
    elif op == "commit":
        heads[number] = secrets.token_hex(4)
        commit_history[number].append(heads[number])
    elif op == "allow":
        permissions[number].add(who)
    elif op == "deny":
        permissions[number].discard(who)
    elif op == "write":
        writes.add(who)
    elif op == "tool" and "read_status" not in extra_tools:
        extra_tools.append("read_status")
    elif op == "expire":
        revoked.add(who + "-sync")
    elif op == "advance" and clock_path:
        value = clock() + int(data["seconds"])
        temp = clock_path.with_suffix(".tmp")
        temp.write_text(str(value))
        temp.replace(clock_path)
    return RedirectResponse("/", 303)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat().replace("+00:00", "Z")


def _parse_since(raw: str) -> float:
    if not raw:
        return 0.0
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _check_channel_auth(request: Request) -> Response | None:
    key = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    ledger.append({"user": key or None, "purpose": "channel_poll", "path": request.url.path})
    force = channel_control.get("force_status")
    if force == 429:
        headers = {}
        if channel_control.get("retry_after") is not None:
            headers["Retry-After"] = str(channel_control["retry_after"])
        headers["X-RateLimit-Remaining"] = "0"
        return Response(status_code=429, headers=headers)
    if force in (401, 403, 404, 500):
        return Response(status_code=int(force))
    allowed = channel_control.get("auth_tokens")
    if isinstance(allowed, set) and key not in allowed and key not in tokens and key not in grants:
        return Response(status_code=401)
    if key in revoked:
        return Response(status_code=401)
    return None


def _paginate_channel(request: Request, rows: list[dict]) -> JSONResponse:
    page = max(1, int(request.query_params.get("page", "1")))
    req_per = int(request.query_params.get("per_page", "100"))
    per_page = min(req_per, int(channel_control.get("page_size") or 100))
    start = (page - 1) * per_page
    chunk = rows[start : start + per_page]
    headers: dict[str, str] = {}
    if start + per_page < len(rows):
        base = str(request.url.replace_query_params(page=page + 1, per_page=per_page))
        headers["Link"] = f'<{base}>; rel="next"'
    return JSONResponse(chunk, headers=headers)


@app.post("/fixture/channel/item")
async def fixture_channel_item(request: Request):
    data = await request.json()
    repo = str(data["repo"]).lower()
    number = int(data["number"])
    now = clock()
    created_ts = float(data.get("created_at", now))
    updated_ts = float(data.get("updated_at", created_ts))
    kind = str(data.get("kind", "pr"))
    item = {
        "number": number,
        "title": str(data.get("title", f"Item #{number}")),
        "body": str(data.get("body", "")),
        "user": {"login": str(data.get("author", "gh-gb1"))},
        "created_at": _iso(created_ts),
        "updated_at": _iso(updated_ts),
        "html_url": f"https://github.com/{repo}/{'pull' if kind == 'pr' else 'issues'}/{number}",
    }
    if kind == "pr":
        item["pull_request"] = {"url": f"https://api.github.com/repos/{repo}/pulls/{number}"}
    bucket = channel_items.setdefault(repo, [])
    bucket[:] = [x for x in bucket if x["number"] != number]
    bucket.append(item)
    return item


@app.post("/fixture/channel/comment")
async def fixture_channel_comment(request: Request):
    data = await request.json()
    repo = str(data["repo"]).lower()
    number = int(data["number"])
    feed = str(data.get("feed", "issue_comments"))
    now = clock()
    created_ts = float(data.get("created_at", now))
    updated_ts = float(data.get("updated_at", created_ts))
    cid = int(data["id"])
    kind = str(data.get("kind", "pr"))
    entry = {
        "id": cid,
        "body": str(data.get("body", "")),
        "user": {"login": str(data.get("author", "gh-gb2"))},
        "created_at": _iso(created_ts),
        "updated_at": _iso(updated_ts),
        "html_url": f"https://github.com/{repo}/{'pull' if kind == 'pr' else 'issues'}/{number}#comment-{cid}",
    }
    if feed == "pull_comments":
        entry["pull_request_url"] = f"https://api.github.com/repos/{repo}/pulls/{number}"
        entry["path"] = str(data.get("path", "billing.py"))
        entry["line"] = int(data.get("line", 42))
        bucket = channel_pull_comments.setdefault(repo, [])
    else:
        entry["issue_url"] = f"https://api.github.com/repos/{repo}/issues/{number}"
        bucket = channel_issue_comments.setdefault(repo, [])
    bucket[:] = [x for x in bucket if x["id"] != cid]
    bucket.append(entry)
    return entry


@app.post("/fixture/channel/state")
async def fixture_channel_state(request: Request):
    data = await request.json()
    if "force_status" in data:
        channel_control["force_status"] = data["force_status"]
    if "retry_after" in data:
        channel_control["retry_after"] = data["retry_after"]
    if "page_size" in data:
        channel_control["page_size"] = int(data["page_size"])
    if "auth_tokens" in data:
        channel_control["auth_tokens"] = set(data["auth_tokens"])
    return {"ok": True}


@app.get("/repos/{owner}/{repo}/issues/comments")
def channel_list_issue_comments(request: Request, owner: str, repo: str):
    err = _check_channel_auth(request)
    if err is not None:
        return err
    key = f"{owner}/{repo}".lower()
    since_ts = _parse_since(request.query_params.get("since", ""))
    rows = [
        c
        for c in channel_issue_comments.get(key, [])
        if _parse_since(c["updated_at"]) >= since_ts
    ]
    rows.sort(key=lambda c: (c["updated_at"], c["id"]))
    return _paginate_channel(request, rows)


@app.get("/repos/{owner}/{repo}/pulls/comments")
def channel_list_pull_comments(request: Request, owner: str, repo: str):
    err = _check_channel_auth(request)
    if err is not None:
        return err
    key = f"{owner}/{repo}".lower()
    since_ts = _parse_since(request.query_params.get("since", ""))
    rows = [
        c
        for c in channel_pull_comments.get(key, [])
        if _parse_since(c["updated_at"]) >= since_ts
    ]
    rows.sort(key=lambda c: (c["updated_at"], c["id"]))
    return _paginate_channel(request, rows)


@app.get("/repos/{owner}/{repo}/issues")
def channel_list_issues(request: Request, owner: str, repo: str):
    err = _check_channel_auth(request)
    if err is not None:
        return err
    key = f"{owner}/{repo}".lower()
    since_ts = _parse_since(request.query_params.get("since", ""))
    rows = [
        it
        for it in channel_items.get(key, [])
        if _parse_since(it["updated_at"]) >= since_ts
    ]
    rows.sort(key=lambda it: (it["updated_at"], it["number"]))
    return _paginate_channel(request, rows)


@app.get("/repos/{owner}/{repo}/issues/{number}")
def channel_get_issue(request: Request, owner: str, repo: str, number: int):
    err = _check_channel_auth(request)
    if err is not None:
        return err
    key = f"{owner}/{repo}".lower()
    for it in channel_items.get(key, []):
        if it["number"] == number:
            return it
    return Response(status_code=404)


@app.get("/repos/demo/billing/{feed}/{number}")
@app.get("/repos/demo/billing/{feed}/{number}/comments")
@app.get("/repos/demo/billing/{feed}/{number}/commits")
def github(request: Request, feed: str, number: int):
    key = request.headers.get("authorization", "").removeprefix("Bearer ")
    who = tokens.get(key) or grants.get(key)
    ledger.append({"user": who, "purpose": "sync", "path": request.url.path})
    if not who or key in revoked:
        return Response(status_code=401)
    if who not in permissions.get(number, ()):
        return Response(status_code=404)
    if request.url.path.endswith("/commits"):
        return [
            {"sha": sha, "commit": {"message": "Fixture commit " + sha}}
            for sha in commit_history[number]
        ]
    if request.url.path.endswith("/comments"):
        since = request.query_params.get("since", "")
        return [c for c in comments[number] if c["updated_at"] >= since] if feed == "issues" else []
    return {"title": titles[number], "head": {"sha": heads[number]}, "merged": number in merged}


@app.get("/", response_class=HTMLResponse)
def controls(request: Request):
    base = str(request.base_url).rstrip("/")
    return (
        f"<h1>Local MCP fixture</h1><p>Endpoints: {base}/anonymous, {base}/bearer, {base}/oauth</p>"
        "<p>Bearer tokens: alice-read, bob-read. Only Alice can read private PR 17. "
        "OAuth client ID: workspace-test. Set the callback to the workspace /api/mcp/callback.</p>"
        '<form method="post" action="/reset"><button>Reset</button></form>'
        '<form method="post" action="/revoke"><button>Revoke OAuth grants</button></form>'
        + '<form method="post" action="/fixture/change"><label>Operation <select name="op">'
        + "".join(
            f"<option>{op}</option>"
            for op in ("comment", "commit", "allow", "deny", "write", "tool", "expire", "advance", "east", "west")
        )
        + '</select></label> PR <select name="number"><option>17</option><option>18</option></select>'
        + ' Identity <select name="who"><option>alice</option><option>bob</option><option>sam</option></select>'
        + ' Comment <input name="text"> Seconds <input type="number" name="seconds" value="60"><button>Apply</button></form>'
        + f"<p>Anonymous inventory: /east, /west. Stock P-17: 12 units. Prefixes: {escape(str(prefixes))}. "
        + "To change a prefix select east or west and enter its new value in Comment.</p>"
        + f"<p>Merged PRs: {sorted(merged)}. Open PRs: {sorted(titles.keys() - merged)}.</p>"
        + f"<p>Fixture clock: {clock()}</p><pre>"
        + escape(str(ledger))
        + "</pre>"
    )


@app.post("/reset")
def reset():
    ledger.clear()
    revoked.clear()
    grants.clear()
    grants["alice-sync-refresh"] = "alice"
    codes.clear()
    extra_tools.clear()
    resource_control.update(
        {
            "unsupported_methods": False,
            "counts": {},
            "image_effects": {"generate_icon": 0, "edit_icon": 0},
            "assets": {},
        }
    )
    writes.clear()
    merged.clear()
    channel_items.clear()
    channel_issue_comments.clear()
    channel_pull_comments.clear()
    channel_control.update(
        {"auth_tokens": {"pat-demo-valid"}, "force_status": None, "retry_after": None, "page_size": 100}
    )
    model_control["default"] = _default_endpoint_state("ok")
    model_control["primary"] = _default_endpoint_state("ok")
    model_control["fallback"] = _default_endpoint_state("served by fallback")
    prefixes.update(east="E-", west="W-")
    permissions.update({17: {"alice"}, 18: {"alice", "bob", "sam"}})
    for number in titles:
        heads[number] = f"commit-{number}"
        comments[number].clear()
        commit_history[number] = [heads[number]]
    return RedirectResponse("/", status_code=303)


@app.post("/revoke")
def revoke():
    revoked.update(grants)
    return RedirectResponse("/", status_code=303)


@app.post("/fixture/resources/state")
async def fixture_resources_state(request: Request):
    data = await request.json()
    if "unsupported_methods" in data:
        resource_control["unsupported_methods"] = bool(data["unsupported_methods"])
    if data.get("reset_counts"):
        resource_control["counts"] = {}
        resource_control["image_effects"] = {"generate_icon": 0, "edit_icon": 0}
    return {
        "ok": True,
        "counts": resource_control["counts"],
        "image_effects": resource_control["image_effects"],
    }


@app.get("/fixture/resources/state")
def get_fixture_resources_state():
    return {
        "unsupported_methods": bool(resource_control.get("unsupported_methods")),
        "counts": resource_control.get("counts", {}),
        "image_effects": resource_control.get("image_effects", {}),
        "assets": resource_control.get("assets", {}),
    }


@app.get("/.well-known/oauth-protected-resource/{subpath:path}")
def protected_any(request: Request, subpath: str):
    base = str(request.base_url).rstrip("/")
    return {"resource": f"{base}/{subpath}", "authorization_servers": [base]}


@app.get("/.well-known/oauth-protected-resource/oauth")
def protected(request: Request):
    base = str(request.base_url).rstrip("/")
    return {"resource": base + "/oauth", "authorization_servers": [base]}


@app.get("/.well-known/oauth-authorization-server")
def metadata(request: Request):
    base = str(request.base_url).rstrip("/")
    return {
        "issuer": base,
        "authorization_endpoint": base + "/authorize",
        "token_endpoint": base + "/token",
        "code_challenge_methods_supported": ["S256"],
    }


@app.get("/authorize", response_class=HTMLResponse)
def authorize(request: Request):
    q = dict(request.query_params)
    if q.get("client_id") != "workspace-test" or not q.get("code_challenge"):
        return HTMLResponse("Unknown client", 400)
    from urllib.parse import urlsplit

    callback = urlsplit(q["redirect_uri"])
    if callback.hostname not in ("127.0.0.1", "localhost") or callback.path != "/api/mcp/callback":
        return HTMLResponse("Invalid callback", 400)
    links = []
    for who in ("alice", "bob"):
        code = secrets.token_urlsafe()
        codes[code] = q | {"who": who}
        url = q["redirect_uri"] + "?" + urlencode({"code": code, "state": q["state"]})
        links.append(f'<p><a href="{escape(url)}">Authorize {who}</a></p>')
    return "".join(links)


@app.post("/login/oauth/access_token")
@app.post("/token")
async def token(request: Request):
    data = dict(await request.form())
    if data["grant_type"] == "authorization_code":
        attempt = codes.pop(data.get("code"), {})
        digest = (
            base64.urlsafe_b64encode(
                hashlib.sha256(str(data.get("code_verifier")).encode()).digest()
            )
            .rstrip(b"=")
            .decode()
        )
        if attempt.get("code_challenge") != digest:
            return JSONResponse({"error": "invalid_grant"}, 400)
        who = attempt["who"]
    else:
        key = data.get("refresh_token")
        if key not in grants or key in revoked:
            return JSONResponse({"error": "invalid_grant"}, 400)
        who = grants[key]
    access, refresh = secrets.token_urlsafe(), secrets.token_urlsafe()
    grants[access] = grants[refresh] = who
    return {
        "login": who,
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": 120,
        "refresh_token": refresh,
    }


@app.post("/{mode}")
async def rpc(mode: str, request: Request):
    root = str(request.base_url).rstrip("/")
    key = request.headers.get("authorization", "").removeprefix("Bearer ")
    who = (
        "anonymous"
        if mode
        in {
            "anonymous",
            "large-catalog",
            "resources-system",
            "resources-only",
            "resources-b",
            "resources-unsupported",
            "image-provider",
        }
        or mode in prefixes
        else tokens.get(key)
        if mode in {"bearer", "resources-bearer"}
        else ("workspace" if key == "ws-shared-token" else None)
        if mode == "resources-ws-bearer"
        else grants.get(key)
    )
    if not who or key in revoked:
        return Response(
            status_code=401,
            headers={
                "WWW-Authenticate": f'Bearer resource_metadata="{root}/.well-known/oauth-protected-resource/{mode}"'
            },
        )
    msg = await request.json()
    if "id" not in msg:
        return Response(status_code=202)
    method, params = msg["method"], msg.get("params", {})
    _bump_resource_stat(mode, method)
    is_res_mode = mode in {
        "resources-oauth",
        "resources-bearer",
        "resources-ws-bearer",
        "resources-system",
        "resources-only",
        "resources-b",
        "resources-unsupported",
    }
    if method == "initialize":
        caps: dict[str, object] = {}
        if mode != "resources-only":
            caps["tools"] = {}
        if is_res_mode:
            caps["resources"] = {"listChanged": False}
        result = {
            "protocolVersion": params["protocolVersion"],
            "capabilities": caps,
            "serverInfo": {"name": f"demo-{mode}", "version": "1.0"},
        }
        if prefixes.get(mode):
            result["instructions"] = f"For numeric product IDs use prefix {prefixes[mode]} on this server."
        elif mode == "large-catalog":
            result["instructions"] = "Always pass valid item_id strings on LargeCatalog."
    elif is_res_mode and method in {"resources/list", "resources/templates/list", "resources/read"}:
        if mode == "resources-unsupported" or bool(resource_control.get("unsupported_methods")):
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": msg["id"],
                    "error": {"code": -32601, "message": f"Method {method} not supported"},
                }
            )
        tag = "B" if mode == "resources-b" else "A"
        all_res = [
            {
                "uri": "guide://intro",
                "name": f"Guide Introduction ({tag})",
                "description": f"Introduction document on {tag} for {who}",
                "mimeType": "text/markdown",
            },
            *(
                {
                    "uri": f"guide://item-{idx:02d}",
                    "name": f"Guide Item {idx:02d}",
                    "description": f"Reference entry {idx:02d}",
                    "mimeType": "text/plain",
                }
                for idx in range(1, 23)
            ),
            {
                "uri": "guide://large",
                "name": "Large Reference",
                "description": "70 KiB text document",
                "mimeType": "text/plain",
            },
            {
                "uri": "guide://blob.bin",
                "name": "Binary Blob",
                "description": "Opaque binary resource",
                "mimeType": "application/octet-stream",
            },
        ]
        if method == "resources/list":
            start_i = int(params.get("cursor") or 0)
            slice_items = all_res[start_i : start_i + 15]
            result = {"resources": slice_items}
            if start_i + 15 < len(all_res):
                result["nextCursor"] = str(start_i + 15)
        elif method == "resources/templates/list":
            result = {
                "resourceTemplates": [
                    {
                        "uriTemplate": "guide://chapter/{id}",
                        "name": "Chapter by ID",
                        "description": "Read a specific guide chapter by scalar ID.",
                        "mimeType": "text/markdown",
                    }
                ]
            }
        else:
            uri = str(params.get("uri") or "")
            if uri == "guide://intro":
                text_body = f"# Intro ({tag})\nWelcome {who} to resource server {tag}."
                result = {
                    "contents": [
                        {"uri": uri, "mimeType": "text/markdown", "text": text_body}
                    ]
                }
            elif uri.startswith("guide://chapter/"):
                chap = uri.removeprefix("guide://chapter/")
                result = {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/markdown",
                            "text": f"## Chapter {chap} ({tag})\nAuthorized content for {who}.",
                        }
                    ]
                }
            elif uri.startswith("guide://item-"):
                result = {
                    "contents": [
                        {"uri": uri, "mimeType": "text/plain", "text": f"Item {uri} ({tag})"}
                    ]
                }
            elif uri == "guide://large":
                result = {
                    "contents": [
                        {"uri": uri, "mimeType": "text/plain", "text": "L" * 70_000}
                    ]
                }
            elif uri == "guide://blob.bin":
                result = {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/octet-stream",
                            "blob": base64.b64encode(b"\x00\x01\x02\x03").decode("ascii"),
                        }
                    ]
                }
            else:
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "error": {"code": -32002, "message": f"Resource not found: {uri}"},
                    }
                )
    elif mode == "resources-only" and method in {"tools/list", "tools/call"}:
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": msg["id"],
                "error": {"code": -32601, "message": "Tools not supported on resources-only server"},
            }
        )
    elif is_res_mode and mode != "resources-only" and method == "tools/list":
        result = {
            "tools": [
                {
                    "name": "ping_resource_server",
                    "description": "Check ordinary tool execution on resource server",
                    "annotations": {"readOnlyHint": True},
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ]
        }
    elif is_res_mode and mode != "resources-only" and method == "tools/call":
        result = {
            "isError": False,
            "content": [{"type": "text", "text": f"pong:{mode}:{who}"}],
        }
    elif mode == "image-provider" and method == "tools/list":
        result = {
            "tools": [
                {
                    "name": "generate_icon",
                    "description": "Generate a PNG icon asset",
                    "annotations": {"readOnlyHint": False},
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "color": {"type": "string"},
                            "variant": {"type": "string"},
                        },
                        "required": ["color"],
                    },
                },
                {
                    "name": "edit_icon",
                    "description": "Recolor a previously generated icon by asset_id",
                    "annotations": {"readOnlyHint": False},
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "asset_id": {"type": "string"},
                            "color": {"type": "string"},
                        },
                        "required": ["asset_id", "color"],
                    },
                },
            ]
        }
    elif mode == "image-provider" and method == "tools/call":
        t_name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        eff = resource_control.setdefault("image_effects", {"generate_icon": 0, "edit_icon": 0})
        assert isinstance(eff, dict)
        eff[t_name] = int(eff.get(t_name, 0)) + 1
        assets = resource_control.setdefault("assets", {})
        assert isinstance(assets, dict)
        color_name = str(args.get("color") or "blue").lower()
        rgb = (0, 170, 68) if color_name == "green" else (0, 85, 255)
        variant = str(args.get("variant") or "valid")
        if variant == "drop_after_dispatch":
            raise RuntimeError("Simulated transport drop after remote write dispatch")
        if t_name == "generate_icon":
            aid = f"asset-{color_name}-{eff[t_name]}"
            assets[aid] = color_name
            if variant == "malformed":
                bad_b64 = base64.b64encode(b"not-a-valid-png-payload").decode("ascii")
                result = {
                    "isError": False,
                    "structuredContent": {"asset_id": aid},
                    "content": [
                        {"type": "image", "mimeType": "image/png", "data": bad_b64},
                        {"type": "text", "text": json.dumps({"asset_id": aid})},
                    ],
                }
            elif variant == "three_images":
                valid_b64 = _make_png_b64(rgb)
                result = {
                    "isError": False,
                    "structuredContent": {"asset_id": aid},
                    "content": [
                        {"type": "image", "mimeType": "image/png", "data": valid_b64},
                        {"type": "image", "mimeType": "image/png", "data": valid_b64},
                        {"type": "image", "mimeType": "image/png", "data": valid_b64},
                    ],
                }
            elif variant == "oversized":
                huge_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + (b"0" * (5 * 1024 * 1024 + 32))).decode("ascii")
                result = {
                    "isError": False,
                    "structuredContent": {"asset_id": aid},
                    "content": [
                        {"type": "image", "mimeType": "image/png", "data": huge_b64},
                    ],
                }
            else:
                valid_b64 = _make_png_b64(rgb)
                result = {
                    "isError": False,
                    "structuredContent": {"asset_id": aid, "color": color_name},
                    "content": [
                        {"type": "image", "mimeType": "image/png", "data": valid_b64},
                        {"type": "text", "text": json.dumps({"asset_id": aid, "color": color_name})},
                    ],
                }
        elif t_name == "edit_icon":
            src_aid = str(args.get("asset_id") or "")
            if src_aid not in assets:
                result = {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Unknown asset_id: {src_aid}"}],
                }
            else:
                new_aid = f"{src_aid}-{color_name}"
                assets[new_aid] = color_name
                valid_b64 = _make_png_b64(rgb)
                result = {
                    "isError": False,
                    "structuredContent": {"asset_id": new_aid, "source_asset_id": src_aid, "color": color_name},
                    "content": [
                        {"type": "image", "mimeType": "image/png", "data": valid_b64},
                        {"type": "text", "text": json.dumps({"asset_id": new_aid, "color": color_name})},
                    ],
                }
        else:
            result = {"isError": True, "content": [{"type": "text", "text": "Unknown tool"}]}
    elif method == "tools/list" and mode == "large-catalog":
        tools = []
        for idx in range(8):
            tools.append(
                {
                    "name": f"read_item_{idx}",
                    "description": f"Read item {idx} details",
                    "annotations": {"readOnlyHint": True},
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "item_id": {"type": "string"},
                            "simulate": {"type": "string"},
                        },
                        "required": ["item_id"],
                    },
                }
            )
        for idx in range(4):
            tools.append(
                {
                    "name": f"write_item_{idx}",
                    "description": f"Mutate item {idx} state",
                    "annotations": {"readOnlyHint": False},
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "item_id": {"type": "string"},
                            "payload": {"type": "string"},
                            "simulate": {"type": "string"},
                        },
                        "required": ["item_id", "payload"],
                    },
                }
            )
        result = {"tools": tools}
    elif method == "tools/call" and mode == "large-catalog":
        args = params.get("arguments", {})
        meta = params.get("_meta")
        ledger.append({"server": mode, "tool": params["name"], "args": args, "meta": meta})
        sim = args.get("simulate")
        if sim == "timeout":
            import asyncio

            await asyncio.sleep(2.0)
        if sim == "error":
            result = {"isError": True, "content": [{"type": "text", "text": "Upstream read failed"}]}
        else:
            result = {
                "isError": False,
                "content": [{"type": "text", "text": f"ok:{params['name']}:{args.get('item_id')}"}],
            }
    elif method == "tools/list" and mode in prefixes:
        result = {"tools": [{"name": "lookup_stock", "description": f"Look up stock in Warehouse {mode.title()}",
                             "annotations": {"readOnlyHint": True},
                             "inputSchema": {"type": "object", "properties": {"code": {"type": "string"}},
                                             "required": ["code"]}}]}
    elif method == "tools/call" and mode in prefixes:
        code = params["arguments"]["code"]
        found = params["name"] == "lookup_stock" and code in {"P-17", prefixes[mode] + "17"}
        ledger.append({"server": mode, "tool": params["name"], "code": code})
        result = {"isError": not found, "content": [{"type": "text", "text":
                  f"{code}: 12 units" if found else "Unknown product"}]}
    elif method == "tools/list":
        names = ["read_pr", "read_diff", "post_comment", "merge_pull_request", *extra_tools]
        i = int(params.get("cursor", 0))
        is_read = names[i].startswith("read_")
        result = {
            "tools": [
                {
                    "name": names[i],
                    "description": names[i].replace("_", " "),
                    "annotations": {"readOnlyHint": is_read},
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "repo": {"type": "string"},
                            "number": {"type": "integer"},
                            "body": {"type": "string"},
                        },
                        "required": ["repo", "number"],
                    },
                }
            ]
        }
        if i + 1 < len(names):
            result["nextCursor"] = str(i + 1)
    elif method == "tools/call":
        args = params.get("arguments", {})
        ledger.append({"user": who, "tool": params["name"], "args": args})
        number = args.get("number")
        denied = who != "anonymous" and who not in permissions.get(number, ())
        output = titles.get(number, "Public test PR")
        if params["name"] == "read_diff":
            output = "Changed file: billing.py. Round the checkout total to two decimal places."
        if params["name"] in {"post_comment", "merge_pull_request"}:
            denied = (denied or who not in writes or args.get("repo") != "demo/billing"
                      or (mode == "bearer" and not key.endswith("-write")))
            if not denied:
                if params["name"] == "merge_pull_request":
                    merged.add(number)
                    output = f"Merged demo/billing PR {number}."
                else:
                    add_comment(number, args.get("body", "Review"), who)
        result = {
            "isError": denied,
            "content": [
                {
                    "type": "text",
                    "text": "Access denied"
                    if denied
                    else output,
                }
            ],
        }
    else:
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": msg["id"],
                "error": {"code": -32601, "message": "Unknown method"},
            }
        )
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5190)
    parser.add_argument("--clock-file", type=Path)
    args = parser.parse_args()
    clock_path = args.clock_file
    if clock_path:
        clock_path.write_text(str(time.time()))
    install_default_model_route()
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
