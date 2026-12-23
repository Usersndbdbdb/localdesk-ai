"""Stdlib authentication and session management for LocalDesk AI.

Security notes:
- Password hashes use PBKDF2-HMAC-SHA256 (200,000 iterations, 16-byte random
  salt) stored in ``<data_dir>/auth.json`` with mode 0600 via atomic write.
  Plaintext passwords are never stored or logged.
- Optional environment variable ``LOCALDESK_API_TOKEN`` is supported for
  headless/API access via ``Authorization: Bearer <token>`` and compared in
  constant time with ``hmac.compare_digest``.
- Raw session tokens are NEVER stored in memory: only SHA-256 digests are kept
  in the bounded in-memory session table (``STORE_RAW_TOKENS_IN_MEMORY = False``).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

from backend.config import get_data_dir
from backend.logs import log_event

PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 200_000
MIN_STORED_ITERATIONS = 10_000
MAX_STORED_ITERATIONS = 1_000_000
SALT_BYTES = 16
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 256
MAX_SESSIONS = 64
DEFAULT_SESSION_TTL_SEC = 86400
COOKIE_NAME = "localdesk_session"
ENV_TOKEN_VAR = "LOCALDESK_API_TOKEN"
# Raw bearer/cookie session tokens are never retained in memory; only SHA-256 hex digests are stored.
STORE_RAW_TOKENS_IN_MEMORY = False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hash_password(password: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    return hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt,
        iterations,
    )


def _validate_new_password(password: str) -> None:
    if not isinstance(password, str):
        raise ValueError("Password must be a string.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long.")
    if not password.strip():
        raise ValueError("Password cannot be only whitespace.")


def _get_env_token() -> str:
    return os.environ.get(ENV_TOKEN_VAR, "").strip()


def _get_header(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    val = headers.get(name)
    if val is not None:
        return str(val)
    target = name.lower()
    items = getattr(headers, "items", None)
    if callable(items):
        for k, v in items():
            if str(k).lower() == target:
                return str(v) if v is not None else None
    return None


def _extract_bearer_token(headers: Any) -> str | None:
    auth_header = _get_header(headers, "Authorization")
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def _extract_cookie_token(headers: Any, cookie_name: str = COOKIE_NAME) -> str | None:
    cookie_header = _get_header(headers, "Cookie")
    if not cookie_header:
        return None
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if k.strip() == cookie_name:
            token = v.strip()
            if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
                token = token[1:-1]
            return token or None
    return None


def _write_json_atomic_0600(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    payload = json.dumps(data, indent=2).encode("utf-8")
    fd: int | None = None
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(str(tmp_path), flags, 0o600)
        with os.fdopen(fd, "wb") as f:
            fd = None
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        tmp_path.replace(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class AuthManager:
    """Thread-safe password hash store and bounded in-memory session manager."""

    MAX_SESSIONS = MAX_SESSIONS
    COOKIE_NAME = COOKIE_NAME
    STORE_RAW_TOKENS_IN_MEMORY = STORE_RAW_TOKENS_IN_MEMORY

    def __init__(self, data_dir: Path | None = None) -> None:
        self._explicit_data_dir = Path(data_dir).expanduser() if data_dir is not None else None
        self._lock = threading.RLock()
        # Maps sha256(token).hexdigest() -> {"created_at", "expires_at", "last_seen_at"}.
        self._sessions: OrderedDict[str, dict[str, float]] = OrderedDict()

    @property
    def data_dir(self) -> Path:
        if self._explicit_data_dir is not None:
            return self._explicit_data_dir
        return get_data_dir()

    @property
    def auth_path(self) -> Path:
        return self.data_dir / "auth.json"

    def _read_password_record_locked(self) -> dict[str, Any] | None:
        path = self.auth_path
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            log_event("ERROR", "auth", f"Failed to read auth.json: {exc}")
            return None
        if not isinstance(data, dict):
            return None
        salt_hex = data.get("salt")
        hash_hex = data.get("hash")
        iterations = data.get("iterations")
        algo = str(data.get("algorithm") or "pbkdf2_sha256")
        if algo != "pbkdf2_sha256":
            return None
        if not isinstance(salt_hex, str) or not isinstance(hash_hex, str):
            return None
        if isinstance(iterations, bool) or not isinstance(iterations, int):
            return None
        if not (MIN_STORED_ITERATIONS <= iterations <= MAX_STORED_ITERATIONS):
            return None
        try:
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(hash_hex)
        except ValueError:
            return None
        if len(salt) < SALT_BYTES or len(expected) < 32:
            return None
        return {
            "algorithm": algo,
            "iterations": iterations,
            "salt": salt,
            "hash": expected,
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
        }

    def has_password(self) -> bool:
        """Return True when auth.json contains a valid password hash record."""
        with self._lock:
            return self._read_password_record_locked() is not None

    def has_env_token(self) -> bool:
        """Return True when LOCALDESK_API_TOKEN is set and non-empty."""
        return bool(_get_env_token())

    def is_configured(self) -> bool:
        """Return True if a password hash exists (or auth.json fails closed) or LOCALDESK_API_TOKEN is set."""
        if _get_env_token():
            return True
        with self._lock:
            if self._read_password_record_locked() is not None:
                return True
            # Fail closed if auth.json exists on disk but is corrupted/unreadable.
            return self.auth_path.exists()

    def is_setup_required(self) -> bool:
        return not self.is_configured()

    def _build_record(self, password: str, *, created_at: float | None = None) -> dict[str, Any]:
        salt = os.urandom(SALT_BYTES)
        digest = _hash_password(password, salt, PBKDF2_ITERATIONS)
        now = time.time()
        return {
            "version": 1,
            "algorithm": "pbkdf2_sha256",
            "iterations": PBKDF2_ITERATIONS,
            "salt": salt.hex(),
            "hash": digest.hex(),
            "created_at": now if created_at is None else created_at,
            "updated_at": now,
        }

    def setup_password(self, password: str) -> str:
        """Configure the initial password hash and return a new session token.

        Raises ValueError if the password is weak or a password file already exists.
        """
        _validate_new_password(password)
        with self._lock:
            if self.auth_path.exists():
                if self._read_password_record_locked() is None:
                    raise ValueError(
                        "Existing auth.json could not be parsed. Fix or remove it manually before re-running setup."
                    )
                raise ValueError("Password is already configured.")
        # Compute PBKDF2 outside lock so session checks remain responsive on i3 CPUs.
        record = self._build_record(password)
        with self._lock:
            if self.auth_path.exists():
                raise ValueError("Password is already configured.")
            _write_json_atomic_0600(self.auth_path, record)
            token, _info = self.create_session()
            return token

    def verify_password(self, password: str) -> bool:
        """Verify password against stored PBKDF2-HMAC-SHA256 hash in constant time."""
        if not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
            return False
        with self._lock:
            record = self._read_password_record_locked()
        if record is None:
            return False
        computed = _hash_password(password, record["salt"], record["iterations"])
        return hmac.compare_digest(computed, record["hash"])

    def change_password(self, current_password: str, new_password: str) -> bool:
        """Change the password after re-verifying current_password.

        Raises ValueError if new_password is weak. Revokes all active sessions on success.
        """
        _validate_new_password(new_password)
        if not self.verify_password(current_password):
            return False
        with self._lock:
            existing = self._read_password_record_locked()
            created_at = existing.get("created_at") if existing else None
        record = self._build_record(new_password, created_at=created_at)
        with self._lock:
            _write_json_atomic_0600(self.auth_path, record)
            self._sessions.clear()
        return True

    def _prune_expired_locked(self, now: float) -> None:
        expired = [k for k, info in self._sessions.items() if info["expires_at"] <= now]
        for k in expired:
            del self._sessions[k]

    def _find_session_key_locked(self, digest: str) -> str | None:
        matched: str | None = None
        for stored_digest in self._sessions:
            if hmac.compare_digest(stored_digest, digest):
                matched = stored_digest
        return matched

    def create_session(self, ttl_sec: int = DEFAULT_SESSION_TTL_SEC) -> tuple[str, dict[str, float]]:
        """Create a new session, storing only its SHA-256 digest in memory."""
        ttl = max(0.0, float(ttl_sec))
        token = secrets.token_urlsafe(32)
        digest = _hash_token(token)
        now = time.time()
        info = {
            "created_at": now,
            "expires_at": now + ttl,
            "last_seen_at": now,
        }
        with self._lock:
            self._prune_expired_locked(now)
            while len(self._sessions) >= self.MAX_SESSIONS:
                self._sessions.popitem(last=False)
            self._sessions[digest] = info
        return token, dict(info)

    def validate_session(self, token: str | None) -> bool:
        """Validate a session token by comparing its SHA-256 digest in constant time."""
        if not token or not isinstance(token, str) or len(token) > 1024:
            return False
        digest = _hash_token(token)
        now = time.time()
        with self._lock:
            self._prune_expired_locked(now)
            matched = self._find_session_key_locked(digest)
            if matched is None:
                return False
            info = self._sessions[matched]
            if info["expires_at"] <= now:
                del self._sessions[matched]
                return False
            info["last_seen_at"] = now
            return True

    def revoke_session(self, token: str | None) -> None:
        if not token or not isinstance(token, str) or len(token) > 1024:
            return
        digest = _hash_token(token)
        with self._lock:
            matched = self._find_session_key_locked(digest)
            if matched is not None:
                del self._sessions[matched]

    def revoke_all_sessions(self) -> None:
        with self._lock:
            self._sessions.clear()

    def extract_token(self, headers: Any) -> str | None:
        """Extract Bearer token or session cookie token (e.g. for logout)."""
        bearer = _extract_bearer_token(headers)
        if bearer:
            return bearer
        return _extract_cookie_token(headers, self.COOKIE_NAME)

    def authenticate_headers(self, headers: Any) -> tuple[bool, str]:
        """Authenticate request headers via Bearer token (env or session) or session cookie.

        Returns ``(ok, method)`` where method is one of
        ``"env_token"``, ``"bearer"``, ``"cookie"``, or ``"none"``.
        """
        bearer = _extract_bearer_token(headers)
        if bearer:
            env_token = _get_env_token()
            if env_token and hmac.compare_digest(bearer, env_token):
                return True, "env_token"
            if self.validate_session(bearer):
                return True, "bearer"

        cookie_token = _extract_cookie_token(headers, self.COOKIE_NAME)
        if cookie_token and self.validate_session(cookie_token):
            return True, "cookie"

        return False, "none"

    @staticmethod
    def make_session_cookie(token: str, secure: bool = False, max_age: int = DEFAULT_SESSION_TTL_SEC) -> str:
        if not isinstance(token, str) or any(ch in token for ch in ("\r", "\n", ";")):
            raise ValueError("Invalid session token for cookie.")
        parts = [
            f"{COOKIE_NAME}={token}",
            "HttpOnly",
            "SameSite=Strict",
            "Path=/",
            f"Max-Age={max(0, int(max_age))}",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    @staticmethod
    def clear_session_cookie(secure: bool = False) -> str:
        parts = [
            f"{COOKIE_NAME}=",
            "HttpOnly",
            "SameSite=Strict",
            "Path=/",
            "Max-Age=0",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)
