"""Run inside the installed wheel's private interpreter. Uses only the standard library."""

import asyncio
import inspect
import json
import os
import re
import runpy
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


def _apply_resource_limits(
    cpu_limit: tuple[int, int] = (25, 30),
    memory_limit_bytes: int = 512 * 1024 * 1024,
) -> None:
    if sys.platform == "win32":
        return
    import resource
    import threading
    import time

    resource.setrlimit(resource.RLIMIT_CPU, cpu_limit)
    if sys.platform == "darwin":
        # Darwin rejects low address-space limits for processes with shared mappings.
        def check_memory() -> None:
            while True:
                if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > memory_limit_bytes:
                    os._exit(1)
                time.sleep(0.02)

        threading.Thread(target=check_memory, daemon=True).start()
    else:
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit_bytes, memory_limit_bytes))


def _parse_cli(argv: list[str]) -> tuple[tuple[int, int], int, list[str] | None]:
    cpu_limit = (25, 30)
    mem_limit = 512 * 1024 * 1024
    idx = 1
    while idx < len(argv):
        arg = argv[idx]
        if arg == "--cpu-limit" and idx + 1 < len(argv):
            soft_s, hard_s = argv[idx + 1].split(",", 1)
            cpu_limit = (int(soft_s), int(hard_s))
            idx += 2
        elif arg == "--memory-limit" and idx + 1 < len(argv):
            mem_limit = int(argv[idx + 1])
            idx += 2
        elif arg == "--run-module" and idx + 1 < len(argv):
            return cpu_limit, mem_limit, argv[idx + 1 :]
        else:
            break
    return cpu_limit, mem_limit, None


def main() -> None:
    cpu_limit, mem_limit, module_argv = _parse_cli(sys.argv)
    _apply_resource_limits(cpu_limit, mem_limit)
    if module_argv is not None:
        host_dir = os.path.dirname(os.path.abspath(__file__))
        sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != host_dir]
        mod = module_argv[0]
        sys.argv = [mod, *module_argv[1:]]
        runpy.run_module(mod, run_name="__main__", alter_sys=True)
        return
    req = json.load(sys.stdin)
    try:
        with redirect_stdout(sys.stderr):
            tools = load(req["package"])
            result: Any
            if "tool" in req:
                result = asyncio.run(tools[req["tool"]]["call"](req["args"]))
            else:
                result = [
                    {"id": name, **{k: spec[k] for k in ("label", "description", "parameters")}}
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
