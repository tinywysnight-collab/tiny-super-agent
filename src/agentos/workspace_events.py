"""Notify connected workspace windows of persisted conversation updates and live encrypted trace frames."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import Any

import httpx
import psycopg
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from psycopg import sql
from psycopg.rows import dict_row

from . import channels, model_connections
from .db import is_transient_db_error, validate_identifier
from .rollouts import Rollouts
from .store import Problem, Store
from .store_auth_agents import _LAST_LIVE_AUTH_TTL_CAP
from .telemetry import decrypt_live_frame, live_notify_channel

LOG = logging.getLogger(__name__)
Revision = tuple[int, int]
MAX_LIVE_QUEUE_SIZE = 2048
LIVE_AUTH_CACHE_TTL_SECONDS = 2.0
MAX_LIVE_AUTH_CACHE_ENTRIES = 2048


@dataclass(eq=False)
class ClientSubscription:
    token_digest: str
    ws: str
    want_live_trace: bool = False
    live_thread_id: str | None = None
    closed: bool = False
    updates: asyncio.Queue[Revision | None] = field(
        default_factory=lambda: asyncio.Queue(maxsize=1)
    )
    live_queue: asyncio.Queue[tuple[dict[str, str], dict[str, Any]]] = field(
        default_factory=asyncio.Queue
    )


def _filter_live_queue(
    queue: asyncio.Queue[tuple[dict[str, str], dict[str, Any]]],
    keep_pred: Any,
) -> None:
    retained: list[tuple[dict[str, str], dict[str, Any]]] = []
    while not queue.empty():
        try:
            item = queue.get_nowait()
        except asyncio.QueueEmpty:
            break
        if keep_pred(item[0], item[1]):
            retained.append(item)
    for item in retained:
        queue.put_nowait(item)


def _clear_live_queue(queue: asyncio.Queue[tuple[dict[str, str], dict[str, Any]]]) -> None:
    while not queue.empty():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            break


def rev_notify_channel(schema: str) -> str:
    """Derive the PostgreSQL LISTEN/NOTIFY channel identifier for workspace commit wakeups."""
    return "agentos_rev_" + hashlib.sha256(schema.encode("utf-8")).hexdigest()[:16]


def _current_channel_map_stamp() -> tuple[str, int, int, int]:
    path_obj = channels._channel_map_path()
    raw_path = str(path_obj)
    try:
        st = os.stat(path_obj)
        return (raw_path, st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return (raw_path, -1, 0, 0)


class WorkspaceEvents:
    def __init__(self, store: Store):
        self.store = store
        self.rollouts = Rollouts(store)
        self.clients: set[ClientSubscription] = set()
        self._commit_wakeups: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self._live_auth_lock = threading.Lock()
        self._live_auth_cache: dict[tuple[str, str, str, str, str], float] = {}
        self._live_auth_stamp: tuple[int, tuple[str, int, int, int]] = (
            store._live_auth_epoch,
            _current_channel_map_stamp(),
        )
        self._latest_run_attempt: dict[str, tuple[int, str]] = {}

    def _trigger_commit_wakeup(self) -> None:
        with self._live_auth_lock:
            self._live_auth_cache.clear()
        current_loop: asyncio.AbstractEventLoop | None = None
        with suppress(RuntimeError):
            current_loop = asyncio.get_running_loop()
        for loop, wakeup in list(self._commit_wakeups):
            if loop.is_closed():
                self._commit_wakeups.discard((loop, wakeup))
                continue
            if loop is current_loop:
                wakeup.set()
            else:
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(wakeup.set)

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        aux_http = httpx.AsyncClient(trust_env=False)
        app.state.aux_http = aux_http
        listen_ready = asyncio.Event()
        try:
            async with asyncio.TaskGroup() as group:
                sampler = group.create_task(self.poll_commits())
                listener = group.create_task(self.listen_live_traces(listen_ready))
                try:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(listen_ready.wait(), timeout=2.0)
                    yield
                finally:
                    sampler.cancel()
                    listener.cancel()
        finally:
            app.state.aux_http = None
            routed_tr = model_connections.wrap_model_transport(aux_http._transport)
            await aux_http.aclose()
            with suppress(Exception):
                await routed_tr.aclose()

    async def _push_revisions_to_snapshot(self, snapshot: list[ClientSubscription]) -> None:
        if not snapshot:
            return
        sessions = tuple({sub.token_digest for sub in snapshot})
        revisions = await asyncio.to_thread(self.store.session_revisions, sessions)
        catalog = await asyncio.to_thread(self.rollouts.revision)
        for sub in snapshot:
            if not sub.updates.empty():
                with suppress(asyncio.QueueEmpty):
                    sub.updates.get_nowait()
            task_revision = revisions.get(sub.token_digest)
            sub.updates.put_nowait(
                None
                if task_revision is None
                else (task_revision, catalog if sub.ws == "workspace" else 0)
            )

    async def poll_commits(self) -> None:
        loop = asyncio.get_running_loop()
        wakeup = asyncio.Event()
        wakeup.set()
        entry = (loop, wakeup)
        self._commit_wakeups.add(entry)
        try:
            while True:
                try:
                    await asyncio.wait_for(wakeup.wait(), timeout=2.0)
                except TimeoutError:
                    pass
                wakeup.clear()
                if not self.clients:
                    continue
                await asyncio.sleep(0.01)
                wakeup.clear()
                snapshot = list(self.clients)
                if not snapshot:
                    continue
                try:
                    await self._push_revisions_to_snapshot(snapshot)
                except Exception as exc:
                    if not is_transient_db_error(exc):
                        raise
                    await asyncio.sleep(0.5)
                    wakeup.set()
        finally:
            self._commit_wakeups.discard(entry)

    async def listen_live_traces(
        self,
        listen_ready: asyncio.Event | None = None,
    ) -> None:
        """Maintain a dedicated autocommit LISTEN connection for live trace frames and commit wakeups."""
        live_channel = validate_identifier(live_notify_channel(self.store.db.schema))
        rev_channel = validate_identifier(rev_notify_channel(self.store.db.schema))
        while True:
            try:
                conn = await psycopg.AsyncConnection.connect(
                    self.store.db.dsn,
                    autocommit=True,
                    row_factory=dict_row,
                )
                async with conn:
                    await conn.execute("SET TIME ZONE 'UTC'", prepare=False)
                    await conn.execute(
                        sql.SQL("LISTEN {ch}").format(ch=sql.Identifier(live_channel))
                    )
                    await conn.execute(
                        sql.SQL("LISTEN {ch}").format(ch=sql.Identifier(rev_channel))
                    )
                    self._trigger_commit_wakeup()
                    if listen_ready is not None:
                        listen_ready.set()
                    async for notify in conn.notifies():
                        if notify.channel == rev_channel:
                            self._trigger_commit_wakeup()
                        else:
                            await self.handle_raw_notification(notify.payload)
            except asyncio.CancelledError:
                raise
            except (psycopg.Error, OSError) as exc:
                if listen_ready is not None:
                    listen_ready.set()
                LOG.debug("Live trace LISTEN connection restarting: %s", exc)
                await asyncio.sleep(0.5)

    async def handle_raw_notification(self, raw_payload: str) -> None:
        """Authenticate and decrypt a schema-scoped `pg_notify` payload and enqueue onto workspace subscribers."""
        fernet_key = self.store._obs_fernet_key
        if fernet_key is None:
            fernet_key = await asyncio.to_thread(self.store.observability_fernet_key)
        if fernet_key is None:
            return
        frame = decrypt_live_frame(fernet_key, self.store.db.schema, raw_payload)
        if frame is None:
            return
        ws = str(frame.get("ws") or "")
        task_id = str(frame.get("task") or "")
        thread_id = str(frame.get("thread_id") or "")
        run_id = str(frame.get("run") or "")
        lease = str(frame.get("lease") or "")
        if not (ws and task_id and run_id and lease):
            return
        try:
            attempt_num = int(frame.get("attempt") or 0)
        except (TypeError, ValueError):
            attempt_num = 0
        frame_kind = str(frame.get("kind") or "")
        stale_notification = False
        with self._live_auth_lock:
            prev_att = self._latest_run_attempt.get(run_id)
            if prev_att is not None and (
                attempt_num < prev_att[0]
                or (
                    attempt_num == prev_att[0]
                    and prev_att[1] != lease
                    and frame_kind != "attempt_reset"
                )
            ):
                for ck in [
                    k for k in self._live_auth_cache if k[3] == run_id and k[4] == lease
                ]:
                    self._live_auth_cache.pop(ck, None)
                stale_notification = True
            elif frame_kind == "run_end":
                self._latest_run_attempt.pop(run_id, None)
                for ck in [k for k in self._live_auth_cache if k[3] == run_id]:
                    self._live_auth_cache.pop(ck, None)
            elif frame_kind == "attempt_reset" or prev_att is None or attempt_num > prev_att[0]:
                if prev_att is not None and prev_att[1] != lease:
                    for ck in [
                        k for k in self._live_auth_cache if k[3] == run_id and k[4] != lease
                    ]:
                        self._live_auth_cache.pop(ck, None)
                if (
                    run_id not in self._latest_run_attempt
                    and len(self._latest_run_attempt) >= MAX_LIVE_AUTH_CACHE_ENTRIES
                ):
                    self._latest_run_attempt.pop(next(iter(self._latest_run_attempt)), None)
                self._latest_run_attempt[run_id] = (attempt_num, lease)
        if stale_notification:
            return

        meta = {
            "ws": ws,
            "task": task_id,
            "thread_id": thread_id,
            "run": run_id,
            "lease": lease,
        }
        public_frame = {
            k: v for k, v in frame.items() if k not in ("schema", "lease")
        }

        active_clients = [
            c
            for c in self.clients
            if c.want_live_trace
            and c.ws == ws
            and (
                c.live_thread_id is None
                or (thread_id != "" and c.live_thread_id == thread_id)
            )
        ]
        if frame.get("kind") == "attempt_reset":
            # Immediately purge any already-queued frames from older attempts on this Run!
            for sub in active_clients:
                _filter_live_queue(
                    sub.live_queue,
                    lambda m, _f, r=run_id, l_new=lease: not (
                        m["run"] == r and m["lease"] != l_new
                    ),
                )

        for sub in active_clients:
            if sub.live_queue.qsize() >= MAX_LIVE_QUEUE_SIZE:
                with suppress(asyncio.QueueEmpty):
                    sub.live_queue.get_nowait()
            sub.live_queue.put_nowait((meta, public_frame))

    def _sync_live_auth_stamp_locked(self) -> None:
        cur_stamp = (self.store._live_auth_epoch, _current_channel_map_stamp())
        if cur_stamp != self._live_auth_stamp:
            self._live_auth_cache.clear()
            self._live_auth_stamp = cur_stamp

    def _peek_cached_live_auth(
        self,
        sub: ClientSubscription,
        meta: dict[str, str],
    ) -> bool:
        cache_key = (
            sub.token_digest,
            sub.ws,
            meta["task"],
            meta["run"],
            meta["lease"],
        )
        now_mono = time.monotonic()
        with self._live_auth_lock:
            self._sync_live_auth_stamp_locked()
            known_att = self._latest_run_attempt.get(meta["run"])
            if known_att is not None and known_att[1] != meta["lease"]:
                self._live_auth_cache.pop(cache_key, None)
                return False
            exp = self._live_auth_cache.get(cache_key)
            if exp is None:
                return False
            if now_mono < exp:
                return True
            self._live_auth_cache.pop(cache_key, None)
            return False

    def _remember_live_auth_ok(
        self,
        sub: ClientSubscription,
        meta: dict[str, str],
        *,
        ttl_cap: float | None = None,
    ) -> None:
        eff_ttl = (
            LIVE_AUTH_CACHE_TTL_SECONDS
            if ttl_cap is None
            else min(LIVE_AUTH_CACHE_TTL_SECONDS, max(0.0, ttl_cap))
        )
        if eff_ttl <= 0.0:
            return
        cache_key = (
            sub.token_digest,
            sub.ws,
            meta["task"],
            meta["run"],
            meta["lease"],
        )
        exp = time.monotonic() + eff_ttl
        with self._live_auth_lock:
            self._sync_live_auth_stamp_locked()
            known_att = self._latest_run_attempt.get(meta["run"])
            if known_att is not None and known_att[1] != meta["lease"]:
                return
            if (
                cache_key not in self._live_auth_cache
                and len(self._live_auth_cache) >= MAX_LIVE_AUTH_CACHE_ENTRIES
            ):
                oldest = next(iter(self._live_auth_cache))
                self._live_auth_cache.pop(oldest, None)
            self._live_auth_cache[cache_key] = exp

    def _verify_and_classify_live_frame(
        self,
        sub: ClientSubscription,
        meta: dict[str, str],
        public_frame: dict[str, Any],
    ) -> tuple[str, dict[str, Any] | None]:
        """Re-verify subscription scope, live session, task access, and Run lease."""
        if not sub.want_live_trace:
            return "purged", None
        frame_tid = meta.get("thread_id") or ""
        if sub.live_thread_id is not None and frame_tid and sub.live_thread_id != frame_tid:
            return "purged", None
        if self._peek_cached_live_auth(sub, meta):
            return "deliver", public_frame
        _LAST_LIVE_AUTH_TTL_CAP.set(None)
        verdict = self.store.session_can_deliver_live_frame(
            sub.token_digest,
            sub.ws,
            meta["task"],
            meta["run"],
            meta["lease"],
        )
        if verdict == "ok":
            self._remember_live_auth_ok(
                sub,
                meta,
                ttl_cap=_LAST_LIVE_AUTH_TTL_CAP.get(),
            )
            return "deliver", public_frame
        if verdict == "session_invalid":
            _clear_live_queue(sub.live_queue)
            return "close_1008", None
        if verdict == "task_denied":
            denied_task = meta["task"]
            _filter_live_queue(
                sub.live_queue,
                lambda m, _f, dt=denied_task: m["task"] != dt,
            )
            return "purged", None
        stale_run, stale_lease = meta["run"], meta["lease"]
        _filter_live_queue(
            sub.live_queue,
            lambda m, _f, sr=stale_run, sl=stale_lease: not (
                m["run"] == sr and m["lease"] == sl
            ),
        )
        return "purged", None

    async def dequeue_authorized_live_frame(
        self,
        sub: ClientSubscription,
    ) -> tuple[str, dict[str, Any] | None]:
        """Dequeue one live frame and re-verify live session, task access, and Run lease."""
        meta, public_frame = await sub.live_queue.get()
        if not sub.want_live_trace:
            return "purged", None
        frame_tid = meta.get("thread_id") or ""
        if sub.live_thread_id is not None and frame_tid and sub.live_thread_id != frame_tid:
            return "purged", None
        if self._peek_cached_live_auth(sub, meta):
            return "deliver", public_frame
        return await asyncio.to_thread(
            self._verify_and_classify_live_frame, sub, meta, public_frame
        )

    async def subscribe(self, socket: WebSocket) -> None:
        scheme = "https" if socket.url.scheme == "wss" else "http"
        if socket.headers.get("origin") != f"{scheme}://{socket.url.netloc}":
            await socket.close(code=1008)
            return
        token = socket.cookies.get("agentos_session", "")
        try:
            user = await asyncio.to_thread(self.store.identity, token)
        except Problem:
            await socket.close(code=1008)
            return
        if socket.query_params.get("workspace_id", user["ws"]) != user["ws"]:
            await socket.close(code=1008)
            return

        want_live = socket.query_params.get("live_trace") == "1"
        init_tid = (socket.query_params.get("thread_id") or "").strip() or None
        await socket.accept()
        sub = ClientSubscription(
            token_digest=self.store.digest(token),
            ws=str(user["ws"]),
            want_live_trace=want_live,
            live_thread_id=init_tid if want_live else None,
        )
        self.clients.add(sub)
        with suppress(Exception):
            await self._push_revisions_to_snapshot([sub])
        send_lock = asyncio.Lock()
        live_enabled = asyncio.Event()
        if want_live:
            live_enabled.set()
        try:
            async with asyncio.TaskGroup() as group:
                rev_sender = group.create_task(
                    self.send_revisions(socket, sub, send_lock)
                )
                receiver = group.create_task(
                    self.receive_commands(socket, sub, live_enabled)
                )
                live_sender = group.create_task(
                    self.send_live_traces(socket, sub, send_lock, live_enabled)
                )
                done, pending = await asyncio.wait(
                    [rev_sender, receiver, live_sender],
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for pending_task in pending:
                    pending_task.cancel()
                if (
                    receiver in done
                    and not receiver.cancelled()
                    and rev_sender not in done
                    and receiver.result() == "invalid_client_message"
                ):
                    async with send_lock:
                        if not sub.closed:
                            sub.closed = True
                            await socket.close(code=1008)
        finally:
            self.clients.discard(sub)

    @staticmethod
    async def receive_commands(
        socket: WebSocket,
        sub: ClientSubscription,
        live_enabled: asyncio.Event,
    ) -> str:
        try:
            while True:
                msg = await socket.receive()
                msg_type = msg.get("type")
                if msg_type == "websocket.disconnect":
                    return "disconnect"
                if msg_type == "websocket.receive":
                    raw_text = msg.get("text")
                    if isinstance(raw_text, str) and len(raw_text) <= 4096:
                        with suppress(ValueError, TypeError):
                            parsed = json.loads(raw_text)
                            if isinstance(parsed, dict):
                                if parsed.get("unsubscribe") == "live_trace":
                                    sub.want_live_trace = False
                                    sub.live_thread_id = None
                                    _clear_live_queue(sub.live_queue)
                                    continue
                                if parsed.get("subscribe") == "live_trace":
                                    if "thread_id" in parsed:
                                        tid = str(parsed.get("thread_id") or "").strip()
                                        if tid:
                                            sub.live_thread_id = tid
                                            sub.want_live_trace = True
                                            _filter_live_queue(
                                                sub.live_queue,
                                                lambda m, _f, t=tid: (
                                                    not m.get("thread_id")
                                                    or m.get("thread_id") == t
                                                ),
                                            )
                                            live_enabled.set()
                                        else:
                                            sub.want_live_trace = False
                                            sub.live_thread_id = None
                                            _clear_live_queue(sub.live_queue)
                                    else:
                                        sub.live_thread_id = None
                                        sub.want_live_trace = True
                                        live_enabled.set()
                                    continue
                    return "invalid_client_message"
        except WebSocketDisconnect:
            return "disconnect"

    @staticmethod
    async def send_revisions(
        socket: WebSocket,
        sub: ClientSubscription,
        send_lock: asyncio.Lock,
    ) -> None:
        previous = (-1, -1)
        try:
            while True:
                revision = await sub.updates.get()
                if revision is None:
                    async with send_lock:
                        if not sub.closed:
                            sub.closed = True
                            await socket.close(code=1008)
                    return
                if revision != previous:
                    task, catalog = revision
                    message = {"revision": task}
                    if catalog:
                        message["catalog_revision"] = catalog
                    async with send_lock:
                        if sub.closed:
                            return
                        await socket.send_json(message)
                    previous = revision
        except WebSocketDisconnect:
            return

    async def send_live_traces(
        self,
        socket: WebSocket,
        sub: ClientSubscription,
        send_lock: asyncio.Lock,
        live_enabled: asyncio.Event,
    ) -> None:
        try:
            await live_enabled.wait()
            while True:
                meta, public_frame = await sub.live_queue.get()
                async with send_lock:
                    if sub.closed:
                        return
                    action, frame = await asyncio.to_thread(
                        self._verify_and_classify_live_frame,
                        sub,
                        meta,
                        public_frame,
                    )
                    if action == "close_1008":
                        sub.closed = True
                        await socket.close(code=1008)
                        return
                    if action == "deliver" and frame is not None:
                        await socket.send_json({"live_trace": frame})
        except WebSocketDisconnect:
            return
