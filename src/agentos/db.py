"""PostgreSQL connection pooling, transaction helpers, transient retry, and partition lifecycle."""

from __future__ import annotations

import asyncio
import calendar
import os
import random
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool, ConnectionPool, PoolTimeout

TRANSIENT_SQLSTATES: frozenset[str] = frozenset(
    {
        "40P01",  # deadlock_detected
        "40001",  # serialization_failure
        "55P03",  # lock_not_available (lock_timeout)
        "53300",  # too_many_connections
        "57P01",  # admin_shutdown
        "57P02",  # crash_shutdown
        "57P03",  # cannot_connect_now
        "08000",  # connection_exception
        "08003",  # connection_does_not_exist
        "08006",  # connection_failure
    }
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PARTITION_NAME_RE = re.compile(r"^run_events_y(\d{4})m(\d{2})$")
DEFAULT_DB_SCHEMA = "agentos"

SESSION_GUARDRAILS_SQL = (
    "SET TIME ZONE 'UTC'; "
    "SET lock_timeout = '5s'; "
    "SET statement_timeout = '60s'; "
    "SET idle_in_transaction_session_timeout = '30s';"
)


def jsonb(value: Any) -> Jsonb:
    """Wrap a Python JSON-serializable object for PostgreSQL JSONB parameter binding."""
    return Jsonb(value)


def validate_identifier(name: str) -> str:
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"Unsafe SQL identifier: {name!r}")
    return name


def validate_non_public_schema(schema: str) -> str:
    """Validate a PostgreSQL schema identifier and forbid the shared `public` schema."""
    cleaned = schema.strip()
    if cleaned.lower() == "public":
        raise ValueError(
            "PostgreSQL 'public' schema is forbidden; configure a dedicated schema such as 'agentos'"
        )
    return validate_identifier(cleaned)


def _extract_search_path_tokens(options_str: str) -> list[str]:
    tokens: list[str] = []
    for match in re.finditer(r"(?:-c\s*|--?)search_path=([^\s]+)", options_str):
        raw_list = match.group(1)
        for item in raw_list.split(","):
            stripped = item.strip().strip('"').strip("'")
            if stripped:
                tokens.append(stripped)
    return tokens


def extract_search_path_schemas(dsn: str) -> list[str]:
    """Return all schema entries configured via `-csearch_path=...` on a PostgreSQL DSN."""
    try:
        info = conninfo_to_dict(dsn)
    except psycopg.ProgrammingError:
        return []
    return _extract_search_path_tokens(str(info.get("options") or ""))


def validate_postgres_dsn(dsn: object) -> str:
    """Validate that a database setting is a PostgreSQL URI, rejecting SQLite paths and `public` schema."""
    if not isinstance(dsn, str):
        msg = (
            "AGENTOS_DB must be a PostgreSQL connection DSN string starting with "
            "postgresql:// or postgres:// (SQLite file paths are no longer supported)"
        )
        if isinstance(dsn, Path):
            raise ValueError(msg)  # noqa: TRY004
        raise TypeError(msg)
    cleaned = dsn.strip()
    lowered = cleaned.lower()
    if (
        not cleaned
        or lowered.endswith((".sqlite", ".sqlite3", ".db"))
        or not lowered.startswith(("postgresql://", "postgres://"))
    ):
        raise ValueError(
            "AGENTOS_DB must be a PostgreSQL connection DSN starting with "
            "postgresql:// or postgres:// (SQLite file paths are no longer supported)"
        )
    try:
        info = conninfo_to_dict(cleaned)
    except psycopg.ProgrammingError as exc:
        raise ValueError("Invalid PostgreSQL connection DSN syntax") from exc
    if not info.get("dbname"):
        raise ValueError("PostgreSQL connection DSN must specify a database name")
    for schema_tok in _extract_search_path_tokens(str(info.get("options") or "")):
        validate_non_public_schema(schema_tok)
    return cleaned


def assert_test_database_dsn(dsn: str | Path) -> dict[str, Any]:
    """Block destructive schema creation/teardown unless targeting a *_test database."""
    validated = validate_postgres_dsn(dsn)
    info = conninfo_to_dict(validated)
    dbname = str(info.get("dbname") or "")
    if dbname != "agentos_test" and not dbname.endswith("_test"):
        raise RuntimeError(
            f"Refusing destructive test schema operation against non-test database {dbname!r}. "
            "Point AGENTOS_TEST_DB_URL at 'agentos_test' or a database ending with '_test'."
        )
    return info


def with_search_path(dsn: str, schema: str) -> str:
    """Return a PostgreSQL URI scoped strictly to dedicated `<schema>` (never `public`)."""
    validated = validate_postgres_dsn(dsn)
    checked_schema = validate_non_public_schema(schema)
    base_and_query, sep_frag, fragment = validated.partition("#")
    base_uri, _sep_q, raw_query = base_and_query.partition("?")
    pairs = parse_qsl(raw_query, keep_blank_values=True)
    updated: list[tuple[str, str]] = []
    replaced = False
    target_opt = f"-csearch_path={checked_schema}"
    for key, val in pairs:
        if key == "options":
            cleaned_tokens = [
                tok for tok in val.split() if not tok.startswith("-csearch_path=")
            ]
            cleaned_tokens.append(target_opt)
            updated.append(("options", " ".join(cleaned_tokens)))
            replaced = True
        else:
            updated.append((key, val))
    if not replaced:
        updated.append(("options", target_opt))
    encoded = urlencode(updated)
    rebuilt = f"{base_uri}?{encoded}" if encoded else base_uri
    return f"{rebuilt}#{fragment}" if sep_frag else rebuilt


def extract_primary_schema(dsn: str) -> str | None:
    """Extract the leading schema from `-csearch_path=<schema>` if configured on DSN."""
    schemas = extract_search_path_schemas(dsn)
    return schemas[0] if schemas else None


def resolve_scoped_dsn(dsn: object, *, schema: str | None = None) -> tuple[str, str]:
    """Resolve a PostgreSQL DSN and its dedicated non-`public` schema (defaulting to `agentos`)."""
    validated = validate_postgres_dsn(dsn)
    if schema is not None and schema.strip():
        target = validate_non_public_schema(schema)
        return with_search_path(validated, target), target
    dsn_schemas = extract_search_path_schemas(validated)
    if dsn_schemas:
        target = validate_non_public_schema(dsn_schemas[0])
        return with_search_path(validated, target), target
    env_schema = os.getenv("AGENTOS_DB_SCHEMA")
    target = (
        validate_non_public_schema(env_schema)
        if env_schema is not None and env_schema.strip()
        else DEFAULT_DB_SCHEMA
    )
    return with_search_path(validated, target), target


def is_transient_db_error(exc: BaseException) -> bool:
    """Classify transient PostgreSQL contention, deadlock, serialization, or connection errors."""
    if isinstance(exc, PoolTimeout):
        return True
    if isinstance(exc, psycopg.Error):
        if exc.sqlstate in TRANSIENT_SQLSTATES:
            return True
        if isinstance(exc, psycopg.OperationalError):
            return True
    return False


def run_with_db_retry[T](
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    min_delay: float = 0.025,
    max_delay: float = 0.120,
) -> T:
    """Execute a synchronous database unit of work with bounded jittered retry on transient errors."""
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as exc:
            attempt += 1
            if not is_transient_db_error(exc) or attempt >= max_attempts:
                raise
            time.sleep(random.uniform(min_delay, max_delay) * attempt)


async def async_run_with_db_retry[T](
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    min_delay: float = 0.025,
    max_delay: float = 0.120,
) -> T:
    """Execute a synchronous DB function via asyncio.to_thread with bounded async retry."""
    attempt = 0
    while True:
        try:
            return await asyncio.to_thread(fn)
        except Exception as exc:
            attempt += 1
            if not is_transient_db_error(exc) or attempt >= max_attempts:
                raise
            await asyncio.sleep(random.uniform(min_delay, max_delay) * attempt)


def utc_month_for_timestamp(ts: float) -> tuple[int, int]:
    dt = datetime.fromtimestamp(ts, tz=UTC)
    return dt.year, dt.month


def utc_month_bounds(year: int, month: int) -> tuple[float, float]:
    if not 1 <= month <= 12:
        raise ValueError(f"Invalid month: {month}")
    start_epoch = float(calendar.timegm((year, month, 1, 0, 0, 0, 0, 1, 0)))
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    end_epoch = float(calendar.timegm((next_year, next_month, 1, 0, 0, 0, 0, 1, 0)))
    return start_epoch, end_epoch


def shift_utc_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    new_year, zero_month = divmod(total, 12)
    return new_year, zero_month + 1


def partition_name_for_month(year: int, month: int) -> str:
    return f"run_events_y{year:04d}m{month:02d}"


def _assert_non_public_current_schema(cur_schema: object) -> None:
    if cur_schema is not None and str(cur_schema).lower() == "public":
        raise RuntimeError(
            "Refusing to operate in PostgreSQL 'public' schema; configure a dedicated schema such as 'agentos'"
        )


def _configure_sync_conn(conn: psycopg.Connection[DictRow]) -> None:
    conn.execute(SESSION_GUARDRAILS_SQL, prepare=False)
    row = conn.execute("SELECT current_schema() AS s").fetchone()
    if row is not None:
        _assert_non_public_current_schema(row["s"])
    conn.commit()


async def _configure_async_conn(conn: psycopg.AsyncConnection[DictRow]) -> None:
    await conn.execute(SESSION_GUARDRAILS_SQL, prepare=False)
    cur = await conn.execute("SELECT current_schema() AS s")
    row = await cur.fetchone()
    if row is not None:
        _assert_non_public_current_schema(row["s"])


class TxConn:
    """Thin dict-row transactional wrapper around a pooled psycopg Connection."""

    def __init__(self, conn: psycopg.Connection[DictRow], pool_owner: Database | None = None):
        self._conn = conn
        self.database = pool_owner
        self._staged_partitions: set[tuple[int, int]] = set()

    def execute(
        self,
        query: str | bytes | sql.SQL | sql.Composed,
        params: Sequence[Any] | dict[str, Any] | None = None,
    ) -> psycopg.Cursor[DictRow]:
        return self._conn.execute(query, params)

    def executemany(
        self,
        query: str | bytes | sql.SQL | sql.Composed,
        params_seq: Iterable[Sequence[Any] | dict[str, Any]],
    ) -> None:
        with self._conn.cursor() as cur:
            cur.executemany(query, params_seq)


def rolling_partition_timestamps(now: float | None = None) -> list[float]:
    anchor = now if now is not None else time.time()
    year, month = utc_month_for_timestamp(anchor)
    return [
        utc_month_bounds(*shift_utc_month(year, month, delta))[0] + 60.0
        for delta in (-1, 0, 1, 2)
    ]


def ensure_run_events_partitions_on_conn(
    db: TxConn,
    timestamps: Iterable[float],
    *,
    cache: set[tuple[int, int]] | None = None,
    already_locked: bool = False,
) -> list[str]:
    """Idempotently create UTC monthly range partitions of `run_events` covering `timestamps`.

    Newly verified or created months are staged on `db._staged_partitions` and promoted into
    `Database.provisioned_months` only after the enclosing transaction commits cleanly.
    """
    months: set[tuple[int, int]] = set()
    for ts in timestamps:
        ym = utc_month_for_timestamp(ts)
        in_cache = (cache is not None and ym in cache) or (ym in db._staged_partitions)
        if not in_cache:
            months.add(ym)
    if not months:
        return []
    pending: list[tuple[int, int, str]] = []
    for year, month in sorted(months):
        part_name = partition_name_for_month(year, month)
        exists = db.execute(
            """SELECT 1
               FROM pg_class c
               JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = current_schema()
                 AND c.relname = %s""",
            (part_name,),
        ).fetchone()
        if exists is not None:
            db._staged_partitions.add((year, month))
        else:
            pending.append((year, month, part_name))
    if not pending:
        return []
    created: list[str] = []
    prev_lt_row = db.execute("SHOW lock_timeout").fetchone()
    prev_lt = str(prev_lt_row["lock_timeout"]) if prev_lt_row is not None else "5s"
    db.execute("SET LOCAL lock_timeout = '30s'")
    try:
        if not already_locked:
            db.execute(
                "SELECT pg_advisory_xact_lock("
                "hashtext('agentos_partition_ddl'), hashtext(current_schema()))"
            )
        for year, month, part_name in pending:
            exists = db.execute(
                """SELECT 1
                   FROM pg_class c
                   JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = current_schema()
                     AND c.relname = %s""",
                (part_name,),
            ).fetchone()
            if exists is None:
                start_bound, end_bound = utc_month_bounds(year, month)
                stmt = sql.SQL(
                    "CREATE TABLE IF NOT EXISTS {part} PARTITION OF run_events "
                    "FOR VALUES FROM ({start}) TO ({end})"
                ).format(
                    part=sql.Identifier(part_name),
                    start=sql.Literal(start_bound),
                    end=sql.Literal(end_bound),
                )
                db.execute(stmt)
            db._staged_partitions.add((year, month))
            created.append(part_name)
    finally:
        db.execute(
            sql.SQL("SET LOCAL lock_timeout = {v}").format(v=sql.Literal(prev_lt))
        )
    return created


class Database:
    """Manages synchronous and asynchronous psycopg connection pools for one dedicated schema."""

    def __init__(
        self,
        dsn: str,
        *,
        schema: str | None = None,
        min_size: int = 1,
        max_size: int | None = None,
    ) -> None:
        self.dsn, self.schema = resolve_scoped_dsn(dsn, schema=schema)
        configured_max = max_size or int(os.getenv("AGENTOS_DB_POOL_MAX", "12"))
        self._min_size = max(1, min(min_size, configured_max))
        self._max_size = max(self._min_size, configured_max)
        self._pool: ConnectionPool[psycopg.Connection[DictRow]] | None = None
        self.provisioned_months: set[tuple[int, int]] = set()

    @property
    def pool(self) -> ConnectionPool[psycopg.Connection[DictRow]]:
        if self._pool is None:
            self._pool = ConnectionPool(
                conninfo=self.dsn,
                min_size=self._min_size,
                max_size=self._max_size,
                kwargs={"row_factory": dict_row},
                configure=_configure_sync_conn,
                open=True,
                timeout=15.0,
            )
        return self._pool

    @contextmanager
    def connection(self, write: bool = False) -> Iterator[TxConn]:
        del write  # PostgreSQL MVCC handles read/write concurrency without file locks.
        with self.pool.connection() as conn:
            tx = TxConn(conn, self)
            with conn.transaction():
                yield tx
            if tx._staged_partitions:
                by_name = {
                    partition_name_for_month(y, m): (y, m)
                    for y, m in tx._staged_partitions
                }
                committed = conn.execute(
                    """SELECT c.relname
                       FROM pg_class c
                       JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname = current_schema()
                         AND c.relname = ANY(%s)""",
                    (list(by_name.keys()),),
                ).fetchall()
                for row in committed:
                    ym = by_name.get(str(row["relname"]))
                    if ym is not None:
                        self.provisioned_months.add(ym)

    @contextmanager
    def autocommit_connection(self) -> Iterator[psycopg.Connection[DictRow]]:
        """Open a dedicated autocommit connection for CONCURRENTLY DDL or PostgresSaver.setup."""
        with psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row) as conn:
            conn.execute(SESSION_GUARDRAILS_SQL, prepare=False)
            row = conn.execute("SELECT current_schema() AS s").fetchone()
            if row is not None:
                _assert_non_public_current_schema(row["s"])
            yield conn

    @asynccontextmanager
    async def async_checkpointer_pool(
        self,
    ) -> AsyncIterator[AsyncConnectionPool[psycopg.AsyncConnection[DictRow]]]:
        """Yield a run-scoped autocommit AsyncConnectionPool compatible with AsyncPostgresSaver."""
        pool: AsyncConnectionPool[psycopg.AsyncConnection[DictRow]] = AsyncConnectionPool(
            conninfo=self.dsn,
            min_size=1,
            max_size=max(2, min(8, self._max_size)),
            kwargs={
                "autocommit": True,
                "prepare_threshold": None,
                "row_factory": dict_row,
            },
            configure=_configure_async_conn,
            open=False,
            timeout=15.0,
        )
        await pool.open()
        try:
            yield pool
        finally:
            await pool.close()

    @contextmanager
    def schema_init_lock(
        self, *, timeout_seconds: float = 30.0
    ) -> Iterator[psycopg.Connection[DictRow]]:
        """Serialize schema creation, checkpointer DDL, and seed bootstrap without holding a snapshot."""
        deadline = time.monotonic() + timeout_seconds
        with self.autocommit_connection() as lock_conn:
            lock_conn.execute("SET lock_timeout = '30s'")
            while True:
                row = lock_conn.execute(
                    "SELECT pg_try_advisory_lock("
                    "hashtext('agentos_schema_init'), hashtext(%s)) AS locked",
                    (self.schema,),
                ).fetchone()
                if row is not None and bool(row["locked"]):
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "Timed out waiting for PostgreSQL schema initialization lock"
                    )
                time.sleep(0.02 + random.uniform(0.0, 0.015))
            try:
                lock_conn.execute(
                    sql.SQL("CREATE SCHEMA IF NOT EXISTS {s}").format(
                        s=sql.Identifier(self.schema)
                    )
                )
                cur_row = lock_conn.execute("SELECT current_schema() AS s").fetchone()
                cur_schema = cur_row["s"] if cur_row is not None else None
                _assert_non_public_current_schema(cur_schema)
                if cur_schema != self.schema:
                    raise RuntimeError(
                        f"Expected active PostgreSQL schema {self.schema!r}, got {cur_schema!r}"
                    )
                yield lock_conn
            finally:
                lock_conn.execute(
                    "SELECT pg_advisory_unlock("
                    "hashtext('agentos_schema_init'), hashtext(%s))",
                    (self.schema,),
                )

    def setup_checkpointer_schema(
        self, *, conn: psycopg.Connection[DictRow] | None = None
    ) -> None:
        """Idempotently create LangGraph checkpoint tables/indexes on an autocommit session."""
        if conn is not None:
            PostgresSaver(conn).setup()
            return
        with self.schema_init_lock() as lock_conn:
            PostgresSaver(lock_conn).setup()

    def ensure_run_events_partitions(self, timestamps: Iterable[float]) -> list[str]:
        with self.connection(True) as db:
            return ensure_run_events_partitions_on_conn(
                db, timestamps, cache=self.provisioned_months
            )

    def ensure_rolling_run_events_partitions(self, now: float | None = None) -> list[str]:
        return self.ensure_run_events_partitions(rolling_partition_timestamps(now))

    def prune_run_events_partitions(
        self,
        *,
        retention_days: int = 90,
        now: float | None = None,
    ) -> list[str]:
        """Detach (CONCURRENTLY) and drop expired `run_events` partitions with zero active runs."""
        if retention_days < 0:
            raise ValueError("retention_days must be non-negative")
        cutoff = (now if now is not None else time.time()) - (retention_days * 86400.0)
        with self.connection() as db:
            attached = db.execute(
                """SELECT c.relname AS part_name, i.inhdetachpending AS detach_pending
                   FROM pg_inherits i
                   JOIN pg_class c ON c.oid = i.inhrelid
                   JOIN pg_class p ON p.oid = i.inhparent
                   JOIN pg_namespace n ON n.oid = p.relnamespace
                   WHERE p.relname = 'run_events'
                     AND n.nspname = current_schema()
                   ORDER BY c.relname"""
            ).fetchall()

        candidates: list[tuple[str, int, int, float, float, bool]] = []
        for row in attached:
            part_name = str(row["part_name"])
            match = _PARTITION_NAME_RE.fullmatch(part_name)
            if not match:
                continue
            year, month = int(match.group(1)), int(match.group(2))
            bound_start, bound_end = utc_month_bounds(year, month)
            if bound_end <= cutoff:
                candidates.append(
                    (
                        part_name,
                        year,
                        month,
                        bound_start,
                        bound_end,
                        bool(row["detach_pending"]),
                    )
                )

        if not candidates:
            return []

        pruned: list[str] = []
        for part_name, year, month, bound_start, bound_end, detach_pending in candidates:
            with self.connection() as db:
                active = db.execute(
                    """SELECT 1
                       FROM run_events e
                       JOIN runs r ON r.id = e.run
                       JOIN tasks t ON t.id = r.task
                       WHERE e.created >= %s AND e.created < %s
                         AND (
                             r.state IN ('queued', 'running', 'awaiting_children')
                             OR t.status NOT IN ('completed', 'failed')
                             OR t.question_id IS NOT NULL
                             OR EXISTS (
                                 SELECT 1 FROM thread_checkpoints tc
                                 WHERE tc.task = t.id AND tc.interrupt_id IS NOT NULL
                             )
                         )
                       LIMIT 1""",
                    (bound_start, bound_end),
                ).fetchone()
            if active is not None:
                continue
            with self.autocommit_connection() as conn:
                if detach_pending:
                    conn.execute(
                        sql.SQL(
                            "ALTER TABLE run_events DETACH PARTITION {part} FINALIZE"
                        ).format(part=sql.Identifier(part_name))
                    )
                else:
                    conn.execute(
                        sql.SQL(
                            "ALTER TABLE run_events DETACH PARTITION {part} CONCURRENTLY"
                        ).format(part=sql.Identifier(part_name))
                    )
                conn.execute(
                    sql.SQL("DROP TABLE IF EXISTS {part}").format(
                        part=sql.Identifier(part_name)
                    )
                )
            self.provisioned_months.discard((year, month))
            pruned.append(part_name)
        return pruned

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None
