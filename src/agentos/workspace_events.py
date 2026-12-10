"""Notify connected workspace windows when their persisted conversations change."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from .rollouts import Rollouts
from .store import Problem, Store

Revision = tuple[int, int]


class WorkspaceEvents:
    def __init__(self, store: Store):
        self.store = store
        self.rollouts = Rollouts(store)
        self.listeners: dict[asyncio.Queue[Revision | None], tuple[str, str]] = {}

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        async with asyncio.TaskGroup() as group:
            sampler = group.create_task(self.poll_commits())
            try:
                yield
            finally:
                sampler.cancel()

    async def poll_commits(self) -> None:
        while True:
            await asyncio.sleep(0.4)
            if not self.listeners:
                continue
            listeners = self.listeners.copy()
            sessions = tuple({token for token, _ in listeners.values()})
            revisions = await asyncio.to_thread(self.store.session_revisions, sessions)
            catalog = await asyncio.to_thread(self.rollouts.revision)
            for updates, (session, workspace) in listeners.items():
                # A slow socket only needs the newest revision to fetch current history.
                if not updates.empty():
                    updates.get_nowait()
                task_revision = revisions.get(session)
                updates.put_nowait(
                    None
                    if task_revision is None
                    else (task_revision, catalog if workspace == "workspace" else 0)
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

        await socket.accept()
        updates: asyncio.Queue[Revision | None] = asyncio.Queue(maxsize=1)
        self.listeners[updates] = self.store.digest(token), user["ws"]
        try:
            async with asyncio.TaskGroup() as group:
                sender = group.create_task(self.send_revisions(socket, updates))
                receiver = group.create_task(socket.receive())
                done, pending = await asyncio.wait(
                    (sender, receiver), return_when=asyncio.FIRST_COMPLETED
                )
                for task in pending:
                    task.cancel()
                if (
                    receiver in done
                    and sender not in done
                    and receiver.result()["type"] == "websocket.receive"
                ):
                    await socket.close(code=1008)
        finally:
            del self.listeners[updates]

    @staticmethod
    async def send_revisions(socket: WebSocket, updates: asyncio.Queue[Revision | None]) -> None:
        previous = (-1, -1)
        try:
            while True:
                revision = await updates.get()
                if revision is None:
                    await socket.close(code=1008)
                    return
                if revision != previous:
                    task, catalog = revision
                    message = {"revision": task}
                    if catalog:
                        message["catalog_revision"] = catalog
                    await socket.send_json(message)
                    previous = revision
        except WebSocketDisconnect:
            return
