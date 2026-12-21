"""Validation and schema admission for the deployment image only."""

from __future__ import annotations

import ipaddress
import os
import re
from urllib.parse import parse_qsl, urlsplit

import psycopg
from cryptography.fernet import Fernet
from psycopg.rows import DictRow

from .db import TxConn, validate_non_public_schema, validate_postgres_dsn

GENERATION = 1
SUPPORTED_GENERATIONS = (GENERATION,)


def deployed() -> bool:
    return os.getenv("AGENTOS_DEPLOYMENT_MODE") == "kubernetes"


def required(key: str) -> str:
    value = os.getenv(key, "")
    if not value.strip():
        raise ValueError(f"Missing {key}")
    return value


def validate(command: str, mode: str | None) -> None:
    if command == "init" and not mode:
        raise ValueError("Choose --bootstrap, --require-ready or --check-only")
    if mode == "bootstrap":
        required("AGENTOS_USER")
        required("AGENTOS_PASSWORD")
    field = "AGENTOS_DB_SCHEMA"
    try:
        schema = validate_non_public_schema(required(field))
        if not re.fullmatch("[a-z_][a-z0-9_]{0,62}", schema):
            raise ValueError
        field = "AGENTOS_DB"
        uri = validate_postgres_dsn(required(field))
        expected = os.getenv("AGENTOS_DATABASE_NAME")
        if expected and psycopg.conninfo.conninfo_to_dict(uri).get("dbname") != expected:
            raise ValueError
        options = [
            v for k, v in parse_qsl(urlsplit(uri).query, keep_blank_values=True) if k == "options"
        ]
        if len(options) > 1 or (
            options
            and "search_path" in options[0].lower()
            and options[0] != "-csearch_path=" + schema
        ):
            field = "AGENTOS_DB_SCHEMA"
            raise ValueError
        field = "AGENTOS_CREDENTIAL_KEY"
        Fernet(required(field))
        if command == "serve":
            field = "FORWARDED_ALLOW_IPS"
            for source in os.getenv(field, "127.0.0.1,::1").split(","):
                if ipaddress.ip_network(source.strip()).prefixlen == 0:
                    raise ValueError
        if command == "worker" and any(
            k in os.environ
            for k in ("AGENTOS_WORKER_ID", "AGENTOS_WORKER_TOKEN", "AGENTOS_API_URL")
        ):
            for name in ("AGENTOS_WORKER_ID", "AGENTOS_WORKER_TOKEN", "AGENTOS_API_CA_FILE"):
                field = name
                required(name)
            field = "AGENTOS_API_URL"
            service = required("AGENTOS_API_SERVICE")
            namespace = required("AGENTOS_NAMESPACE")
            if not all(
                re.fullmatch(r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in (service, namespace)
            ):
                raise ValueError
            if required(field) != f"https://{service}.{namespace}.svc:5184":
                raise ValueError
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid {field}") from exc


def admit(conn: psycopg.Connection[DictRow], origin: str | None = None) -> bool:
    """Run under the schema lock. Return True only for unfinished initialization."""
    row = conn.execute("SELECT to_regclass('agentos_schema_version') AS marker").fetchone()
    if row is None or row["marker"] is None:
        if (
            not origin
            or conn.execute(
                "SELECT 1 FROM pg_class WHERE relnamespace=current_schema()::regnamespace LIMIT 1"
            ).fetchone()
        ):
            raise RuntimeError("Missing schema generation")
        with conn.transaction():
            conn.execute("""CREATE TABLE agentos_schema_version (
                singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
                generation integer NOT NULL, state text NOT NULL, origin text NOT NULL)""")
            conn.execute(
                "INSERT INTO agentos_schema_version(generation,state,origin) "
                "VALUES (%s,'initializing',%s)",
                (GENERATION, origin),
            )
        return True
    markers = conn.execute("SELECT generation,state,origin FROM agentos_schema_version").fetchall()
    if len(markers) != 1 or markers[0]["generation"] not in SUPPORTED_GENERATIONS:
        raise RuntimeError("Unsupported schema generation")
    marker = markers[0]
    if marker["origin"] not in ("bootstrap", "import") or (origin and marker["origin"] != origin):
        raise RuntimeError("Conflicting initialization")
    if marker["state"] == "initializing" and origin and marker["generation"] == GENERATION:
        return True
    if (
        marker["state"] != "ready"
        or not conn.execute(
            "SELECT 1 FROM workspaces w JOIN users u ON u.ws=w.id WHERE u.id='owner'"
        ).fetchone()
    ):
        raise RuntimeError("Incomplete workspace")
    return False


def publish_ready(db: TxConn, origin: str) -> None:
    if not db.execute(
        "SELECT 1 FROM workspaces w JOIN users u ON u.ws=w.id WHERE u.id='owner'"
    ).fetchone():
        raise RuntimeError("No workspace owner")
    db.execute(
        "UPDATE agentos_schema_version SET state='ready' "
        "WHERE origin=%s AND generation=%s AND state='initializing'",
        (origin, GENERATION),
    )
