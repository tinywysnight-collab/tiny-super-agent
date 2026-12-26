"""Centralized and stateful cross-chunk secret redaction across traces, live frames, and OTLP JSONL."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

REDACTED = "[REDACTED]"
MAX_HOLDBACK_CHARS = 512

_SENSITIVE_DICT_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "cookies",
        "set-cookie",
        "x-api-key",
        "x-goog-api-key",
        "api-key",
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "id_token",
        "client_secret",
        "shared_secret",
        "shared_token",
        "worker_token",
        "metrics_token",
        "credential_key",
        "password",
        "passwd",
        "token",
        "secret",
        "verifier",
        "pat",
    }
)

_ENV_SECRET_VARS: tuple[str, ...] = (
    "AGENTOS_CREDENTIAL_KEY",
    "AGENTOS_METRICS_TOKEN",
    "AGENTOS_WORKER_TOKEN",
    "AGENTOS_SANDBOX_API_KEY",
    "AGENTOS_SANDBOX_INVENTORY_KEY",
    "AGENTOS_MODEL_KEY",
    "ZAI_API_KEY",
)

_SINGLE_VALUE_HEADERS: tuple[str, ...] = ("x-goog-api-key", "x-api-key")
_AUTH_HEADERS: tuple[str, ...] = ("authorization", "proxy-authorization")
_COOKIE_HEADERS: tuple[str, ...] = ("set-cookie", "cookie")
_HEADER_NAMES: tuple[str, ...] = (
    *_AUTH_HEADERS,
    *_COOKIE_HEADERS,
    *_SINGLE_VALUE_HEADERS,
)
_SENSITIVE_KEY_TUPLE: tuple[str, ...] = tuple(
    sorted(_SENSITIVE_DICT_KEYS, key=len, reverse=True)
)
_SENSITIVE_KEYS_ALT: str = "|".join(re.escape(k) for k in _SENSITIVE_KEY_TUPLE)
_HEADER_NAMES_ALT: str = "|".join(re.escape(h) for h in _HEADER_NAMES)
_SINGLE_HDR_ALT: str = "|".join(re.escape(h) for h in _SINGLE_VALUE_HEADERS)
_AUTH_HDR_ALT: str = "|".join(re.escape(h) for h in _AUTH_HEADERS)
_COOKIE_HDR_ALT: str = "|".join(re.escape(h) for h in _COOKIE_HEADERS)
_URL_USERINFO_RE = re.compile(
    r"""(?i)(\b(?:postgres(?:ql)?|https?|wss?|redis|amqp)://[^/\s:@?#'"<>]+:)([^/@?#\s'"<>]+)(@)"""
)

# Printable ASCII (0x21..0x7E) character classes that stop cleanly before CJK (> 0x7E) and quotes/braces:
# 1) Single-token API-key header value: printable ASCII excluding " ' , ; } and whitespace
_SINGLE_TOKEN_CH = r"""[!#$%&()*+\-./0-9:<=>?@A-Z\[\\\]^_`a-z|~]"""
# 2) Authorization scheme + space-separated ASCII credential token(s)
_AUTH_VAL_CH = r"""[A-Za-z0-9._~+/=:|%@$^-]"""
# 3) Cookie / Set-Cookie printable ASCII segments (includes ; , =) excluding " ' }
_COOKIE_SEG_CH = r"""[!#$%&()*+\-./0-9:<=>?@A-Z\[\\\]^_`a-z|~;,]"""
_CLOSED_QUOTED_SEG = r"""(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*')"""
_OPEN_QUOTED_SEG = r"""(?:"(?:\\.|[^"\\\r\n])*\\?|'(?:\\.|[^'\\\r\n])*\\?)"""
_COOKIE_UNIT = rf"(?:{_COOKIE_SEG_CH}|{_CLOSED_QUOTED_SEG})"
_OPEN_COOKIE_SEG = rf"(?:{_COOKIE_UNIT}+|{_COOKIE_UNIT}*{_OPEN_QUOTED_SEG})"
_NEXT_HDR_LOOKAHEAD = rf"(?!(?i:{_HEADER_NAMES_ALT})[ \t]*[:=]|{re.escape(REDACTED)})"

# Closed-delimiter quoted sensitive key/header patterns: once the closing unescaped quote
# arrives, the match is 100% complete even if it ends right at the end of the current chunk.
# Cookie / Set-Cookie are excluded here because a quoted first cookie value may be followed
# by `; second=value` on the same header.
_CLOSED_QUOTED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf'(?i)"(?:{_SENSITIVE_KEYS_ALT})"\s*:\s*"(?:\\.|[^"\\\r\n])*"'
    ),
    re.compile(
        rf'(?i)\\"(?:{_SENSITIVE_KEYS_ALT})\\"\s*:\s*\\"(?:[^"\\\r\n]|\\\\\\"|\\\\(?!")|\\[^"\\\r\n])*\\"'
    ),
    re.compile(
        rf"(?i)'(?:{_SENSITIVE_KEYS_ALT})'\s*:\s*'(?:\\.|[^'\\\r\n])*'"
    ),
    re.compile(
        rf"""(?i)(?<![A-Za-z0-9_-])(?:{_AUTH_HDR_ALT}|{_SINGLE_HDR_ALT})[ \t]*[:=][ \t]*{_CLOSED_QUOTED_SEG}"""
    ),
)

# Explicit ASCII credential-character boundaries (never Unicode \b, which treats CJK as \w,
# and never [^\r\n], which would consume trailing adjacent CJK characters > \x7e).
_STATIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    *_CLOSED_QUOTED_PATTERNS,
    re.compile(
        rf"""(?i)(?<![A-Za-z0-9_-])(?:{_AUTH_HDR_ALT})[ \t]*[:=][ \t]*{_NEXT_HDR_LOOKAHEAD}{_AUTH_VAL_CH}+(?:[ \t]+{_NEXT_HDR_LOOKAHEAD}{_AUTH_VAL_CH}+)*"""
    ),
    re.compile(
        rf"""(?i)(?<![A-Za-z0-9_-])(?:{_COOKIE_HDR_ALT})[ \t]*[:=][ \t]*{_NEXT_HDR_LOOKAHEAD}{_COOKIE_UNIT}+(?:[ \t]+{_NEXT_HDR_LOOKAHEAD}{_COOKIE_UNIT}+)*"""
    ),
    re.compile(
        rf"""(?i)(?<![A-Za-z0-9_-])(?:{_SINGLE_HDR_ALT})[ \t]*[:=][ \t]*{_SINGLE_TOKEN_CH}+"""
    ),
    re.compile(
        r"""(?i)(?<![A-Za-z0-9_])Bearer[ \t]+(?!(?:tokens?|auth(?:entication)?|connections?|credentials?|schemes?|modes?)(?![A-Za-z0-9_-]))[A-Za-z0-9._~+/=:|%@$^-]+(?![A-Za-z0-9._~+/=:|%@$^-])"""
    ),
    re.compile(r"""(?<![A-Za-z0-9_])(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{8,}(?![A-Za-z0-9])"""),
    re.compile(r"""(?<![A-Za-z0-9_])github_pat_[A-Za-z0-9_]{12,}(?![A-Za-z0-9_])"""),
    re.compile(r"""(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{12,}(?![A-Za-z0-9_-])"""),
    re.compile(r"""(?<![A-Za-z0-9_-])AIza[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])"""),
    re.compile(r"""(?<![A-Za-z0-9_-])gAAAAAB[A-Za-z0-9_-]{20,}=*(?![A-Za-z0-9_=-])"""),
)

_GH_PREFIXES: tuple[str, ...] = ("ghp_", "gho_", "ghu_", "ghs_", "ghr_")

_OPEN_GH_CLASSIC_RE = re.compile(r"^(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]*$")
_OPEN_GH_PAT_RE = re.compile(r"^github_pat_[A-Za-z0-9_]*$")
_OPEN_SK_RE = re.compile(r"^sk-[A-Za-z0-9_-]*$")
_OPEN_AIZA_RE = re.compile(r"^AIza[A-Za-z0-9_-]*$")
_OPEN_FERNET_RE = re.compile(r"^gAAAAAB[A-Za-z0-9_=-]*$")
_OPEN_BEARER_RE = re.compile(r"^(?i:bearer)(?:[ \t]*|[ \t]+[A-Za-z0-9._~+/=:|%@$^-]*)$")
_SENSITIVE_QUERY_KEYS: tuple[str, ...] = (
    "access_token",
    "refresh_token",
    "client_secret",
    "signature",
    "api_key",
    "password",
    "apikey",
    "passwd",
    "secret",
    "token",
    "key",
    "sig",
)
_SENSITIVE_QUERY_KEYS_ALT: str = "|".join(re.escape(k) for k in _SENSITIVE_QUERY_KEYS)
_SENSITIVE_QUERY_PARAM_RE = re.compile(
    rf"""(?i)(?<=[?&])(?:{_SENSITIVE_QUERY_KEYS_ALT})=[^&\s'"<>)\]}}]+"""
)
_OPEN_SENSITIVE_QUERY_PARAM_RE = re.compile(
    rf"""^(?i:{_SENSITIVE_QUERY_KEYS_ALT})=[^&\s'"<>)\]}}]*$"""
)
_URL_SCHEME_PREFIXES: tuple[str, ...] = (
    "postgresql://",
    "postgres://",
    "https://",
    "http://",
    "wss://",
    "ws://",
    "redis://",
    "amqp://",
)
_OPEN_URL_PRE_COLON_RE = re.compile(
    r"""(?i)^(?:postgres(?:ql)?|https?|wss?|redis|amqp)://[^/\s:@?#'"<>]{0,96}$"""
)
_OPEN_URL_USERINFO_RE = re.compile(
    r"""(?i)^(?:postgres(?:ql)?|https?|wss?|redis|amqp)://[^/\s:@?#'"<>]+:[^/@?#\s'"<>]*$"""
)
_OPEN_DQUOTED_KEY_RE = re.compile(
    rf'^"(?i:{_SENSITIVE_KEYS_ALT})"(?:\s*|\s*:(?:\s*|\s*"(?:\\.|[^"\\\r\n])*\\?))?$'
)
_OPEN_ESCAPED_DQUOTED_KEY_RE = re.compile(
    rf'^\\"(?i:{_SENSITIVE_KEYS_ALT})\\"(?:\s*|\s*:(?:\s*|\s*\\|\s*\\"(?:[^"\\\r\n]|\\\\\\"|\\\\(?!")|\\[^"\\\r\n])*(?:\\{{1,3}})?))?$'
)
_OPEN_SQUOTED_KEY_RE = re.compile(
    rf"^'(?i:{_SENSITIVE_KEYS_ALT})'(?:\s*|\s*:(?:\s*|\s*'(?:\\.|[^'\\\r\n])*\\?))?$"
)
_OPEN_QUOTED_VALUE_TAIL = r"""[ \t]*"(?:\\.|[^"\\\r\n])*\\?|[ \t]*'(?:\\.|[^'\\\r\n])*\\?"""
_OPEN_HDR_DQUOTE_TAIL_RE = re.compile(r'[:=][ \t]*"(?:\\.|[^"\\\r\n])*\\?$')
_OPEN_HDR_SQUOTE_TAIL_RE = re.compile(r"[:=][ \t]*'(?:\\.|[^'\\\r\n])*\\?$")
_OPEN_AUTH_HDR_RE = re.compile(
    rf"^(?i:{_AUTH_HDR_ALT})"
    rf"""(?:[ \t]*|[ \t]*[:=](?:[ \t]*|{_OPEN_QUOTED_VALUE_TAIL}|[ \t]*{_NEXT_HDR_LOOKAHEAD}{_AUTH_VAL_CH}+(?:[ \t]+(?:{_NEXT_HDR_LOOKAHEAD}{_AUTH_VAL_CH}+)?)*))$"""
)
_OPEN_COOKIE_HDR_RE = re.compile(
    rf"^(?i:{_COOKIE_HDR_ALT})"
    rf"""(?:[ \t]*|[ \t]*[:=](?:[ \t]*|[ \t]*{_NEXT_HDR_LOOKAHEAD}{_OPEN_COOKIE_SEG}(?:[ \t]+(?:{_NEXT_HDR_LOOKAHEAD}{_OPEN_COOKIE_SEG})?)*))$"""
)
_OPEN_SINGLE_HDR_RE = re.compile(
    rf"^(?i:{_SINGLE_HDR_ALT})"
    rf"""(?:[ \t]*|[ \t]*[:=](?:[ \t]*|{_OPEN_QUOTED_VALUE_TAIL}|[ \t]*{_SINGLE_TOKEN_CH}+))$"""
)


def _is_ascii_alnum(ch: str) -> bool:
    return ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9")


def _is_ascii_word(ch: str) -> bool:
    return _is_ascii_alnum(ch) or ch == "_"


def _is_sk_char(ch: str) -> bool:
    return _is_ascii_word(ch) or ch == "-"


def _is_fernet_char(ch: str) -> bool:
    return _is_sk_char(ch) or ch == "="


def _is_bearer_val_char(ch: str) -> bool:
    return _is_ascii_alnum(ch) or ch in '._~+/=:|%@$^-_'

def _is_query_secret_val_char(ch: str) -> bool:
    return "\x21" <= ch <= "\x7e" and ch not in "&'\"<>)]}"


def _is_single_hdr_val_char(ch: str) -> bool:
    return "\x21" <= ch <= "\x7e" and ch not in "\"',;}"


def _is_cookie_seg_char(ch: str) -> bool:
    return "\x21" <= ch <= "\x7e" and ch not in "\"'{}"


def _is_url_userinfo_val_char(ch: str) -> bool:
    return "\x21" <= ch <= "\x7e" and ch not in "@'\"<>"


_NEXT_HEADER_PREFIX_RE = re.compile(rf"^(?i:{_HEADER_NAMES_ALT})[ \t]*[:=]")
_NEXT_HEADER_NAME_WS_RE = re.compile(rf"^(?i:{_HEADER_NAMES_ALT})[ \t]+$")
_TRAILING_HEADER_PROBE_RE = re.compile(
    rf"([ \t]+(?:(?i:{_HEADER_NAMES_ALT})[ \t]+|[^ \t]*))$"
)


def _could_prefix_next_header(body: str) -> bool:
    if not body or len(body) > 64:
        return False
    body_low = body.lower()
    if any(h.startswith(body_low) for h in _HEADER_NAMES):
        return True
    return _NEXT_HEADER_NAME_WS_RE.fullmatch(body) is not None


def _extract_trailing_probe(unquoted_val: str) -> str:
    if not unquoted_val:
        return ""
    m = _TRAILING_HEADER_PROBE_RE.search(unquoted_val)
    if m is None:
        return ""
    cand = m.group(1)
    cand_body = cand.lstrip(" \t")
    if not cand_body or _could_prefix_next_header(cand_body):
        return cand
    return ""


def _scan_auth_initial_probe(tail: str) -> tuple[bool, bool, str]:
    sep_idx = -1
    for i, ch in enumerate(tail):
        if ch in (":", "="):
            sep_idx = i
            break
    if sep_idx < 0:
        return True, True, ""
    after_sep = tail[sep_idx + 1 :]
    if not after_sep.strip(" \t"):
        return False, True, ""
    return False, False, _extract_trailing_probe(after_sep)


def _scan_cookie_quote_state(tail: str) -> tuple[bool, str | None, bool, str]:
    sep_idx = -1
    for i, ch in enumerate(tail):
        if ch in (":", "="):
            sep_idx = i
            break
    if sep_idx < 0:
        return True, None, False, ""
    after_sep = tail[sep_idx + 1 :]
    q: str | None = None
    esc = False
    unquoted_since_quote = ""
    for ch in after_sep:
        if q is not None:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == q:
                q = None
                unquoted_since_quote = ""
        elif ch in ('"', "'"):
            q = ch
            esc = False
            unquoted_since_quote = ""
        else:
            unquoted_since_quote += ch
    if q is not None:
        return False, q, esc, ""
    return False, None, False, _extract_trailing_probe(unquoted_since_quote)


def _header_quote_override(
    tail: str, default_pred: Callable[[str], bool]
) -> tuple[bool, Callable[[str], bool], str | None]:
    if _OPEN_HDR_DQUOTE_TAIL_RE.search(tail):
        return True, (lambda ch: ch not in ('"', "\r", "\n")), '"'
    if _OPEN_HDR_SQUOTE_TAIL_RE.search(tail):
        return True, (lambda ch: ch not in ("'", "\r", "\n")), "'"
    return True, default_pred, None


def runtime_env_secrets() -> tuple[str, ...]:
    """Collect active non-empty deployment secrets from environment variables (longest first)."""
    import psycopg

    found: set[str] = set()
    for var in _ENV_SECRET_VARS:
        raw = os.getenv(var, "").strip()
        if len(raw) >= 4:
            found.add(raw)
        if var == "AGENTOS_CREDENTIAL_KEY" and "," in raw:
            for part in raw.split(","):
                sub = part.strip()
                if len(sub) >= 4:
                    found.add(sub)
    worker_map_raw = os.getenv("AGENTOS_WORKER_TOKENS", "").strip()
    if worker_map_raw:
        try:
            parsed = json.loads(worker_map_raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            for val in parsed.values():
                if isinstance(val, str) and len(val.strip()) >= 4:
                    found.add(val.strip())
    for dsn_var in ("AGENTOS_DB", "AGENTOS_TEST_DB_URL"):
        dsn_raw = os.getenv(dsn_var, "").strip()
        if dsn_raw:
            try:
                dsn_parsed = urlsplit(dsn_raw)
                if dsn_parsed.password and len(dsn_parsed.password) >= 4:
                    found.add(dsn_parsed.password)
                    unq = unquote(dsn_parsed.password)
                    if len(unq) >= 4:
                        found.add(unq)
            except ValueError:
                pass
            with suppress(psycopg.Error, ValueError):
                conn_dict = psycopg.conninfo.conninfo_to_dict(dsn_raw)
                libpq_pw = conn_dict.get("password")
                if isinstance(libpq_pw, str) and len(libpq_pw.strip()) >= 4:
                    found.add(libpq_pw.strip())
    key_file = os.getenv("AGENTOS_MODEL_KEY_FILE", "").strip()
    candidate_files = [Path(key_file)] if key_file else [Path(".secrets/zai-key")]
    for cand_path in candidate_files:
        try:
            if cand_path.is_file():
                kf_val = cand_path.read_text(encoding="utf-8", errors="ignore").strip()
                if 4 <= len(kf_val) <= 4096:
                    found.add(kf_val)
        except OSError:
            pass
    return tuple(sorted(found, key=len, reverse=True))


def redact_text(text: str, *, extra_secrets: tuple[str, ...] | None = None) -> str:
    """Scrub credentials, auth headers, JSON secret fields, URL query keys, and runtime secrets from a string."""
    if not text:
        return text
    out = _URL_USERINFO_RE.sub(rf"\1{REDACTED}\3", text)
    out = _SENSITIVE_QUERY_PARAM_RE.sub(REDACTED, out)
    secrets = extra_secrets if extra_secrets is not None else runtime_env_secrets()
    for sec in secrets:
        if sec and sec in out:
            out = out.replace(sec, REDACTED)
    for pattern in _STATIC_PATTERNS:
        out = pattern.sub(REDACTED, out)
    return out


def redact_value(value: Any, *, extra_secrets: tuple[str, ...] | None = None) -> Any:
    """Recursively scrub credentials from strings (including JSON-encoded strings), bytes, dicts, and lists."""
    secrets = extra_secrets if extra_secrets is not None else runtime_env_secrets()
    return _redact_inner(value, secrets, depth=0)


def _redact_inner(value: Any, secrets: tuple[str, ...], *, depth: int = 0) -> Any:
    if isinstance(value, str):
        if depth < 12 and len(value) >= 2 and value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
            if isinstance(parsed, (dict, list)):
                cleaned_parsed = _redact_inner(parsed, secrets, depth=depth + 1)
                serialized = (
                    json.dumps(cleaned_parsed, ensure_ascii=False)
                    if cleaned_parsed != parsed
                    else value
                )
                return redact_text(serialized, extra_secrets=secrets)
        return redact_text(value, extra_secrets=secrets)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw_bytes = bytes(value)
        if not raw_bytes:
            return ""
        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return REDACTED
        return _redact_inner(decoded, secrets, depth=depth)
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
        for k, v in value.items():
            key_norm = str(k).strip().lower() if isinstance(k, str) else ""
            if key_norm in _SENSITIVE_DICT_KEYS:
                if isinstance(v, (str, bytes, bytearray, memoryview)):
                    cleaned[k] = REDACTED if len(v) > 0 else v
                elif isinstance(v, (dict, list, tuple)):
                    cleaned[k] = REDACTED
                else:
                    cleaned[k] = v
            else:
                cleaned[k] = _redact_inner(v, secrets, depth=depth + 1)
        return cleaned
    if isinstance(value, list):
        return [_redact_inner(item, secrets, depth=depth + 1) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_inner(item, secrets, depth=depth + 1) for item in value)
    return value


def _candidate_at(
    buf: str,
    idx: int,
    secrets: tuple[str, ...],
) -> tuple[bool, Callable[[str], bool] | None, str | None]:
    """Check whether `buf[idx:]` is an incomplete trigger prefix or open secret reaching `len(buf)`.

    Returns `(is_candidate, overflow_char_predicate, closing_quote_char)`.
    """
    tail = buf[idx:]
    tail_len = len(tail)
    tail_low = tail.lower()

    for sec in secrets:
        if tail_len < len(sec) and sec.startswith(tail):
            return True, None, None

    first = tail[0]
    first_low = tail_low[0]

    # Trailing backslash at chunk boundary could begin `\"Cookie\": ...`
    if first == "\\":
        if tail_len == 1:
            return True, None, '"'
        if tail.startswith('\\"'):
            for k in _SENSITIVE_KEY_TUPLE:
                esc_key = f'\\"{k}\\"'
                if tail_len <= len(esc_key) and esc_key.startswith(tail_low):
                    return True, None, '"'
            if _OPEN_ESCAPED_DQUOTED_KEY_RE.fullmatch(tail):
                return True, (lambda ch: ch not in ('"', "\r", "\n")), '"'

    # Quoted JSON/key-value sensitive key candidates ("Cookie": "...", "password": "...", 'token': '...')
    if first in ('"', "'"):
        for k in _SENSITIVE_KEY_TUPLE:
            quoted_key = f"{first}{k}{first}"
            if tail_len <= len(quoted_key) and quoted_key.startswith(tail_low):
                return True, None, first
        pattern = _OPEN_DQUOTED_KEY_RE if first == '"' else _OPEN_SQUOTED_KEY_RE
        if pattern.fullmatch(tail):
            q_char = first
            return True, (lambda ch, q=q_char: ch not in (q, "\r", "\n")), q_char

    # Query-string sensitive parameters (`?api_key=...`, `&token=...`)
    if idx > 0 and buf[idx - 1] in ("?", "&"):
        for qk in _SENSITIVE_QUERY_KEYS:
            q_pref = f"{qk}="
            if tail_len < len(q_pref) and q_pref.startswith(tail_low):
                return True, _is_query_secret_val_char, None
        if _OPEN_SENSITIVE_QUERY_PARAM_RE.fullmatch(tail):
            return True, _is_query_secret_val_char, None

    # Candidates requiring non-word (`[A-Za-z0-9_]`) left boundary
    left_non_word = idx == 0 or not _is_ascii_word(buf[idx - 1])
    if left_non_word:
        if first_low == "g":
            for pref in _GH_PREFIXES:
                if tail_len < len(pref) and pref.startswith(tail):
                    return True, _is_ascii_alnum, None
            if _OPEN_GH_CLASSIC_RE.fullmatch(tail):
                return True, _is_ascii_alnum, None
            if tail_len < 11 and "github_pat_".startswith(tail):
                return True, _is_ascii_word, None
            if _OPEN_GH_PAT_RE.fullmatch(tail):
                return True, _is_ascii_word, None
        if first_low == "b":
            if tail_len < 6 and "bearer".startswith(tail_low):
                return True, _is_bearer_val_char, None
            if _OPEN_BEARER_RE.fullmatch(tail):
                return True, _is_bearer_val_char, None
        if first_low in ("p", "h", "w", "r", "a"):
            for scheme in _URL_SCHEME_PREFIXES:
                if tail_len < len(scheme) and scheme.startswith(tail_low):
                    return True, _is_url_userinfo_val_char, "url_pre"
            if _OPEN_URL_PRE_COLON_RE.fullmatch(tail):
                return True, _is_url_userinfo_val_char, "url_pre"
            if _OPEN_URL_USERINFO_RE.fullmatch(tail):
                return True, _is_url_userinfo_val_char, None

    # Candidates requiring non-`[A-Za-z0-9_-]` left boundary
    left_non_sk = idx == 0 or not _is_sk_char(buf[idx - 1])
    if left_non_sk:
        if first == "s":
            if tail_len < 3 and "sk-".startswith(tail):
                return True, _is_sk_char, None
            if _OPEN_SK_RE.fullmatch(tail):
                return True, _is_sk_char, None
        if first == "A":
            if tail_len < 4 and "AIza".startswith(tail):
                return True, _is_sk_char, None
            if _OPEN_AIZA_RE.fullmatch(tail):
                return True, _is_sk_char, None
        if first == "g":
            if tail_len < 7 and "gAAAAAB".startswith(tail):
                return True, _is_fernet_char, None
            if _OPEN_FERNET_RE.fullmatch(tail):
                return True, _is_fernet_char, None
        if first_low in ("a", "p"):
            for ah in _AUTH_HEADERS:
                if tail_len < len(ah) and ah.startswith(tail_low):
                    return True, _is_bearer_val_char, "auth"
            if _OPEN_AUTH_HDR_RE.fullmatch(tail):
                is_cand, pred, auth_q = _header_quote_override(tail, _is_bearer_val_char)
                return is_cand, pred, (auth_q if auth_q is not None else "auth")
        if first_low in ("c", "s"):
            for h in _COOKIE_HEADERS:
                if tail_len < len(h) and h.startswith(tail_low):
                    return True, _is_cookie_seg_char, "cookie"
            if _OPEN_COOKIE_HDR_RE.fullmatch(tail):
                return True, _is_cookie_seg_char, "cookie"
        if first_low == "x":
            for h in _SINGLE_VALUE_HEADERS:
                if tail_len < len(h) and h.startswith(tail_low):
                    return True, _is_single_hdr_val_char, None
            if _OPEN_SINGLE_HDR_RE.fullmatch(tail):
                return _header_quote_override(tail, _is_single_hdr_val_char)

    return False, None, None


class StreamRedactor:
    """Stateful lookahead redactor preventing credential leaks across streaming chunk boundaries."""

    def __init__(self, *, max_holdback_chars: int = MAX_HOLDBACK_CHARS) -> None:
        self._max_holdback = max(64, max_holdback_chars)
        self._pending = ""
        self._ov_mode: str | None = None
        self._ov_pred: Callable[[str], bool] | None = None
        self._ov_quote: str | None = None
        self._ov_escaped_json: bool = False
        self._ov_backslash_run: int = 0
        self._ov_cookie_quote: str | None = None
        self._ov_cookie_escaped: bool = False
        self._ov_probe: str = ""
        self._ov_awaiting_sep: bool = False
        self._ov_awaiting_val: bool = False
        self._ov_allow_val_quote: bool = False
        self._ov_json_ws: bool = False
        self._secrets: tuple[str, ...] = runtime_env_secrets()

    def _reset_overflow(self) -> None:
        self._ov_mode = None
        self._ov_pred = None
        self._ov_quote = None
        self._ov_escaped_json = False
        self._ov_backslash_run = 0
        self._ov_cookie_quote = None
        self._ov_cookie_escaped = False
        self._ov_probe = ""
        self._ov_awaiting_sep = False
        self._ov_awaiting_val = False
        self._ov_allow_val_quote = False
        self._ov_json_ws = False

    def _enter_overflow(
        self,
        tail: str,
        hold_pred: Callable[[str], bool] | None,
        hold_mode_or_quote: str | None,
    ) -> None:
        self._reset_overflow()
        if hold_mode_or_quote in ('"', "'") and hold_pred is not None:
            if tail.startswith('\\"'):
                end_k = tail.find('\\"', 2)
                rest = tail[end_k + 2 :] if end_k >= 2 else ""
                if ":" not in rest:
                    self._ov_mode = "token"
                    self._ov_pred = _is_single_hdr_val_char
                    self._ov_awaiting_sep = True
                    self._ov_awaiting_val = True
                    self._ov_allow_val_quote = True
                    self._ov_escaped_json = True
                    self._ov_json_ws = True
                    return
                after_colon = rest.split(":", 1)[1].strip()
                if not after_colon or after_colon == "\\":
                    self._ov_mode = "token"
                    self._ov_pred = _is_single_hdr_val_char
                    self._ov_awaiting_val = True
                    self._ov_allow_val_quote = True
                    self._ov_escaped_json = True
                    self._ov_json_ws = True
                    self._ov_backslash_run = 1 if after_colon == "\\" else 0
                    return
            elif tail[0] in ('"', "'"):
                q_key = tail[0]
                end_k = tail.find(q_key, 1)
                rest = tail[end_k + 1 :] if end_k >= 1 else ""
                if ":" not in rest:
                    self._ov_mode = "token"
                    self._ov_pred = _is_single_hdr_val_char
                    self._ov_awaiting_sep = True
                    self._ov_awaiting_val = True
                    self._ov_allow_val_quote = True
                    self._ov_json_ws = True
                    return
                after_colon = rest.split(":", 1)[1]
                if not after_colon.strip():
                    self._ov_mode = "token"
                    self._ov_pred = _is_single_hdr_val_char
                    self._ov_awaiting_val = True
                    self._ov_allow_val_quote = True
                    self._ov_json_ws = True
                    return
            self._ov_mode = "quoted"
            self._ov_quote = hold_mode_or_quote
            self._ov_escaped_json = tail.startswith('\\"')
            self._ov_backslash_run = len(tail) - len(tail.rstrip("\\"))
            return
        if hold_mode_or_quote == "auth":
            self._ov_mode = "auth"
            aw_sep, aw_val, init_probe = _scan_auth_initial_probe(tail)
            self._ov_awaiting_sep = aw_sep
            self._ov_awaiting_val = aw_val
            self._ov_allow_val_quote = True
            self._ov_probe = init_probe
            return
        if hold_mode_or_quote == "cookie":
            self._ov_mode = "cookie"
            aw_sep, q, esc, init_probe = _scan_cookie_quote_state(tail)
            self._ov_awaiting_sep = aw_sep
            self._ov_cookie_quote = q
            self._ov_cookie_escaped = esc
            self._ov_probe = init_probe
            return
        self._ov_mode = "token"
        self._ov_pred = hold_pred or _is_bearer_val_char
        low = tail.lower()
        if low.startswith(_SINGLE_VALUE_HEADERS):
            aw_sep, aw_val, _ = _scan_auth_initial_probe(tail)
            self._ov_awaiting_sep = aw_sep
            self._ov_awaiting_val = aw_val
            self._ov_allow_val_quote = True
        elif low.startswith("bearer") and not tail[6:].strip(" \t"):
            self._ov_awaiting_val = True

    def _consume_overflow_tail(self, piece: str) -> str:
        if self._ov_mode is None:
            return piece
        idx = 0
        n = len(piece)

        ws_chars = (" ", "\t", "\r", "\n") if self._ov_json_ws else (" ", "\t")

        if self._ov_awaiting_sep:
            while idx < n and piece[idx] in ws_chars:
                idx += 1
            if idx == n:
                return ""
            if piece[idx] in (":", "="):
                self._ov_awaiting_sep = False
                idx += 1
            else:
                self._reset_overflow()
                return piece[idx:]

        if self._ov_awaiting_val:
            if self._ov_escaped_json and self._ov_backslash_run == 1:
                if piece[idx] == '"':
                    self._reset_overflow()
                    self._ov_mode = "quoted"
                    self._ov_quote = '"'
                    self._ov_escaped_json = True
                    idx += 1
                else:
                    self._ov_backslash_run = 0
                    self._ov_awaiting_val = False
            else:
                while idx < n and piece[idx] in ws_chars:
                    idx += 1
                if idx == n:
                    return ""
                if self._ov_allow_val_quote and self._ov_escaped_json and piece[idx] == "\\":
                    if idx + 1 == n:
                        self._ov_backslash_run = 1
                        return ""
                    if piece[idx + 1] == '"':
                        self._reset_overflow()
                        self._ov_mode = "quoted"
                        self._ov_quote = '"'
                        self._ov_escaped_json = True
                        idx += 2
                    else:
                        self._ov_awaiting_val = False
                else:
                    self._ov_awaiting_val = False
                    if self._ov_allow_val_quote and piece[idx] in ('"', "'"):
                        q_open = piece[idx]
                        was_escaped = self._ov_escaped_json
                        self._reset_overflow()
                        self._ov_mode = "quoted"
                        self._ov_quote = q_open
                        self._ov_escaped_json = was_escaped
                        idx += 1

        if self._ov_mode == "token":
            pred = self._ov_pred or _is_bearer_val_char
            while idx < n and pred(piece[idx]):
                idx += 1
            if idx == n:
                return ""
            self._reset_overflow()
            return piece[idx:]

        if self._ov_mode == "quoted":
            q_char = self._ov_quote or '"'
            while idx < n:
                ch = piece[idx]
                if ch in ("\r", "\n"):
                    self._reset_overflow()
                    return piece[idx:]
                if ch == "\\":
                    self._ov_backslash_run += 1
                    idx += 1
                    continue
                is_closing = (
                    (ch == '"' and self._ov_backslash_run == 1)
                    if self._ov_escaped_json
                    else (ch == q_char and (self._ov_backslash_run % 2 == 0))
                )
                self._ov_backslash_run = 0
                idx += 1
                if is_closing:
                    self._reset_overflow()
                    return piece[idx:]
            return ""

        if self._ov_mode == "auth":
            while idx < n:
                ch = piece[idx]
                if not self._ov_probe:
                    if _is_bearer_val_char(ch):
                        idx += 1
                        continue
                    if ch in (" ", "\t"):
                        self._ov_probe = ch
                        idx += 1
                        continue
                    self._reset_overflow()
                    return piece[idx:]
                self._ov_probe += ch
                body = self._ov_probe.lstrip(" \t")
                if not body:
                    idx += 1
                    continue
                if _NEXT_HEADER_PREFIX_RE.match(body):
                    saved = self._ov_probe
                    self._reset_overflow()
                    return saved + piece[idx + 1 :]
                if _could_prefix_next_header(body):
                    idx += 1
                    continue
                if all(_is_bearer_val_char(c) for c in body):
                    self._ov_probe = ""
                    idx += 1
                    continue
                prev = body[:-1]
                stripped_prev = prev.rstrip(" \t")
                if stripped_prev and all(_is_bearer_val_char(c) for c in stripped_prev):
                    # `stripped_prev` was a valid continuation token of Authorization; re-evaluate `ch`
                    self._ov_probe = prev[len(stripped_prev) :]
                    continue
                saved = self._ov_probe
                self._reset_overflow()
                return saved + piece[idx + 1 :]
            return ""

        # `self._ov_mode == "cookie"`
        while idx < n:
            ch = piece[idx]
            if self._ov_cookie_quote is not None:
                if ch in ("\r", "\n"):
                    self._reset_overflow()
                    return piece[idx:]
                if self._ov_cookie_escaped:
                    self._ov_cookie_escaped = False
                    idx += 1
                    continue
                if ch == "\\":
                    self._ov_cookie_escaped = True
                    idx += 1
                    continue
                if ch == self._ov_cookie_quote:
                    self._ov_cookie_quote = None
                    idx += 1
                    continue
                idx += 1
                continue

            if not self._ov_probe:
                if ch in ('"', "'"):
                    self._ov_cookie_quote = ch
                    self._ov_cookie_escaped = False
                    idx += 1
                    continue
                if _is_cookie_seg_char(ch):
                    idx += 1
                    continue
                if ch in (" ", "\t"):
                    self._ov_probe = ch
                    idx += 1
                    continue
                self._reset_overflow()
                return piece[idx:]

            self._ov_probe += ch
            body = self._ov_probe.lstrip(" \t")
            if not body:
                idx += 1
                continue
            if _NEXT_HEADER_PREFIX_RE.match(body):
                saved = self._ov_probe
                self._reset_overflow()
                return saved + piece[idx + 1 :]
            if _could_prefix_next_header(body):
                idx += 1
                continue
            if len(body) == 1:
                if ch in ('"', "'"):
                    self._ov_probe = ""
                    self._ov_cookie_quote = ch
                    self._ov_cookie_escaped = False
                    idx += 1
                    continue
                if _is_cookie_seg_char(ch):
                    self._ov_probe = ""
                    idx += 1
                    continue
                saved = self._ov_probe
                self._reset_overflow()
                return saved + piece[idx + 1 :]
            prev = body[:-1]
            stripped_prev = prev.rstrip(" \t")
            ws_tail = prev[len(stripped_prev) :]
            self._ov_probe = ws_tail
            # Do not advance `idx`; re-process `piece[idx]` (`ch`) with `stripped_prev` consumed as cookie text
        return ""

    def push(self, delta_piece: str) -> str:
        """Ingest a streaming delta chunk and return only the confirmed-safe redacted prefix."""
        if not delta_piece:
            return ""
        remaining = self._consume_overflow_tail(delta_piece)
        if not remaining:
            return ""
        self._pending += remaining

        # Closed-delimiter quoted sensitive key/header matches are already terminated by their
        # closing unescaped quote even when that quote sits at the very end of `self._pending`.
        # Scrub them first so their closing quote cannot be mistaken for a new opening quote.
        buf = self._pending
        for closed_pat in _CLOSED_QUOTED_PATTERNS:
            buf = closed_pat.sub(REDACTED, buf)
        self._pending = buf
        n = len(buf)

        hold_idx = n
        hold_pred: Callable[[str], bool] | None = None
        hold_quote: str | None = None
        for i in range(n):
            is_cand, pred, q_char = _candidate_at(buf, i, self._secrets)
            if is_cand:
                hold_idx = i
                hold_pred = pred
                hold_quote = q_char
                break

        # Never split an ASCII credential token right across hold_idx
        if 0 < hold_idx < n and _is_bearer_val_char(buf[hold_idx - 1]) and _is_bearer_val_char(
            buf[hold_idx]
        ):
            while hold_idx > 0 and _is_bearer_val_char(buf[hold_idx - 1]):
                hold_idx -= 1

        emitted = ""
        if hold_idx > 0:
            emitted = redact_text(buf[:hold_idx], extra_secrets=self._secrets)
            self._pending = buf[hold_idx:]

        if len(self._pending) > self._max_holdback:
            self._enter_overflow(self._pending, hold_pred, hold_quote)
            self._pending = ""
            return emitted + REDACTED

        return emitted

    def finish(self) -> str:
        """Flush and redact any remaining buffered text on clean end-of-stream."""
        if self._ov_probe and not self._ov_probe.strip():
            self._pending = self._ov_probe + self._pending
        self._reset_overflow()
        if not self._pending:
            return ""
        tail = redact_text(self._pending, extra_secrets=self._secrets)
        self._pending = ""
        return tail

    def abort(self) -> str:
        """Flush confirmed-safe prefix and replace any unfinished secret candidate with [REDACTED]."""
        if self._ov_probe and not self._ov_probe.strip():
            self._pending = self._ov_probe + self._pending
        self._reset_overflow()
        if not self._pending:
            return ""
        buf = self._pending
        for closed_pat in _CLOSED_QUOTED_PATTERNS:
            buf = closed_pat.sub(REDACTED, buf)
        self._pending = ""
        n = len(buf)
        hold_idx = n
        for i in range(n):
            is_cand, _pred, q_mode = _candidate_at(buf, i, self._secrets)
            if is_cand and q_mode != "url_pre":
                hold_idx = i
                break
        safe = redact_text(buf[:hold_idx], extra_secrets=self._secrets) if hold_idx > 0 else ""
        if hold_idx < n:
            return safe + REDACTED
        return safe


def slice_utf8_frames(text: str, max_bytes: int = 3200) -> list[str]:
    """Slice an already-redacted string into valid UTF-8 chunks each <= `max_bytes` bytes."""
    if max_bytes < 16:
        raise ValueError("max_bytes must be at least 16")
    if not text:
        return []
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return [text]
    frames: list[str] = []
    pos = 0
    total = len(encoded)
    while pos < total:
        end = min(total, pos + max_bytes)
        if end < total:
            while end > pos and (encoded[end] & 0xC0) == 0x80:
                end -= 1
        frames.append(encoded[pos:end].decode("utf-8"))
        pos = end
    return frames


_ECHOED_PAYLOAD_CUTOFF_RE = re.compile(
    r"(?:\b(?:received|echoed|original|raw|sent|input)\s+(?:request|payload|body)\b"
    r"|\brequest\s*(?:body|payload)\s*[:=]"
    r"|\bpayload\s*(?:received|sent)\s*[:=])",
    re.IGNORECASE,
)
_URL_QUERY_RE = re.compile(
    r"""(\b(?:https?|wss?)://[^\s'"<>?#)]+|(?<!\w)\[endpoint\][^\s'"<>?#)]*)(\?[^#\s'"<>)\]}]+)""",
    re.IGNORECASE,
)
_BARE_SENSITIVE_QUERY_RE = re.compile(
    r"""(?i)([?&])(?:api_key|apikey|key|token|access_token|secret|password|sig|signature)=[^&\s'"<>)\]}]+"""
)
_ECHOED_DICT_CONTAINER_KEYS: frozenset[str] = frozenset(
    {
        "request",
        "request_body",
        "original_request",
        "sent_payload",
        "messages",
        "prompt",
        "contents",
        "input",
    }
)
ENDPOINT_PLACEHOLDER = "[endpoint]"


def _compile_endpoint_patterns(endpoint_urls: Sequence[str]) -> list[re.Pattern[str]]:
    authorities: set[str] = set()
    hosts: set[str] = set()
    for raw in endpoint_urls:
        if not raw or not raw.strip():
            continue
        candidate = raw.strip()
        try:
            parsed = urlsplit(candidate if "://" in candidate else f"https://{candidate}")
        except ValueError:
            continue
        if parsed.netloc:
            if parsed.scheme and "://" in candidate:
                authorities.add(f"{parsed.scheme}://{parsed.netloc}")
            hosts.add(parsed.netloc)
        host = parsed.hostname
        if host and (
            "." in host or ":" in host or "-" in host or host.lower() == "localhost"
        ):
            hosts.add(host)
    patterns: list[re.Pattern[str]] = [
        re.compile(re.escape(auth), re.IGNORECASE)
        for auth in sorted(authorities, key=len, reverse=True)
    ]
    patterns.extend(
        re.compile(rf"(?i)(?<![A-Za-z0-9._-]){re.escape(tok)}(?![A-Za-z0-9._-])")
        for tok in sorted(hosts, key=len, reverse=True)
    )
    return patterns


def _trim_preserving_placeholders(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    cut = max(1, limit - 1) if limit >= 2 else limit
    for marker in (REDACTED, ENDPOINT_PLACEHOLDER):
        start = max(0, cut - len(marker) + 1)
        idx = text.find(marker, start, cut + len(marker))
        if idx != -1 and idx < cut < idx + len(marker):
            cut = idx
    prefix = text[:cut].rstrip()
    return f"{prefix}…" if limit >= 2 else prefix[:limit]


def scrub_diagnostic_text(
    text: str,
    *,
    endpoint_urls: Sequence[str] = (),
    max_chars: int = 512,
    extra_secrets: tuple[str, ...] | None = None,
) -> str:
    """Scrub echoed payloads, URL query strings, endpoint hosts, and credentials from diagnostic prose."""
    if not text:
        return ""
    working = text
    m_echo = _ECHOED_PAYLOAD_CUTOFF_RE.search(working)
    if m_echo is not None:
        working = (
            working[: m_echo.start()].rstrip(" :;,-—.\r\n\t")
            if m_echo.start() > 0
            else "[echoed request omitted]"
        )
    working = _URL_QUERY_RE.sub(rf"\1?{REDACTED}", working)
    for pat in _compile_endpoint_patterns(endpoint_urls):
        working = pat.sub(ENDPOINT_PLACEHOLDER, working)
    working = _URL_QUERY_RE.sub(rf"\1?{REDACTED}", working)
    working = _BARE_SENSITIVE_QUERY_RE.sub(rf"\1{REDACTED}", working)
    secrets = extra_secrets if extra_secrets is not None else runtime_env_secrets()
    working = redact_text(working, extra_secrets=secrets)
    working = working.replace("\r\n", "\n").replace("\r", "\n")
    working = re.sub(r"[ \t]{2,}", " ", working)
    working = re.sub(r"\n{3,}", "\n\n", working).strip()
    return _trim_preserving_placeholders(working, max_chars)


def _scrub_diagnostic_node(
    value: Any,
    *,
    endpoint_patterns: Sequence[re.Pattern[str]],
    endpoint_urls: Sequence[str],
    secrets: tuple[str, ...],
    depth: int,
) -> Any:
    if depth >= 10:
        return "[truncated]"
    if isinstance(value, str):
        return scrub_diagnostic_text(
            value,
            endpoint_urls=endpoint_urls,
            max_chars=2048,
            extra_secrets=secrets,
        )
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw_b = bytes(value)
        if not raw_b:
            return ""
        try:
            dec = raw_b.decode("utf-8")
        except UnicodeDecodeError:
            return REDACTED
        return scrub_diagnostic_text(
            dec,
            endpoint_urls=endpoint_urls,
            max_chars=2048,
            extra_secrets=secrets,
        )
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for raw_k, raw_v in value.items():
            key_str = str(raw_k)
            key_norm = key_str.strip().lower()
            if key_norm in _SENSITIVE_DICT_KEYS:
                cleaned[key_str] = REDACTED
            elif (
                key_norm in _ECHOED_DICT_CONTAINER_KEYS
                and isinstance(raw_v, (Mapping, list, tuple, str, bytes, bytearray, memoryview))
                and raw_v
            ):
                cleaned[key_str] = "[omitted]"
            else:
                cleaned[key_str] = _scrub_diagnostic_node(
                    raw_v,
                    endpoint_patterns=endpoint_patterns,
                    endpoint_urls=endpoint_urls,
                    secrets=secrets,
                    depth=depth + 1,
                )
        return cleaned
    if isinstance(value, (list, tuple)):
        return [
            _scrub_diagnostic_node(
                item,
                endpoint_patterns=endpoint_patterns,
                endpoint_urls=endpoint_urls,
                secrets=secrets,
                depth=depth + 1,
            )
            for item in list(value)[:32]
        ]
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return scrub_diagnostic_text(
        str(value),
        endpoint_urls=endpoint_urls,
        max_chars=512,
        extra_secrets=secrets,
    )


def scrub_diagnostic_detail(
    value: Any,
    *,
    endpoint_urls: Sequence[str] = (),
    max_bytes: int = 4096,
    extra_secrets: tuple[str, ...] | None = None,
) -> dict[str, Any] | None:
    """Recursively scrub and cap a structured error detail object to `max_bytes` UTF-8 JSON."""
    if value is None:
        return None
    secrets = extra_secrets if extra_secrets is not None else runtime_env_secrets()
    patterns = _compile_endpoint_patterns(endpoint_urls)
    cleaned = _scrub_diagnostic_node(
        value,
        endpoint_patterns=patterns,
        endpoint_urls=endpoint_urls,
        secrets=secrets,
        depth=0,
    )
    out_dict: dict[str, Any] = (
        cleaned if isinstance(cleaned, dict) else {"detail": cleaned}
    )
    serialized = json.dumps(out_dict, ensure_ascii=False, default=str)
    if len(serialized.encode("utf-8")) <= max_bytes:
        return out_dict
    budget = max(64, max_bytes - 64)
    slices = slice_utf8_frames(serialized, max_bytes=budget)
    preview = _trim_preserving_placeholders(slices[0] if slices else "", budget)
    while preview and (
        len(
            json.dumps(
                {"_preview": preview, "_truncated": True}, ensure_ascii=False
            ).encode("utf-8")
        )
        > max_bytes
    ):
        preview = _trim_preserving_placeholders(preview[:-16], max(16, len(preview) - 16))
    return {"_preview": preview, "_truncated": True}
