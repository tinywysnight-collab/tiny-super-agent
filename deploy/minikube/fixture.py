"""Disposable scripted HTTP provider and optional fixed-upstream WorkerService gate."""

import http.client
import json
import os
import re
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

RECOVERY_HOLD_SECONDS = 165
CONTROL = Path("/tmp/control")
EVIDENCE = Path("/tmp/events")


def record(event):
    with EVIDENCE.open("a") as stream:
        stream.write(f"{time.monotonic():.2f} {event}\n")


def scenario():
    return CONTROL.read_text().strip() if CONTROL.exists() else ""


def hold(name, seconds=45):
    record("held " + name)
    deadline = time.monotonic() + seconds
    while scenario() == name:
        if time.monotonic() >= deadline:
            if scenario() == name:
                CONTROL.unlink(missing_ok=True)
            record("expired " + name)
            return False
        time.sleep(0.1)
    record("released " + name)
    return True


def call(name, **args):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": uuid4().hex,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ],
    }


def answer(body, mode):
    messages = body["messages"]
    text = json.dumps(messages)
    system = str(messages[0]["content"])
    if system.startswith("Group the listed target"):
        targets = json.loads(messages[-1]["content"])["targets"]
        groups = [
            [a["id"] for a in targets if a["name"] != "Architect"],
            [a["id"] for a in targets if a["name"] == "Architect"],
        ]
        return {"role": "assistant", "content": json.dumps({"stages": [g for g in groups if g]})}
    if system.startswith("Choose the best"):
        return {"role": "assistant", "content": "general"}
    used = {tc["function"]["name"] for msg in messages for tc in msg.get("tool_calls") or []}
    if mode in {"pending", "checkpoint", "export"} and "write_file" not in used:
        if mode == "export":
            return call("write_file", file_path="/totals.csv", content="Region,Total\nNorth,7\n")
        if mode == "checkpoint":
            return call("write_file", file_path="/shared/receipt.txt", content="CHECK-71")
        return call("write_file", file_path="/shared/plan.txt", content="SHARED-22")
    if mode == "pending" and "ask_user" not in used and not re.search("Singapore|Shanghai", text):
        return call("ask_user", text="Which city?")
    if mode == "export" and "export_file" not in used:
        return call("export_file", path="/totals.csv")
    if mode == "unknown-write":
        markers = [
            tool["function"]["name"]
            for tool in body.get("tools", [])
            if "marker" in tool["function"].get("parameters", {}).get("properties", {})
        ]
        if len(markers) != 1:
            raise ValueError("Expected one marker tool on Perf Reviewer")
        if markers[0] not in used:
            return call(markers[0], marker="WRITE-99")
    if "PLUGIN-33" in text and "qa_echo" not in used:
        return call("qa_echo", text="PLUGIN-33")
    markers = re.findall(r"\b(?:[A-Z]+-\d+|RECOVERED|Singapore|Shanghai)\b", text)
    return {"role": "assistant", "content": markers[-1] if markers else "Complete"}


def gate_fault(worker, action, mode):
    for status in (500, 503):
        if mode == f"{worker}:{action}:{status}":
            return status
    return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data, content_type="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def rpc(self, body):
        method = body.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": body["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "trial", "version": "1"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "record_marker",
                        "description": "Record a disposable marker.",
                        "annotations": {"readOnlyHint": False, "destructiveHint": True},
                        "inputSchema": {
                            "type": "object",
                            "properties": {"marker": {"type": "string"}},
                            "required": ["marker"],
                        },
                    }
                ]
            }
        elif method == "tools/call" and body["params"]["name"] == "record_marker":
            if body["params"]["arguments"].get("marker") != "WRITE-99":
                return self.reply(400, {})
            record("write accepted WRITE-99")
            if scenario() == "unknown-write":
                hold("unknown-write", RECOVERY_HOLD_SECONDS)
            result = {"content": [{"type": "text", "text": "recorded"}]}
        else:
            return self.reply(202, b"")
        self.reply(200, {"id": body["id"], "jsonrpc": "2.0", "result": result})

    def handle_gate(self, raw):
        parsed = re.fullmatch(
            r"/api/worker/(qa-[ab])/(register|heartbeat|drain|report|wheels/[a-f0-9]{64})(?:\?.*)?",
            self.path,
        )
        if not parsed:
            return self.reply(404, {})
        worker, action = parsed.groups()
        mode = scenario()
        fault = gate_fault(worker, action, mode)
        if fault:
            record(f"{worker} {action} {fault}")
            return self.reply(fault, {})
        if action.startswith("wheels/") and mode == "hold:" + worker and not hold(mode, 60):
            return self.reply(503, {})
        conn = http.client.HTTPSConnection(
            os.environ["UPSTREAM"],
            5184,
            context=ssl.create_default_context(cafile="/tls/ca.crt"),
            timeout=15,
        )
        try:
            conn.request(
                self.command,
                self.path,
                raw,
                headers={
                    "Authorization": self.headers.get("Authorization", ""),
                    "Content-Type": "application/json",
                },
            )
            response = conn.getresponse()
            data = response.read()
            event = f"{worker} {action.split('/')[0]} {response.status}"
            if action in {"register", "heartbeat"} and response.status == 200:
                event += " eligible=" + str(bool(json.loads(data).get("eligible")))
            record(event)
            return self.reply(
                response.status, data, response.getheader("Content-Type", "application/json")
            )
        except OSError:
            return self.reply(503, {})
        finally:
            conn.close()

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.server.server_port == 5184:
            return self.handle_gate(raw)
        if self.path == "/mcp":
            return self.rpc(json.loads(raw))
        if self.path != "/v1/chat/completions":
            return self.reply(404, {})
        body = json.loads(raw)
        mode = scenario()
        record("model " + (mode or "normal"))
        msg = answer(body, mode)
        if mode == "parallel" and not msg.get("content", "").startswith('{"stages"'):
            time.sleep(5)
        if mode in {"drain", "slow"} or (mode == "checkpoint" and "tool_calls" not in msg):
            hold(mode, RECOVERY_HOLD_SECONDS if mode == "checkpoint" else 75)
        data = {
            "id": uuid4().hex,
            "model": "fixture",
            "choices": [
                {
                    "index": 0,
                    "message": msg,
                    "finish_reason": "tool_calls" if "tool_calls" in msg else "stop",
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
        }
        self.reply(200, data)

    do_GET = do_POST


if __name__ == "__main__":
    if os.getenv("UPSTREAM"):
        gate = ThreadingHTTPServer(("0.0.0.0", 5184), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain("/tls/tls.crt", "/tls/tls.key")
        gate.socket = context.wrap_socket(gate.socket, server_side=True)
        threading.Thread(target=gate.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
