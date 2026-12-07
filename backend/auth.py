from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / ".data"
SECRET_PATH = DATA_DIR / "auth_secret"

COOKIE_NAME = "xuguang_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30
MAX_FAILURES = 8
FAILURE_WINDOW_SECONDS = 300
ADMIN_USERNAME = os.getenv("APP_USERNAME", "admin").strip() or "admin"

_failures: dict[str, list[float]] = {}


def admin_password() -> str:
    return os.getenv("APP_PASSWORD", "armin")


def _secret() -> bytes:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SECRET_PATH.exists():
        return SECRET_PATH.read_bytes().strip()
    value = secrets.token_hex(32).encode()
    SECRET_PATH.write_bytes(value)
    return value


def verify_credentials(username: str, password: str) -> bool:
    return hmac.compare_digest(username, ADMIN_USERNAME) and hmac.compare_digest(password, admin_password())


def issue_token(username: str) -> str:
    expires = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"{username}:{expires}".encode()
    signature = hmac.new(_secret(), payload, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(payload).decode() + "." + signature


def read_token(token: str | None) -> str | None:
    if not token:
        return None
    try:
        encoded, signature = token.split(".", 1)
        payload = base64.urlsafe_b64decode(encoded.encode())
        expected = hmac.new(_secret(), payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        username, expires = payload.decode().rsplit(":", 1)
        if int(expires) < int(time.time()):
            return None
        if not hmac.compare_digest(username, ADMIN_USERNAME):
            return None
        return username
    except (ValueError, UnicodeDecodeError):
        return None


def is_rate_limited(key: str) -> bool:
    now = time.time()
    attempts = [stamp for stamp in _failures.get(key, []) if now - stamp < FAILURE_WINDOW_SECONDS]
    _failures[key] = attempts
    return len(attempts) >= MAX_FAILURES


def record_failure(key: str) -> None:
    _failures.setdefault(key, []).append(time.time())


def clear_failures(key: str) -> None:
    _failures.pop(key, None)
