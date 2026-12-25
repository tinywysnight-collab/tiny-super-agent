"""Disposable PostgreSQL schema isolation helper for pytest and standalone acceptance scripts."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import sql

from agentos.db import assert_test_database_dsn, validate_identifier, with_search_path

DEFAULT_TEST_DB_URL = "postgresql:///agentos_test"


def test_database_url() -> str:
    dsn = os.getenv("AGENTOS_TEST_DB_URL", DEFAULT_TEST_DB_URL)
    assert_test_database_dsn(dsn)
    return dsn


@contextmanager
def temporary_test_schema(
    base_dsn: str | None = None,
    *,
    prefix: str = "test",
) -> Iterator[tuple[str, str]]:
    """Create an isolated `<prefix>_<12hex>` schema in `agentos_test` and drop it on exit."""
    root_dsn = base_dsn if base_dsn is not None else test_database_url()
    assert_test_database_dsn(root_dsn)
    schema = validate_identifier(f"{prefix}_{uuid4().hex[:12]}")
    with psycopg.connect(root_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {s}").format(s=sql.Identifier(schema)))
    scoped_dsn = with_search_path(root_dsn, schema)
    try:
        yield schema, scoped_dsn
    finally:
        with psycopg.connect(root_dsn, autocommit=True) as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(781920451)")
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {s} CASCADE").format(
                    s=sql.Identifier(schema)
                )
            )
