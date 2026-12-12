"""Run inside the installed wheel's private interpreter. Uses only the standard library."""

import asyncio
import inspect
import json
import os
import re
import sys
from contextlib import redirect_stdout
from importlib.metadata import distribution
from typing import Any


class InvalidPlugin(ValueError):
    pass


def load(package: str) -> dict[str, dict[str, Any]]:
    tools = {}
    for entry in distribution(package).entry_points.select(group="agentos.tools"):
        try:
            spec = entry.load()
            if not isinstance(spec, dict) or not all(
                isinstance(spec.get(field), str) and spec[field].strip()
                for field in ("label", "description")
            ):
                raise ValueError("invalid metadata")
            if spec["parameters"]["type"] != "object" or not inspect.iscoroutinefunction(
                spec["call"]
            ):
                raise ValueError("expected object schema and async callable")
            if "read_only" in spec and not isinstance(spec["read_only"], bool):
                raise ValueError("expected boolean read_only")
            inspect.signature(spec["call"]).bind({})
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", entry.name) or entry.name in tools:
                raise ValueError("invalid or duplicate ID")
            tools[entry.name] = spec
        except Exception as exc:
            raise InvalidPlugin(
                f"Invalid agentos.tools entry {entry.name} ({type(exc).__name__})"
            ) from exc
    if not tools:
        raise InvalidPlugin("Wheel has no agentos.tools entry points")
    return tools


def main() -> None:
    req = json.load(sys.stdin)
    os.environ.pop("AGENTOS_TOOL_IDEMPOTENCY_KEY", None)
    if req.get("dispatch_key"):
        os.environ["AGENTOS_TOOL_IDEMPOTENCY_KEY"] = req["dispatch_key"]
    try:
        with redirect_stdout(sys.stderr):
            tools = load(req["package"])
            result: Any
            if "tool" in req:
                result = asyncio.run(tools[req["tool"]]["call"](req["args"]))
            else:
                result = [
                    {"id": name, **{k: spec[k] for k in ("label", "description", "parameters", "read_only") if k in spec}}
                    for name, spec in sorted(tools.items())
                ]
            output = json.dumps({"result": result}, allow_nan=False)
    except InvalidPlugin as exc:
        output = json.dumps({"error": str(exc)})
    except Exception as exc:  # noqa: BLE001 - third-party exceptions terminate at the process boundary
        output = json.dumps({"error": f"Plugin failed ({type(exc).__name__})"})
    print(output)


if __name__ == "__main__":
    main()
