"""Run inside a disposable image with a new test schema and no bootstrap password."""

import os
import re
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing

import psycopg
from psycopg import sql

from agentos.store import salted_password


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
        (2, "ready", "bootstrap"),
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


def imported(conn, schema):
    import json
    import socket
    import tempfile
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from pathlib import Path

    import httpx
    from cryptography.fernet import Fernet

    password = secrets.token_urlsafe()
    key = secrets.token_urlsafe()
    receipts = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if (
                self.path != "/v1/chat/completions"
                or self.headers.get("Authorization") != "Bearer " + key
                or body["model"] != "qa-import"
            ):
                return self.send_error(400)
            receipts.append(1)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {"role": "assistant", "content": "IMPORTED-21"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
                    }
                ).encode()
            )

    with HTTPServer(("127.0.0.1", 0), Provider) as server, tempfile.TemporaryDirectory() as folder:
        source = str(Path(folder) / "workspace.sqlite3")
        url = f"http://127.0.0.1:{server.server_port}/v1"
        with closing(sqlite3.connect(source)) as db, db:
            db.executescript("""
                CREATE TABLE workspaces(id TEXT PRIMARY KEY);
                CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT, username TEXT, password TEXT, locale TEXT);
                CREATE TABLE routers(id TEXT, ws TEXT, owner TEXT);
                CREATE TABLE agents(id TEXT, ws TEXT, owner TEXT);
                CREATE TABLE versions(agent TEXT, version INTEGER, name TEXT, instructions TEXT, tools TEXT, model TEXT);
                CREATE TABLE model_connections(id TEXT, ws TEXT, current_revision INTEGER);
                CREATE TABLE model_connection_revisions(revision INTEGER, connection TEXT, name TEXT, base_url TEXT, model TEXT, secret BLOB);
                CREATE TABLE workspace_model_defaults(ws TEXT, connection TEXT);
                INSERT INTO workspaces VALUES ('workspace');
                INSERT INTO routers VALUES ('main','workspace','owner');
                INSERT INTO agents VALUES ('imported','workspace','owner');
                INSERT INTO versions VALUES ('imported',1,'Imported','Reply to requests.','[]','');
                INSERT INTO model_connections VALUES ('fixture','workspace',1);
                INSERT INTO workspace_model_defaults VALUES ('workspace','fixture');
            """)
            db.execute(
                "INSERT INTO users VALUES ('owner','workspace','qa-imported',?,'en')",
                (salted_password(password),),
            )
            encrypted = Fernet(os.environ["AGENTOS_CREDENTIAL_KEY"]).encrypt(key.encode())
            db.execute(
                "INSERT INTO model_connection_revisions VALUES (1,'fixture','Imported',?,'qa-import',?)",
                (url, encrypted),
            )
        for _ in range(2):
            cli("import-sqlite " + source, True)
            cli("init --check-only", True)
            conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            if conn.execute(
                "SELECT generation,state,origin FROM agentos_schema_version"
            ).fetchall() != [(1, "ready", "import")]:
                raise RuntimeError("Invalid import state")
            for table, col, expected in [
                ("users", "username", "qa-imported"),
                ("agents", "id", "imported"),
                ("model_connections", "id", "fixture"),
            ]:
                if conn.execute(
                    sql.SQL("SELECT {} FROM {}").format(sql.Identifier(col), sql.Identifier(table))
                ).fetchall() != [(expected,)]:
                    raise RuntimeError("Unexpected duplicate or seeded workspace")
        if os.getenv("AGENTOS_PASSWORD"):
            raise RuntimeError("Unexpected seed credentials")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        procs = []
        try:
            for args in (["serve", "--port", str(port)], ["worker"]):
                procs.append(
                    subprocess.Popen(
                        ["agentos", *args],
                        env={
                            **os.environ,
                            "AGENTOS_MODEL_URL": "http://127.0.0.1:1/v1",
                            "AGENTOS_MODEL_KEY": "",
                            "NO_PROXY": "127.0.0.1",
                        },
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                )
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={"X-Workspace-Request": "1"},
                trust_env=False,
            ) as client:
                for _ in range(100):
                    try:
                        if client.get("/health/ready").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.2)
                else:
                    raise RuntimeError("Imported API unavailable")
                client.post(
                    "/api/login", json={"username": "qa-imported", "password": password}
                ).raise_for_status()
                task = (
                    client.post(
                        "/api/tasks",
                        json={
                            "request_id": "import-trial",
                            "agent_id": "imported",
                            "text": "Reply IMPORTED-21.",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                for _ in range(100):
                    detail = (
                        client.get("/api/threads/" + task["thread_id"]).raise_for_status().json()
                    )
                    if detail["status"] == "completed":
                        break
                    time.sleep(0.2)
                if len(receipts) != 1 or detail["messages"][-1]["text"] != "IMPORTED-21":
                    raise RuntimeError("Expected one authenticated imported task")
        finally:
            server.shutdown()
            for process in procs:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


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
        elif sys.argv[1] == "import":
            imported(conn, schema)
