"""Passcode gate for Mickey.

The passcode and the signing secret come from the environment (or .env),
never from the repository.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import posixpath
import time
from pathlib import Path
from urllib.parse import unquote

COOKIE = "mickey_pass"
DEFAULT_DAYS = 365
MAX_DAYS = 3650

# What a visitor may reach without the pass.
OPEN_PREFIXES = ("/static/", "/api/health", "/api/unlock", "/lock")
OPEN_EXACT = ("/manifest.webmanifest", "/sw.js", "/favicon.ico")
# The app shell is served through "/" only, after the pass is in place.
CLOSED_EXACT = ("/static/index.html",)


def load_env(path: Path) -> None:
    """Read KEY=value lines from .env, without overriding real environment values."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def passcode() -> str:
    return (os.environ.get("MICKEY_PASSCODE") or "").strip()


def enabled() -> bool:
    """No passcode set means the app stays open (local dev and tests)."""
    return bool(passcode())


def days() -> int:
    raw = (os.environ.get("MICKEY_SESSION_DAYS") or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_DAYS
    return min(max(value, 1), MAX_DAYS)


def normalize_path(path: str) -> str:
    """Canonical URL path: decoded, slash style, dot segments removed."""
    raw = unquote(path or "/").replace("\\", "/")
    trailing = raw.endswith("/")
    clean = posixpath.normpath(raw)
    if clean.startswith("//"):
        clean = "/" + clean.lstrip("/")
    if not clean.startswith("/"):
        clean = "/" + clean
    if trailing and clean != "/":
        clean += "/"
    return clean


def needs_gate(path: str) -> bool:
    if not enabled():
        return False
    clean = normalize_path(path)
    bare = clean.rstrip("/") or "/"
    if clean in CLOSED_EXACT or bare in CLOSED_EXACT:
        return True
    if clean in OPEN_EXACT:
        return False
    for prefix in OPEN_PREFIXES:
        if prefix.endswith("/"):
            if clean.startswith(prefix):
                return False
        elif clean == prefix or clean.startswith(prefix + "/"):
            return False
    return True


def _secret() -> bytes:
    raw = (os.environ.get("MICKEY_SESSION_SECRET") or "").strip()
    if raw:
        return raw.encode("utf-8")
    # Without a separate secret, the pass is tied to the passcode:
    # a new code logs every device out.
    return hashlib.sha256(b"mickey-gate:" + passcode().encode("utf-8")).digest()


def _sign(expiry: int) -> bytes:
    return hmac.new(_secret(), str(expiry).encode("ascii"), hashlib.sha256).digest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes | None:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except Exception:
        return None


def make_token(now: float | None = None) -> str:
    moment = time.time() if now is None else now
    expiry = int(moment) + days() * 86400
    return f"{expiry}.{_b64(_sign(expiry))}"


def token_ok(token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    head, _, tail = token.partition(".")
    try:
        expiry = int(head)
    except ValueError:
        return False
    moment = time.time() if now is None else now
    if expiry <= int(moment):
        return False
    signature = _unb64(tail)
    if signature is None:
        return False
    return hmac.compare_digest(_sign(expiry), signature)


def code_ok(code: str) -> bool:
    wanted = passcode()
    if not wanted:
        return False
    return hmac.compare_digest((code or "").strip().encode("utf-8"), wanted.encode("utf-8"))
