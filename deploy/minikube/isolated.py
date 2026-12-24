"""Run inside a disposable image with a new test schema and no bootstrap password."""

import os
import re
import subprocess
import sys

import psycopg
from psycopg import sql


def cli(command, success=False, **changes):
    env = os.environ | changes
    result = subprocess.run(
        ["agentos", *command.split()], env=env, capture_output=True, timeout=24, check=False
    )
    if (result.returncode == 0) != success:
        raise RuntimeError("Unexpected command result")
    for name in ("AGENTOS_DB", "AGENTOS_CREDENTIAL_KEY"):
        marker = env[name].encode()
        if marker and marker in result.stdout + result.stderr:
            raise RuntimeError("Leaked field")


def startup():
    for command in ("init --require-ready", "serve", "worker"):
        cli(command, AGENTOS_DB="")
        cli(command, AGENTOS_CREDENTIAL_KEY="invalid")
        cli(command, AGENTOS_DB=os.environ["AGENTOS_DB"] + "?options=-csearch_path%3Dtest_conflict")
    cli("init")
    cli("init --bootstrap --require-ready")


def incompatible(conn, schema):
    def rejected():
        for command in ("init --require-ready", "init --check-only", "serve", "worker"):
            cli(command)

    rejected()
    if conn.execute("SELECT to_regnamespace(%s)", (schema,)).fetchone()[0]:
        raise RuntimeError("Unexpected DDL")
    conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
    conn.execute("CREATE TABLE unmarked (n int)")
    rejected()
    conn.execute("CREATE TABLE agentos_schema_version(generation int,state text,origin text)")
    for marker in [
        (1, "initializing", "import"),
        (1, "initializing", "bootstrap"),
        (1, "ready", "bootstrap"),
        (2, "initializing", "bootstrap"),
        (3, "ready", "bootstrap"),
    ]:
        conn.execute("DELETE FROM agentos_schema_version")
        conn.execute("INSERT INTO agentos_schema_version VALUES(%s,%s,%s)", marker)
        rejected()
        if conn.execute("SELECT * FROM agentos_schema_version").fetchall() != [marker]:
            raise RuntimeError("Changed marker")
        if (
            conn.execute(
                "SELECT count(*) FROM pg_class WHERE relnamespace=current_schema()::regnamespace"
            ).fetchone()[0]
            != 2
        ):
            raise RuntimeError("Unexpected catalog change")


if __name__ == "__main__":
    schema = os.environ["AGENTOS_DB_SCHEMA"]
    if not re.fullmatch("test_[a-f0-9]{32}", schema):
        raise RuntimeError("Unsafe schema")
    with psycopg.connect(os.environ["AGENTOS_DB"], autocommit=True) as conn:
        if (
            conn.info.dbname != "agentos_test"
            or conn.execute("SELECT to_regnamespace(%s)", (schema,)).fetchone()[0]
        ):
            raise RuntimeError("Refuse existing target")
        if sys.argv[1] == "startup":
            startup()
        elif sys.argv[1] == "incompatible":
            incompatible(conn, schema)
