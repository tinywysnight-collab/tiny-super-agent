"""Disposable loopback-only MCP/OAuth provider for manual and browser acceptance."""

import argparse
import base64
import hashlib
import secrets
import time
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from urllib.parse import urlencode

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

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
tokens = {
    f"{who}-{purpose}": who
    for who in ("alice", "bob", "sam")
    for purpose in ("read", "sync", "write")
}
grants["alice-sync-refresh"] = "alice"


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
    writes.clear()
    merged.clear()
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
        if mode in {"anonymous", "large-catalog"} or mode in prefixes
        else tokens.get(key)
        if mode == "bearer"
        else grants.get(key)
    )
    if not who or key in revoked:
        return Response(
            status_code=401,
            headers={
                "WWW-Authenticate": f'Bearer resource_metadata="{root}/.well-known/oauth-protected-resource/oauth"'
            },
        )
    msg = await request.json()
    if "id" not in msg:
        return Response(status_code=202)
    method, params = msg["method"], msg.get("params", {})
    if method == "initialize":
        result = {
            "protocolVersion": params["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "demo", "version": "1.0"},
        }
        if prefixes.get(mode):
            result["instructions"] = f"For numeric product IDs use prefix {prefixes[mode]} on this server."
        elif mode == "large-catalog":
            result["instructions"] = "Always pass valid item_id strings on LargeCatalog."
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
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
