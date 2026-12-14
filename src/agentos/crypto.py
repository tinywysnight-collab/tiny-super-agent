"""Shared Fernet symmetric encryption helper for server-side credentials."""

import os

from cryptography.fernet import Fernet

from .store import Problem


def cipher() -> Fernet:
    key = os.getenv("AGENTOS_CREDENTIAL_KEY")
    if not key:
        raise Problem(503, "credential_key_missing", definite=True)
    try:
        return Fernet(key)
    except ValueError as exc:
        raise Problem(503, "credential_key_invalid", definite=True) from exc
