"""Shared Fernet/MultiFernet symmetric encryption helper for server-side credentials."""

import os

from cryptography.fernet import Fernet, MultiFernet

from .store import Problem


def cipher() -> MultiFernet:
    raw = os.getenv("AGENTOS_CREDENTIAL_KEY", "")
    keys = [part.strip() for part in raw.split(",") if part.strip()]
    if not keys:
        raise Problem(503, "credential_key_missing", definite=True)
    try:
        return MultiFernet([Fernet(k) for k in keys])
    except ValueError as exc:
        raise Problem(503, "credential_key_invalid", definite=True) from exc
