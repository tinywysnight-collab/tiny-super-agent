import argparse
import asyncio
import os
import signal
import ssl
from contextlib import AsyncExitStack, suppress
from getpass import getpass
from pathlib import Path

import httpx
import uvicorn

from . import deployment, health
from .api import create_app
from .channels import ChannelPoller
from .runtime import Adapter, ChatModel, Worker, WorkerHeartbeatDaemon
from .store import Settings, Store
from .watchdog import parse_worker_watchdog_mode
from .web_fetch import parse_worker_web_dns_mode
from .worker_plugins import WorkerPlugins, WorkerService, protect_worker_environment


async def work(store: Store) -> None:
    from langchain.agents.middleware import TracePolicy, configure_trace_policy, omit_payload

    configure_trace_policy(TracePolicy(process_inputs=omit_payload))
    worker_watchdog_mode = parse_worker_watchdog_mode()
    parse_worker_web_dns_mode()
    draining = asyncio.Event()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    async with AsyncExitStack() as stack:
        timeout = httpx.Timeout(150, connect=12)
        http = await stack.enter_async_context(
            httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False)
        )
        worker_id = os.getenv("AGENTOS_WORKER_ID", "")
        token = os.getenv("AGENTOS_WORKER_TOKEN", "")
        service = None
        plugins = None
        if worker_id or token:
            protect_worker_environment()
            plugins = WorkerPlugins(
                Path(os.getenv("AGENTOS_PLUGIN_DIR", f".agentos/plugins/{worker_id}")),
                legacy_search_digest=store.legacy_search_digest,
            )
            distribution = http
            if deployment.deployed():
                context = ssl.create_default_context(cafile=os.environ["AGENTOS_API_CA_FILE"])
                distribution = await stack.enter_async_context(
                    httpx.AsyncClient(timeout=timeout, verify=context, trust_env=False)
                )
            service = WorkerService(
                distribution,
                plugins,
                os.getenv("AGENTOS_API_URL", "http://127.0.0.1:5184"),
                worker_id,
                token,
            )
        hb_daemon = WorkerHeartbeatDaemon(
            store,
            worker_id=service.worker_id if service else "",
            instance=service.instance if service else "",
            managed=service is not None,
            watchdog_mode=worker_watchdog_mode,
            interval_seconds=3 if deployment.deployed() else 15,
        )
        drain_tasks: set[asyncio.Task[None]] = set()

        def _request_drain() -> None:
            if not draining.is_set():
                draining.set()
                t = loop.create_task(asyncio.to_thread(hb_daemon.begin_drain))
                drain_tasks.add(t)
                t.add_done_callback(drain_tasks.discard)
            else:
                stop.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(_request_drain))

        adapter = Adapter(http, plugins)
        worker = Worker(
            store,
            ChatModel(http, plugins.definitions if plugins else None),
            adapter.call,
        )
        identity = (service.worker_id, service.instance) if service else None

        def available() -> bool:
            return (
                not draining.is_set()
                and not stop.is_set()
                and (not deployment.deployed() or hb_daemon.fresh)
                and (service is None or service.can_work())
            )

        async with asyncio.TaskGroup() as tasks:
            if deployment.deployed():
                tasks.create_task(health.record_status(stop, available))
            from .sandbox_projects import capable_worker

            if capable_worker():
                from .sandbox_engine import serve as sandbox_reaper

                tasks.create_task(sandbox_reaper(store, stop))
            tasks.create_task(hb_daemon.serve(stop))
            tasks.create_task(ChannelPoller(store, http).serve(draining))
            if service:
                tasks.create_task(service.serve(stop))
            while not draining.is_set() and not stop.is_set():
                if available() and await worker.once(identity, heartbeat=hb_daemon):
                    continue
                try:
                    await asyncio.wait_for(draining.wait(), timeout=0.25)
                except TimeoutError:
                    pass
            draining.set()
            if drain_tasks:
                with suppress(Exception):
                    await asyncio.gather(*list(drain_tasks))
            stop.set()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5184)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve").add_argument("--port", type=int, default=argparse.SUPPRESS)
    commands.add_parser("worker")
    group = commands.add_parser("init").add_mutually_exclusive_group()
    for flag in ("bootstrap", "require-ready", "check-only", "migrate-generation-2"):
        group.add_argument("--" + flag, action="store_const", const=flag, dest="mode")
    commands.add_parser("add-member").add_argument("username")
    args = parser.parse_args()
    if args.command == "worker":
        parse_worker_watchdog_mode()
        parse_worker_web_dns_mode()
    mode = getattr(args, "mode", None)
    if deployment.deployed():
        try:
            deployment.validate(args.command, mode)
        except ValueError as exc:
            parser.error(str(exc))
    elif mode:
        parser.error("Initialization flags require deployment mode")
    store = Store(Settings.environment())
    try:
        if mode == "migrate-generation-2":
            store.migrate_generation_2()
            return
        if mode:
            store.initialize(bootstrap=mode == "bootstrap", check_only=mode == "check-only")
        else:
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
            from .api import validated_forwarded_allow_ips

            uvicorn.run(
                create_app(store),
                host=os.getenv("AGENTOS_HOST", "127.0.0.1"),
                port=args.port,
                access_log=False,
                forwarded_allow_ips=validated_forwarded_allow_ips(),
                ssl_certfile=os.getenv("AGENTOS_TLS_CERT_FILE"),
                ssl_keyfile=os.getenv("AGENTOS_TLS_KEY_FILE"),
            )
    except Exception as exc:
        if not deployment.deployed():
            raise
        parser.error(f"Deployment {args.command} failed ({type(exc).__name__})")
    finally:
        store.close()


if __name__ == "__main__":
    main()
