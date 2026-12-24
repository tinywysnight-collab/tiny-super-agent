"""OpenSandbox lifecycle and bounded journaled execution."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Literal, Protocol

from .db import TxConn, jsonb
from .sandbox_journal import Project, Slot, Ticket, abandon, retained_access
from .store import Problem, Row, Store, one, uid


class Provider(Protocol):
    async def volume(self, vol: Row, action: str) -> str: ...
    async def find(self, plan: Row) -> str | None: ...
    async def start(self, plan: Row) -> str: ...
    async def stop(self, plan: Row) -> None: ...
    async def renew(self, plan: Row) -> None: ...
    async def files(self, plan: Row, query: Row) -> Row: ...
    async def prepare(self, plan: Row, files: dict[str, str | bytes]) -> None: ...
    async def command(
        self, plan: Row, command: str, cwd: str, timeout: float, background: bool
    ) -> Row: ...


_INSTALL_TOKEN_RE = re.compile(r"^[A-Za-z0-9_./@=:+,-]+$")
_INSTALL_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("npm", "install"),
    ("npm", "ci"),
    ("pip", "install"),
    ("pip3", "install"),
    ("uv", "pip", "install"),
    ("uv", "sync"),
    ("apt", "install"),
    ("apt-get", "install"),
)


def classify_sandbox_command_phase(command: str) -> Literal["installing", "running"]:
    """Return 'installing' only for unambiguous space-separated literal install commands."""
    if not command or any(ch in command for ch in ("\t", "\n", "\r", "\v", "\f")):
        return "running"
    tokens = [tok for tok in command.split(" ") if tok]
    if not tokens or not all(_INSTALL_TOKEN_RE.fullmatch(tok) for tok in tokens):
        return "running"
    for prefix in _INSTALL_PREFIXES:
        if tuple(tokens[: len(prefix)]) == prefix:
            return "installing"
    return "running"


def safe_relative(value: str) -> bool:
    return bool(
        value
        and len(value.encode()) <= 2048
        and "\\" not in value
        and all(ord(c) >= 32 for c in value)
        and all(part not in {"", ".", "..", ".agentos"} for part in value.split("/"))
    )


def intent(s: Row, purpose: str) -> Row:
    return {
        "name": "agentos-" + uid(),
        "namespace": os.getenv("AGENTOS_SANDBOX_NAMESPACE", "opensandbox"),
        "project": s["id"],
        "generation": 0 if purpose == "primary" else s["generation"],
        "purpose": purpose,
        "correlation": uid(),
        "state": "reserved",
    }


def configuration(s: Row, instance: Row, volumes: list[Row]) -> Row:
    return {
        "project": s["id"],
        "generation": s["generation"],
        **instance,
        "image": s["image"],
        "network": s["network"],
        "ip": s["ip"],
        "certificate": s["certificate"],
        "volumes": volumes,
    }


class _TaskAccessStore(Protocol):
    def can_access_task(
        self, ws: str, user_id: str, task_id: str, *, db: TxConn | None = None
    ) -> bool: ...


def validate_seed(store: _TaskAccessStore, db: TxConn, s: Row) -> None:
    seed = db.execute(
        """SELECT b.author,src.task,r.manifest=b.manifest AS intact
        FROM sandbox_seeds b
        LEFT JOIN sandbox_revisions r ON r.id=b.source AND r.author=b.author
        LEFT JOIN sandbox_captures c ON c.id=r.id AND c.project=r.project AND c.status='ready'
        LEFT JOIN sandbox_workspaces src ON src.id=c.project AND src.ws=%s
           AND src.state NOT IN ('deleting','deleted')
        WHERE b.project=%s AND (NOT b.installed OR b.baseline)""",
        (s["ws"], s["id"]),
    ).fetchone()
    if seed and (
        not seed["task"]
        or not seed["intact"]
        or not all(
            store.can_access_task(s["ws"], seed["author"], task, db=db)
            for task in (seed["task"], s["task"])
        )
    ):
        raise Problem(409, "sandbox_invalid_seed")


class Engine:
    def __init__(self, project: Project, provider: Provider):
        self.project = project
        self.provider = provider

    def handoff_plan(self, previous: Row | None = None) -> Row | None:
        with self.project.store.connection(True) as db:
            s = self.project.checked(db)
            if s["state"] != "live" or s["holder"] or (s["expires"] or 0) <= time.time():
                return None
            if previous:
                if previous["fence"] == s["fence"] and previous["generation"] == s["generation"]:
                    db.execute(
                        "UPDATE sandbox_workspaces SET expires=%s WHERE id=%s",
                        (time.time() + 900, s["id"]),
                    )
                return None
            inst = one(
                db,
                """SELECT * FROM sandbox_instances WHERE project=%s
                AND generation=%s AND state='live'""",
                (s["id"], s["generation"]),
            )
            volumes = db.execute(
                """SELECT * FROM sandbox_volumes WHERE project=%s
                AND state='attached' AND generation IN (0,%s) ORDER BY name""",
                (s["id"], s["generation"]),
            ).fetchall()
            return configuration(s, inst, volumes) | {"fence": s["fence"]}

    async def handoff(self) -> None:
        # One refresh at dispatch. Parked callers never own a writer or run a renewal loop.
        plan = await asyncio.to_thread(self.handoff_plan)
        if plan:
            async with asyncio.timeout(5):
                await self.provider.renew(plan)
            await asyncio.to_thread(self.handoff_plan, plan)

    def check_seed(self, t: Ticket) -> None:
        with self.project.store.connection(True) as db:
            s = self.project.checked(db, t)
            validate_seed(self.project.store, db, s)

    def plan(self, ticket: Ticket) -> Row:
        with self.project.store.connection(True) as db:
            s = self.project.checked(db, ticket)
            pair = (s["id"], s["generation"])
            instance = one(
                db,
                "SELECT * FROM sandbox_instances WHERE project=%s AND generation=%s FOR UPDATE",
                pair,
            )
            files = {}
            for rid in s["skills"]:
                sk = one(
                    db,
                    "SELECT name,files,digest FROM skill_releases WHERE ws=%s AND id=%s",
                    (s["ws"], rid),
                )
                if (
                    hashlib.sha256(json.dumps(sk["files"], sort_keys=True).encode()).hexdigest()
                    != sk["digest"]
                ):
                    raise Problem(409, "sandbox_invalid_skill")
                for name, value in sk["files"].items():
                    path = sk["name"] + "/" + name
                    if not safe_relative(path):
                        raise Problem(409, "sandbox_invalid_skill")
                    files[path] = value
            purposes = ["primary", "skills"] if files else ["primary"]
            seed = db.execute("SELECT * FROM sandbox_seeds WHERE project=%s", (s["id"],)).fetchone()
            seeds: Row = {}
            if seed and (not seed["installed"] or seed["baseline"]) and instance["state"] != "live":
                validate_seed(self.project.store, db, s)
                if seed["baseline"]:
                    purposes.append("baseline")
                role = "baseline" if seed["baseline"] else "primary"
                seeds[role] = {}
                for path, entry in seed["manifest"]["files"].items():
                    data = base64.b64decode(entry["data"], validate=True)
                    if (
                        not safe_relative(path)
                        or hashlib.sha256(data).hexdigest() != entry["sha256"]
                    ):
                        raise Problem(409, "sandbox_invalid_seed")
                    seeds[role][path] = data
            if instance["state"] == "reserved":
                for purpose in purposes:
                    vol = intent(s, purpose)
                    db.execute(
                        """INSERT INTO sandbox_volumes(name,namespace,project,generation,purpose,correlation,state)
                        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(project,generation,purpose) DO NOTHING""",
                        tuple(
                            vol[k]
                            for k in (
                                "name",
                                "namespace",
                                "project",
                                "generation",
                                "purpose",
                                "correlation",
                                "state",
                            )
                        ),
                    )
                db.execute(
                    "UPDATE sandbox_instances SET state='allocating' WHERE project=%s AND generation=%s",
                    pair,
                )
            volumes = db.execute(
                """SELECT * FROM sandbox_volumes WHERE project=%s AND generation IN (0,%s)
                AND state!='deleted' ORDER BY name FOR UPDATE""",
                pair,
            ).fetchall()
            if sum(v["purpose"] == "primary" for v in volumes) != 1:
                raise Problem(409, "sandbox_volume_missing")
            return configuration(s, instance, volumes) | {"files": files, "seeds": seeds}

    def mark(
        self, t: Ticket, state: str, vol: Row | None = None, provider_id: str | None = None
    ) -> None:
        with self.project.store.connection(True) as db:
            current = self.project.checked(db, t)
            if vol:
                db.execute(
                    """UPDATE sandbox_volumes SET uid=%s,state=%s,attachments=%s WHERE name=%s""",
                    (vol["uid"], state, jsonb(vol.get("attachments", [])), vol["name"]),
                )
            else:
                db.execute(
                    """UPDATE sandbox_instances SET state=%s,provider_id=%s,expires=%s
                    WHERE project=%s AND generation=%s""",
                    (state, provider_id, time.time() + 900, t.project, t.generation),
                )
                if state == "creating":
                    self.project.record_phase(db, t, "starting")
                if state == "live":
                    if current["state"] == "creating":
                        validate_seed(self.project.store, db, current)
                    db.execute(
                        "UPDATE sandbox_seeds SET installed=true WHERE project=%s", (t.project,)
                    )
                    db.execute(
                        "UPDATE sandbox_workspaces SET state='live',failure=NULL WHERE id=%s",
                        (t.project,),
                    )

    def missing(self, t: Ticket) -> None:
        with self.project.store.connection(True) as db:
            self.project.checked(db, t)
            db.execute(
                """UPDATE sandbox_workspaces SET state='missing',failure='sandbox_volume_missing',
            holder=NULL,deadline=NULL,revision=revision+1,fence=fence+1 WHERE id=%s""",
                (t.project,),
            )

    async def connect(self, t: Ticket) -> Row:
        plan = await asyncio.to_thread(self.plan, t)
        for v in plan["volumes"]:
            key = await self.provider.volume(v, "verify" if v["uid"] else "create")
            if not key or (v["uid"] and v["uid"] != key):
                raise Problem(409, "sandbox_volume_missing")
            v["uid"] = key
            if v["state"] == "attached":
                continue
            if v["state"] == "reserved":
                await asyncio.to_thread(self.mark, t, "allocated", v)
            if v["purpose"] == "skills" or v["purpose"] in plan["seeds"]:
                if v["purpose"] in plan["seeds"]:
                    await asyncio.to_thread(self.check_seed, t)
                setup = plan | {"correlation": v["correlation"], "volumes": [v], "preparing": True}
                v["attachments"] = [v["correlation"]]
                await asyncio.to_thread(self.mark, t, "preparing", v)
                await self.provider.prepare(setup, plan["seeds"].get(v["purpose"], plan["files"]))
            v["attachments"] = [plan["correlation"]]
            await asyncio.to_thread(self.mark, t, "attached", v)
        if plan["state"] != "live":
            pid = await self.provider.find(plan)
            if not pid:
                await asyncio.to_thread(self.mark, t, "creating")
                try:
                    pid = await self.provider.start(plan)
                except Exception:  # noqa: BLE001 - any transport failure can hide a successful create
                    pid = await self.provider.find(plan)
                    if not pid:
                        raise Problem(503, "sandbox_create_uncertain") from None
            plan["provider_id"] = pid
        if not plan["provider_id"] or await self.provider.find(plan) != plan["provider_id"]:
            raise Problem(503, "sandbox_unavailable")
        await self.provider.renew(plan)
        await asyncio.to_thread(self.mark, t, "live", None, plan["provider_id"])
        return plan

    async def operate(
        self,
        slot: Slot,
        request: Row,
        invoke: Callable[[Ticket, Row], Awaitable[Row]],
        budget: Callable[[], float] | None = None,
    ) -> Row:
        started = time.monotonic()
        while True:
            try:
                t = await asyncio.to_thread(self.project.acquire, slot, request)
                break
            except Problem as e:
                if (
                    e.code != "sandbox_busy"
                    or time.monotonic() - started >= 5
                    or (budget and budget() <= 0.15)
                ):
                    raise
                await asyncio.sleep(0.1)
        if t.replay is not None:
            if t.replay.get("error"):
                raise Problem(409, t.replay["error"])
            return t.replay
        plan: Row = {}

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(8)
                await asyncio.to_thread(self.project.renew, t)
                if plan:
                    await self.provider.renew(plan)

        async def work() -> Row:
            plan.update(await self.connect(t))
            return await invoke(t, plan)

        beat = asyncio.create_task(heartbeat())
        job = asyncio.create_task(work())
        try:
            done, _ = await asyncio.wait(
                [beat, job],
                timeout=max(0, budget()) if budget else 800,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if beat in done:
                beat.result()
            if job not in done:
                raise TimeoutError
            result = job.result()
            await asyncio.to_thread(
                self.project.finish,
                t,
                result,
                sources=plan.get("sources"),
                export=plan.get("export"),
            )
            return result
        except BaseException as exc:
            if (
                isinstance(exc, Problem)
                and plan
                and exc.code
                not in {
                    "superseded",
                    "channel_access_revoked",
                    "sandbox_quarantined",
                    "sandbox_unavailable",
                    "sandbox_inventory_unavailable",
                }
            ):
                try:
                    await asyncio.to_thread(
                        self.project.finish,
                        t,
                        {"error": exc.code},
                        failed=True,
                        sources=plan.get("sources"),
                    )
                except Problem:
                    await asyncio.to_thread(self.project.lost, t, "authorization_or_lease_lost")
                    raise
            elif isinstance(exc, Problem) and exc.code == "sandbox_volume_missing" and not plan:
                await asyncio.to_thread(self.missing, t)
            else:
                cause = "response_lost"
                if isinstance(exc, TimeoutError):
                    cause = "timeout"
                elif isinstance(exc, asyncio.CancelledError):
                    cause = "cancelled"
                elif isinstance(exc, Problem):
                    cause = "authorization_or_lease_lost"
                if isinstance(exc, Problem) and exc.code in (
                    "sandbox_invalid_seed",
                    "channel_access_revoked",
                ):
                    cause = exc.code
                if (
                    not plan
                    and isinstance(exc, Problem)
                    and exc.code == "sandbox_inventory_unavailable"
                ):
                    cause = exc.code
                await asyncio.to_thread(self.project.lost, t, cause)
            if isinstance(exc, (Problem, asyncio.CancelledError)):
                raise
            ctx = await asyncio.to_thread(self.project.context)
            raise Problem(
                503,
                "tool_outcome_unknown"
                if ctx.get("reason") == "sandbox_quarantined"
                else "sandbox_unavailable",
            ) from None
        finally:
            beat.cancel()
            job.cancel()
            await asyncio.gather(beat, job, return_exceptions=True)

    async def execute(
        self,
        slot: Slot,
        *,
        command: str | None = None,
        cwd: str | None = None,
        timeout_seconds: int | None = None,
        background: bool | None = None,
        inputs: list[Row] | None = None,
        budget: Callable[[], float] | None = None,
    ) -> Row:
        if (
            (
                command is None
                and (not inputs or any(v is not None for v in (cwd, timeout_seconds, background)))
            )
            or (command is not None and (not command.strip() or "\x00" in command))
            or (
                timeout_seconds is not None
                and (type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 600)
            )
            or (background is not None and not isinstance(background, bool))
            or inputs == []
        ):
            raise Problem(422, "sandbox_invalid_command")
        if inputs and (
            len(inputs) > 64
            or any(
                set(item) != {"source", "destination"}
                or not isinstance(item["source"], str)
                or not isinstance(item["destination"], str)
                or not safe_relative(item["destination"])
                or not item["source"].startswith("/")
                or not safe_relative(item["source"][1:])
                for item in inputs
            )
        ):
            raise Problem(422, "sandbox_invalid_inputs")
        directory = cwd if cwd is not None else "/workspace"
        roots = ("/workspace", "/skills/main")
        if not any(
            directory == r
            or (directory.startswith(r + "/") and safe_relative(directory[len(r) + 1 :]))
            for r in roots
        ):
            raise Problem(422, "sandbox_invalid_command")
        request = {
            "tool": "execute",
            "command": command,
            "cwd": directory,
            "timeout": timeout_seconds or 120,
            "background": bool(background),
            "inputs": inputs or [],
        }

        async def invoke(t: Ticket, p: Row) -> Row:
            if directory.startswith("/skills/") and directory not in {
                roots[1] + "/" + path.split("/")[0] for path in p["files"]
            }:
                raise Problem(422, "sandbox_invalid_command")
            receipts = []
            if inputs:
                from .sandbox_files import stage

                receipts = await stage(self, p, t, slot, inputs)
                if command is None:
                    return {"inputs": receipts, "generation": t.generation}
            timeout = min(float(timeout_seconds or 120), budget() if budget else 600)
            if timeout <= 0:
                raise Problem(409, "budget_exhausted")
            cmd_phase = classify_sandbox_command_phase(str(command))
            if inputs:
                await asyncio.to_thread(self.project.renew, t, phase=cmd_phase)
            else:
                await asyncio.to_thread(self.project.dispatched, t, phase=cmd_phase)
            start = time.monotonic()
            async with asyncio.timeout(timeout):
                result = await self.provider.command(
                    p, str(command), directory, timeout, bool(background)
                )
            return result | {
                **({"handle": t.id} if background else {}),
                "inputs": receipts,
                "elapsed_ms": int((time.monotonic() - start) * 1000),
                "generation": t.generation,
            }

        return await self.operate(slot, request, invoke, budget)


def candidates(store: Store) -> list[Row]:
    with store.connection() as db:
        return db.execute(
            """SELECT id,task FROM sandbox_workspaces s WHERE
          (state IN ('stopping','deleting','live','creating','missing') OR
          (state = 'quarantined' AND EXISTS(SELECT 1 FROM sandbox_instances i
             WHERE i.project=s.id AND i.state!='stopped')))
          AND coalesce(reap_until,0)<%s ORDER BY coalesce(reap_until,0),created LIMIT 32""",
            (time.time(),),
        ).fetchall()


def reserve_cleanup(store: Store, item: Row) -> Row | None:
    now = time.time()
    with store.connection(True) as db:
        if not db.execute(
            "SELECT id FROM tasks WHERE id=%s FOR UPDATE SKIP LOCKED", (item["task"],)
        ).fetchone():
            return None
        row = one(
            db,
            """SELECT s.*,p.image,p.network,host(p.cache_ip) ip,p.certificate
              FROM sandbox_workspaces s JOIN sandbox_profiles p ON s.profile=p.id
              WHERE s.id=%s FOR UPDATE OF s""",
            (item["id"],),
        )
        if (row["reap_until"] or 0) > now or row["state"] in ("deleted", "idle"):
            return None
        last = db.execute(
            """SELECT r.state,r.author,r.initiating_user,r.lease_until,r.attempts,o.attempt
           FROM sandbox_operations o JOIN runs r ON o.run=r.id WHERE o.project=%s
           ORDER BY o.created DESC LIMIT 1""",
            (row["id"],),
        ).fetchone()
        authorized = last and store.can_access_task(
            row["ws"], last["initiating_user"] or last["author"], row["task"], db=db
        )
        cause = "channel_access_revoked"
        if authorized and not retained_access(db, row):
            authorized = False
            cause = "sandbox_input_denied"
        if row["holder"]:
            if (
                authorized
                and last
                and last["state"] == "running"
                and last["attempts"] == last["attempt"]
                and (last["lease_until"] or 0) > now
                and row["deadline"] > now
                and row["state"] in ("creating", "live")
            ):
                return None
            abandon(db, row, "lease_lost" if authorized else cause)
            row.update(one(db, "SELECT * FROM sandbox_workspaces WHERE id=%s", (row["id"],)))
        if row["state"] in ("creating", "live"):
            if authorized and (row["expires"] or 0) > now:
                db.execute(
                    "UPDATE sandbox_workspaces SET reap_until=%s WHERE id=%s", (now + 3, row["id"])
                )
                return None
            if not authorized:
                abandon(db, row, cause)
            row["state"] = "stopping"
        row["reaper"] = uid()
        db.execute(
            """UPDATE sandbox_workspaces SET state=%s,reaper=%s,reap_until=%s WHERE id=%s""",
            (row["state"], row["reaper"], now + 120, row["id"]),
        )
        inst = db.execute(
            "SELECT * FROM sandbox_instances WHERE project=%s AND state!='stopped' FOR UPDATE",
            (row["id"],),
        ).fetchone()
        vols = db.execute(
            "SELECT * FROM sandbox_volumes WHERE project=%s AND state!='deleted' ORDER BY name FOR UPDATE",
            (row["id"],),
        ).fetchall()
        db.execute(
            """UPDATE sandbox_volumes SET state='cleanup_pending'
             WHERE project=%s AND state!='deleted' AND (purpose!='primary' OR %s)""",
            (row["id"], row["state"] == "deleting"),
        )
        return row | {"plan": configuration(row, inst or {}, vols), "instance": inst}


def cleaned(store: Store, row: Row, failed: bool) -> None:
    with store.connection(True) as db:
        one(db, "SELECT id FROM tasks WHERE id=%s FOR UPDATE", (row["task"],))
        s = one(db, "SELECT * FROM sandbox_workspaces WHERE id=%s FOR UPDATE", (row["id"],))
        if s["reaper"] != row["reaper"] or s["state"] != row["state"]:
            return
        if failed:
            db.execute(
                """UPDATE sandbox_workspaces SET failure='sandbox_cleanup_pending',
                 reaper=NULL,reap_until=%s WHERE id=%s""",
                (time.time() + 5, s["id"]),
            )
            return
        db.execute("UPDATE sandbox_instances SET state='stopped' WHERE project=%s", (s["id"],))
        db.execute(
            """UPDATE sandbox_volumes SET attachments='[]',state=CASE
            WHEN state='cleanup_pending' THEN 'deleted' ELSE 'detached' END
            WHERE project=%s AND state!='deleted'""",
            (s["id"],),
        )
        state = {"stopping": "idle", "deleting": "deleted"}.get(s["state"], s["state"])
        if state == "missing" and row.get("primary_restored"):
            state = "idle"
        failure = "sandbox_volume_missing" if state == "missing" else None
        if "capture" in row:
            from .sandbox_snapshot import save_capture

            if not save_capture(store, db, s, row["capture"]):
                failure = "sandbox_invalid_capture"
        if state == "deleted":
            db.execute("DELETE FROM sandbox_seeds WHERE project=%s", (s["id"],))
            db.execute("UPDATE sandbox_revisions SET manifest='{}' WHERE project=%s", (s["id"],))
        db.execute(
            """UPDATE sandbox_workspaces SET reaper=NULL,reap_until=NULL,state=%s,
            failure=%s,reset_at=%s,expires=NULL,revision=revision+1 WHERE id=%s""",
            (state, failure, time.time(), s["id"]),
        )


async def terminate(provider: Provider, p: Row) -> None:
    found = await provider.find(p)
    if found:
        if p.get("provider_id") and p["provider_id"] != found:
            raise Problem(409, "sandbox_identity_mismatch")
        await provider.stop(p | {"provider_id": found})
        # Termination is asynchronous even when the API accepts the kill.
        for _ in range(25):
            current = await provider.find(p)
            if not current:
                return
            if current != found:
                raise Problem(409, "sandbox_identity_mismatch")
            await asyncio.sleep(0.4)
        raise Problem(409, "sandbox_cleanup_pending")


async def reconcile(store: Store, provider: Provider) -> None:
    for item in await asyncio.to_thread(candidates, store):
        row = await asyncio.to_thread(reserve_cleanup, store, item)
        if not row:
            continue
        p = row["plan"]
        try:
            async with asyncio.timeout(90):
                mounted = [v for v in p["volumes"] if v["purpose"] != "scratch"]
                if row["instance"] and p["state"] not in ("reserved", "allocating"):
                    await terminate(provider, p | {"volumes": mounted})
                for scratch in (v for v in p["volumes"] if v["purpose"] == "scratch"):
                    if scratch["attachments"]:
                        primary = next(v for v in mounted if v["purpose"] == "primary")
                        await terminate(
                            provider,
                            p
                            | {
                                "provider_id": None,
                                "correlation": scratch["correlation"],
                                "volumes": [primary, scratch],
                                "snapshot": True,
                            },
                        )
                    # A previous capture may have lost the delete response.
                    # Confirm absence before authorizing a distinct reader.
                    await provider.volume(scratch, "delete")
                for vol in mounted:
                    if vol["correlation"] in vol["attachments"]:
                        await terminate(
                            provider,
                            p
                            | {
                                "correlation": vol["correlation"],
                                "provider_id": None,
                                "volumes": [vol],
                                "preparing": True,
                            },
                        )
                    if row["state"] == "deleting" or vol["purpose"] != "primary":
                        await provider.volume(vol, "delete")
                    else:
                        actual = await provider.volume(vol, "detached")
                        if row["state"] == "missing":
                            if not vol["uid"] or actual != vol["uid"]:
                                raise Problem(409, "sandbox_volume_missing")
                            row["primary_restored"] = True
                from .sandbox_snapshot import collect, prepare_capture

                job = await asyncio.to_thread(prepare_capture, store, row)
                if job:
                    row["capture"] = await collect(store, provider, row, job)
        except Exception:  # noqa: BLE001 - retain the cleanup intent for a retry
            await asyncio.to_thread(cleaned, store, row, True)
        else:
            await asyncio.to_thread(cleaned, store, row, False)


async def serve(store: Store, stop: asyncio.Event) -> None:
    from .sandbox_provider import OpenSandbox

    provider = OpenSandbox()
    while not stop.is_set():
        with suppress(Exception):
            await reconcile(store, provider)
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=5)
