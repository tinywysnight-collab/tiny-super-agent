import argparse
import asyncio
import json
import os
import signal
from getpass import getpass
from pathlib import Path

import httpx
import uvicorn

from .api import create_app
from .channels import ChannelPoller
from .runtime import Adapter, ChatModel, Worker
from .sqlite_import import import_sqlite_workspace
from .store import Settings, Store
from .worker_plugins import WorkerPlugins, WorkerService


async def work(store: Store) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    async with httpx.AsyncClient(timeout=httpx.Timeout(150, connect=12)) as http:
        worker_id = os.getenv("AGENTOS_WORKER_ID", "")
        token = os.getenv("AGENTOS_WORKER_TOKEN", "")
        service = None
        plugins = None
        if worker_id or token:
            plugins = WorkerPlugins(
                Path(os.getenv("AGENTOS_PLUGIN_DIR", f".agentos/plugins/{worker_id}")),
                legacy_search_digest=store.legacy_search_digest,
            )
            service = WorkerService(
                http,
                plugins,
                os.getenv("AGENTOS_API_URL", "http://127.0.0.1:5184"),
                worker_id,
                token,
            )
        adapter = Adapter(http, plugins)
        worker = Worker(
            store,
            ChatModel(http, plugins.definitions if plugins else None),
            adapter.call,
        )
        identity = (service.worker_id, service.instance) if service else None
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(ChannelPoller(store, http).serve(stop))
            if service:
                tasks.create_task(service.serve(stop))
            while not stop.is_set():
                if (not service or service.eligible) and await worker.once(identity):
                    continue
                try:
                    await asyncio.wait_for(stop.wait(), timeout=0.25)
                except TimeoutError:
                    pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5184)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve").add_argument("--port", type=int, default=argparse.SUPPRESS)
    commands.add_parser("worker")
    commands.add_parser("init")
    commands.add_parser("add-member").add_argument("username")
    commands.add_parser("import-sqlite").add_argument("sqlite_path", type=Path)
    args = parser.parse_args()
    store = Store(Settings.environment())
    try:
        if args.command == "import-sqlite":
            summary = import_sqlite_workspace(store, args.sqlite_path)
            print(json.dumps(summary, sort_keys=True))
            return
        store.initialize()
        if args.command == "add-member":
            password = os.getenv("AGENTOS_MEMBER_PASSWORD") or getpass("New member password: ")
            try:
                store.add_member(args.username, password)
            except ValueError as exc:
                parser.error(str(exc))
        elif args.command == "worker":
            asyncio.run(work(store))
        elif args.command == "serve":
            uvicorn.run(
                create_app(store),
                host=os.getenv("AGENTOS_HOST", "127.0.0.1"),
                port=args.port,
                access_log=False,
            )
    finally:
        store.close()


if __name__ == "__main__":
    main()
