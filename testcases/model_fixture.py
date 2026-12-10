"""Interactive, loopback-only Chat Completions fixture for manual acceptance."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = [t["function"]["name"] for t in request.get("tools", [])]
        print(f"model={request['model']} json={bool(request.get('response_format'))} tools={tools}", flush=True)
        while True:
            action, _, value = input("say TEXT | calls JSON | http STATUS > ").partition(" ")
            try:
                if action == "http" and 400 <= int(value) < 600:
                    self.send_error(int(value))
                    return
                if action == "say":
                    message = {"role": "assistant", "content": value}
                    break
                if action == "calls":
                    calls = [
                        {"id": uuid4().hex, "type": "function",
                         "function": {"name": call["name"], "arguments": json.dumps(call["args"])}}
                        for call in json.loads(value)
                    ]
                    message = {"role": "assistant", "content": "", "tool_calls": calls}
                    break
            except (ValueError, KeyError, TypeError):
                pass
            print("Use say, calls, or http with its value.")
        body = json.dumps({
            "id": uuid4().hex, "model": request["model"],
            "choices": [{"message": message, "finish_reason": "tool_calls" if action == "calls" else "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
        }, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5196)
    args = parser.parse_args()
    with HTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"Manual model fixture: http://127.0.0.1:{args.port}/v1", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
