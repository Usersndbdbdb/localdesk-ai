"""Lightweight HTTP + SSE server for LocalDesk AI.

Security and resource protections:
- Mandatory authentication on all protected /api/* routes (independent of Origin)
- Strict Host header validation on every request and exact Origin matching
- API key reveal endpoint removed; re-authentication required for key/security edits
- Bounded worker pool, request queue, sliding-window rate limits, and concurrency guards
- Zero external Python dependencies (stdlib only)
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import math
import mimetypes
import platform
import queue
import ssl
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from backend.agent import resolve_approval, run_agent_turn
from backend.auth import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, AuthManager
from backend.config import HistoryDB, load_config, redact_config, save_config
from backend.limits import BoundedThreadingHTTPServer, ConcurrencyGuard, SlidingWindowRateLimiter
from backend.logs import clear_logs, format_logs_text, get_logs, log_event
from backend.ocr import OCRError, capture_and_ocr, detect_ocr_capabilities
from backend.providers import list_ollama_models, test_provider_connection
from backend.stt import STTError, detect_local_stt, test_stt_connection, transcribe_audio
from backend.tools import execute_tool
from backend.tts import TTSError, detect_local_tts, synthesize_speech

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# Ensure correct MIME types even on Windows where registry mappings can be stale
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
}

_STATIC_CACHE: dict[str, tuple[float, bytes, bytes, str, str]] = {}
_CACHE_LOCK = threading.Lock()
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_WILDCARD_BINDS = {"0.0.0.0", "::", ""}

DEFAULT_LIMITS: dict[str, int] = {
    "max_workers": 12,
    "max_queue_size": 24,
    "rate_limit_rpm": 120,
    "auth_rate_limit_rpm": 10,
    "chat_rate_limit_rpm": 20,
    "max_active_per_client": 4,
    "max_chat_global": 2,
    "max_chat_per_client": 1,
    "max_heavy_media_global": 1,
}

_LIMIT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_workers": (1, 64),
    "max_queue_size": (1, 256),
    "rate_limit_rpm": (1, 2000),
    "auth_rate_limit_rpm": (1, 120),
    "chat_rate_limit_rpm": (1, 300),
    "max_active_per_client": (1, 32),
    "max_chat_global": (1, 16),
    "max_chat_per_client": (1, 8),
    "max_heavy_media_global": (1, 4),
}

_ALLOWED_TASK_UPDATE_FIELDS = {
    "objective",
    "status",
    "plan",
    "completed_steps",
    "pending_steps",
    "errors",
    "retries",
    "required_approvals",
    "final_result",
    "step",
    "error",
    "increment_retry",
}

_ENV_AUTH_METHODS = {"env_token"}
_AUTH_MAX_BODY_BYTES = 16_384
_DEFAULT_MAX_BODY_BYTES = 2_000_000
_STT_MAX_BODY_BYTES = 24_000_000
_HEAVY_MEDIA_ACQUIRE_TIMEOUT = 2.0
_SESSION_TTL_SEC = 86400
_MAX_PASSWORD_LEN = MAX_PASSWORD_LENGTH
_MIN_PASSWORD_LEN = MIN_PASSWORD_LENGTH


def _format_host(hostname: str) -> str:
    h = hostname.strip().lower().strip("[]")
    if ":" in h:
        return f"[{h}]"
    return h


def _parse_host_header(host_header: str | None) -> tuple[str, int | None] | None:
    if not host_header:
        return None
    raw = host_header.strip()
    if not raw or raw.endswith(":") or any(ch in raw for ch in (" ", "\t", "\r", "\n", "/", "@", "?", "#", "\\", ",")):
        return None
    parsed = urlparse(f"http://{raw}")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        return None
    if parsed.path or parsed.query or parsed.fragment:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    return parsed.hostname.lower().strip("[]"), port


def _normalize_host_entry(raw: str) -> str | None:
    parsed = _parse_host_header(raw)
    if parsed is None:
        return None
    host, port = parsed
    formatted = _format_host(host)
    return f"{formatted}:{port}" if port is not None else formatted


def _normalize_origin(raw: str) -> str | None:
    s = raw.strip()
    if not s or s.lower() == "null":
        return None
    if any(ch in s for ch in (" ", "\t", "\r", "\n", "\\")):
        return None
    parsed = urlparse(s)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    host = _format_host(parsed.hostname)
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def _clean_str_list_input(raw: Any) -> list[str] | None:
    if not isinstance(raw, list):
        return None
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or "\x00" in item:
            return None
        s = item.strip()
        if s and s not in out:
            out.append(s)
    return out


def _normalize_trusted_origins(raw: Any) -> tuple[list[str] | None, str | None]:
    items = _clean_str_list_input(raw)
    if items is None:
        return None, "trusted_origins must be a list of http/https origin strings."
    normalized: list[str] = []
    for item in items:
        norm = _normalize_origin(item)
        if not norm:
            return None, f"Invalid origin in trusted_origins: {item!r}"
        if norm not in normalized:
            normalized.append(norm)
    return normalized, None


def _normalize_trusted_hosts(raw: Any) -> tuple[list[str] | None, str | None]:
    items = _clean_str_list_input(raw)
    if items is None:
        return None, "trusted_hosts must be a list of host strings."
    normalized: list[str] = []
    for item in items:
        norm = _normalize_host_entry(item)
        if not norm:
            return None, f"Invalid host in trusted_hosts: {item!r}"
        if norm not in normalized:
            normalized.append(norm)
    return normalized, None


def _normalize_allowed_dirs(raw: Any) -> tuple[list[str] | None, str | None]:
    items = _clean_str_list_input(raw)
    if items is None:
        return None, "allowed_dirs must be a list of directory path strings."
    return items, None


def _normalize_limits(raw: Any, base: dict[str, int] | None = None) -> dict[str, int]:
    merged = dict(DEFAULT_LIMITS)
    if isinstance(base, dict):
        for k, (lo, hi) in _LIMIT_BOUNDS.items():
            if k in base:
                try:
                    merged[k] = max(lo, min(hi, int(base[k])))
                except (TypeError, ValueError):
                    pass
    if isinstance(raw, dict):
        for k, (lo, hi) in _LIMIT_BOUNDS.items():
            if k in raw:
                try:
                    merged[k] = max(lo, min(hi, int(raw[k])))
                except (TypeError, ValueError):
                    pass
    return merged


def _get_limits_cfg(cfg: dict[str, Any]) -> dict[str, int]:
    return _normalize_limits(cfg.get("limits"))


def _is_valid_host_header(
    host_header: str | None,
    server_host: str | None = None,
    server_port: int | None = None,
    trusted_hosts: list[str] | None = None,
) -> bool:
    parsed = _parse_host_header(host_header)
    if parsed is None:
        return False
    req_host, req_port = parsed
    req_norm = f"{_format_host(req_host)}:{req_port}" if req_port is not None else _format_host(req_host)

    # Check explicit trusted_hosts (entries with a port must match host:port; without a port match host).
    for entry in trusted_hosts or []:
        entry_parsed = _parse_host_header(entry)
        if entry_parsed is None:
            continue
        t_host, t_port = entry_parsed
        if t_port is not None:
            if req_host == t_host and req_port == t_port:
                return True
        elif req_host == t_host:
            return True

    def _port_matches() -> bool:
        if server_port is None:
            return True
        if req_port is None:
            return server_port in (80, 443)
        return req_port == server_port

    if server_host is None:
        return req_host in _LOOPBACK_HOSTS and _port_matches()

    bound = server_host.lower().strip("[]")
    if bound in _LOOPBACK_HOSTS or bound in _WILDCARD_BINDS:
        if req_host in _LOOPBACK_HOSTS and _port_matches():
            return True
    if bound not in _WILDCARD_BINDS and req_host == bound and _port_matches():
        return True

    # Also allow exact normalized match against bound host:port if somehow formatted uniquely
    if server_port is not None and bound not in _WILDCARD_BINDS:
        if req_norm == f"{_format_host(bound)}:{server_port}":
            return True
    return False


def _is_valid_origin(
    origin: str | None,
    host_header: str | None,
    *,
    is_tls: bool = False,
    trusted_origins: list[str] | None = None,
) -> bool:
    if origin is None:
        return True
    norm_origin = _normalize_origin(origin)
    if norm_origin is None:
        return False

    trusted_set = {o for item in (trusted_origins or []) if (o := _normalize_origin(item)) is not None}
    if norm_origin in trusted_set:
        return True

    parsed_host = _parse_host_header(host_header)
    if parsed_host is None:
        return False
    req_host, req_port = parsed_host
    expected_scheme = "https" if is_tls else "http"
    host_netloc = _format_host(req_host)
    if req_port is not None and not (
        (expected_scheme == "http" and req_port == 80) or (expected_scheme == "https" and req_port == 443)
    ):
        host_netloc = f"{host_netloc}:{req_port}"
    return norm_origin == f"{expected_scheme}://{host_netloc}"


def _is_env_token_method(auth_method: str) -> bool:
    return (auth_method or "").strip().lower() in _ENV_AUTH_METHODS


def _load_static_cached(target: Path) -> tuple[bytes, bytes, str, str]:
    key = str(target)
    mtime = target.stat().st_mtime
    with _CACHE_LOCK:
        cached = _STATIC_CACHE.get(key)
        if cached and cached[0] == mtime:
            return cached[1], cached[2], cached[3], cached[4]
    raw = target.read_bytes()
    gz = gzip.compress(raw, compresslevel=6)
    etag = f'"{hashlib.md5(raw, usedforsecurity=False).hexdigest()[:16]}"'
    ctype = CONTENT_TYPES.get(target.suffix.lower()) or (
        f"{mimetypes.guess_type(str(target))[0] or 'application/octet-stream'}; charset=utf-8"
    )
    with _CACHE_LOCK:
        _STATIC_CACHE[key] = (mtime, raw, gz, etag, ctype)
    return raw, gz, etag, ctype


class LocalDeskHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    db: HistoryDB = None  # type: ignore[assignment]
    auth_manager: AuthManager = None  # type: ignore[assignment]
    rate_limiter: SlidingWindowRateLimiter = None  # type: ignore[assignment]
    active_guard: ConcurrencyGuard = None  # type: ignore[assignment]
    chat_guard: ConcurrencyGuard = None  # type: ignore[assignment]
    heavy_media_sem: threading.BoundedSemaphore = None  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def version_string(self) -> str:
        return "LocalDesk"

    def _begin_request(self) -> None:
        self._body_read = False
        self._auth_ok = False
        self._auth_method = ""

    def _client_ip(self) -> str:
        addr = getattr(self, "client_address", None)
        if isinstance(addr, tuple) and addr:
            return str(addr[0])
        return "unknown"

    def _is_tls(self) -> bool:
        return isinstance(getattr(self, "connection", None), ssl.SSLSocket)

    def _is_https_request(self) -> bool:
        if self._is_tls():
            return True
        origin = self.headers.get("Origin")
        if origin:
            norm = _normalize_origin(origin)
            if norm and norm.startswith("https://"):
                return True
        return False

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def _should_close_on_error(self, status: int, close_conn: bool) -> bool:
        if close_conn:
            return True
        if status >= 400 and self.command in ("POST", "PUT", "DELETE") and not getattr(self, "_body_read", False):
            raw_len = self.headers.get("Content-Length")
            if raw_len and raw_len.strip() not in ("", "0"):
                return True
            if self.headers.get("Transfer-Encoding"):
                return True
        return False

    def _send_json(
        self,
        status: int,
        data: Any,
        *,
        close_conn: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(data).encode("utf-8")
        should_close = self._should_close_on_error(status, close_conn)
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            if should_close:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _send_redirect(self, location: str) -> None:
        try:
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _read_json_body(self, max_bytes: int = _DEFAULT_MAX_BODY_BYTES) -> dict[str, Any] | None:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len.strip() == "":
            if self.headers.get("Transfer-Encoding"):
                self._send_json(411, {"error": "Content-Length header is required."}, close_conn=True)
                return None
            self._body_read = True
            return {}
        try:
            length = int(raw_len.strip())
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length header."}, close_conn=True)
            return None
        if length < 0:
            self._send_json(400, {"error": "Invalid negative Content-Length header."}, close_conn=True)
            return None
        if length == 0:
            self._body_read = True
            return {}
        if length > max_bytes:
            self._send_json(413, {"error": f"Request body too large (max {max_bytes} bytes)."}, close_conn=True)
            return None
        try:
            raw_bytes = self.rfile.read(length)
        except OSError:
            self._send_json(400, {"error": "Failed to read request body."}, close_conn=True)
            return None
        self._body_read = True
        if len(raw_bytes) < length:
            self._send_json(400, {"error": "Incomplete request body."}, close_conn=True)
            return None
        raw = raw_bytes.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Malformed JSON request body."})
            return None
        if not isinstance(parsed, dict):
            self._send_json(400, {"error": "JSON body must be an object."})
            return None
        return parsed

    def _check_host_and_origin(self, cfg: dict[str, Any]) -> bool:
        server_addr = getattr(self.server, "server_address", None)
        server_host = str(server_addr[0]) if isinstance(server_addr, tuple) and len(server_addr) >= 1 else None
        server_port = int(server_addr[1]) if isinstance(server_addr, tuple) and len(server_addr) >= 2 else None

        host_values = self.headers.get_all("Host") or []
        if len(host_values) != 1:
            log_event("WARN", "server", f"Blocked request with missing/duplicate Host header (count={len(host_values)})")
            self._send_json(403, {"error": "Invalid or missing Host header."}, close_conn=True)
            return False
        host_header = host_values[0]

        trusted_hosts = cfg.get("trusted_hosts") if isinstance(cfg.get("trusted_hosts"), list) else []
        if not _is_valid_host_header(
            host_header,
            server_host=server_host,
            server_port=server_port,
            trusted_hosts=trusted_hosts,
        ):
            log_event("WARN", "server", f"Blocked request with untrusted Host header (Host={host_header!r})")
            self._send_json(403, {"error": "Untrusted Host header."}, close_conn=True)
            return False

        origin_values = self.headers.get_all("Origin") or []
        if len(origin_values) > 1:
            log_event("WARN", "server", "Blocked request with duplicate Origin headers")
            self._send_json(403, {"error": "Cross-origin requests are blocked for security."}, close_conn=True)
            return False
        origin = origin_values[0] if origin_values else None
        trusted_origins = cfg.get("trusted_origins") if isinstance(cfg.get("trusted_origins"), list) else []
        if not _is_valid_origin(
            origin,
            host_header,
            is_tls=self._is_tls(),
            trusted_origins=trusted_origins,
        ):
            log_event("WARN", "server", f"Blocked cross-origin request (Host={host_header!r}, Origin={origin!r})")
            self._send_json(403, {"error": "Cross-origin requests are blocked for security."}, close_conn=True)
            return False
        return True

    def _authenticate(self) -> tuple[bool, str]:
        ok, method = self.auth_manager.authenticate_headers(self.headers)
        self._auth_ok = bool(ok)
        self._auth_method = str(method or "")
        return self._auth_ok, self._auth_method

    def _require_auth(self) -> bool:
        ok, _ = self._authenticate()
        if not ok:
            self._send_json(401, {"error": "Authentication required."}, close_conn=True)
            return False
        return True

    def _check_rate_limit(self, bucket: str, limit: int, *, window_sec: float = 60.0, message: str = "Rate limit exceeded.") -> bool:
        client_key = self._client_ip()
        ok, retry_after = self.rate_limiter.allow(bucket, client_key, limit, window_sec=window_sec)
        if not ok:
            retry_int = max(1, int(math.ceil(float(retry_after))))
            self._send_json(
                429,
                {"error": f"{message} Retry after {retry_int}s.", "retry_after": retry_int},
                close_conn=True,
                extra_headers={"Retry-After": str(retry_int)},
            )
            return False
        return True

    def _acquire_concurrency_guard(self, guard: ConcurrencyGuard, label: str) -> bool:
        client_key = self._client_ip()
        ok, reason = guard.acquire(client_key)
        if not ok:
            reason_txt = str(reason or "Too many concurrent requests.")
            status = 429 if "client" in reason_txt.lower() else 503
            self._send_json(
                status,
                {"error": f"{label}: {reason_txt}"},
                close_conn=True,
                extra_headers={"Retry-After": "2"},
            )
            return False
        return True

    def _serve_static(self, rel_path: str, *, no_store: bool = False) -> None:
        safe_rel = rel_path.lstrip("/") or "index.html"
        web_root = WEB_DIR.resolve()
        target = (web_root / safe_rel).resolve()
        if not target.is_relative_to(web_root) or not target.is_file():
            self._send_json(404, {"error": "Not found"})
            return

        raw, gz, etag, ctype = _load_static_cached(target)
        if not no_store and self.headers.get("If-None-Match") == etag:
            try:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "no-cache")
                self._send_security_headers()
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True
            return

        accept_enc = self.headers.get("Accept-Encoding", "")
        use_gz = "gzip" in accept_enc and len(raw) > 512
        payload = gz if use_gz else raw

        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            if no_store:
                self.send_header("Cache-Control", "no-store")
            else:
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "no-cache")
            self._send_security_headers()
            if use_gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _build_system_info(self, cfg: dict[str, Any]) -> dict[str, Any]:
        sys_txt = execute_tool("system_info", {}, cfg.get("workspace_dir", "."))
        return {
            "status": "ok",
            "os_name": platform.system(),
            "system_info": sys_txt,
        }

    def _make_session_cookie_header(self, token: str) -> str:
        return self.auth_manager.make_session_cookie(
            token,
            secure=self._is_https_request(),
            max_age=_SESSION_TTL_SEC,
        )

    def _set_password_session_cookie(self, setup_result: Any) -> str:
        # Support setup_password() returning either a session token or a non-token string.
        if isinstance(setup_result, str) and setup_result and self.auth_manager.validate_session(setup_result):
            token = setup_result
        else:
            token, _ = self.auth_manager.create_session(ttl_sec=_SESSION_TTL_SEC)
        return self._make_session_cookie_header(token)

    def _needs_reauth_for_config(self, cfg: dict[str, Any], body: dict[str, Any]) -> bool:
        # API key additions/replacements/removals always require re-authentication.
        if isinstance(body.get("providers"), dict):
            for pdata in body["providers"].values():
                if not isinstance(pdata, dict):
                    continue
                if pdata.get("clear_api_key"):
                    return True
                if isinstance(pdata.get("api_key"), str) and pdata["api_key"].strip():
                    return True

        for section in ("tts", "stt"):
            s_in = body.get(section)
            if not isinstance(s_in, dict):
                continue
            if s_in.get("clear_api_key"):
                return True
            if isinstance(s_in.get("api_key"), str) and s_in["api_key"].strip():
                return True

        # Sensitive security fields require re-auth when changed from current config.
        if "allow_privileged_shell" in body and isinstance(body["allow_privileged_shell"], bool):
            if body["allow_privileged_shell"] != bool(cfg.get("allow_privileged_shell", False)):
                return True
        if "allow_remote_access" in body and isinstance(body["allow_remote_access"], bool):
            if body["allow_remote_access"] != bool(cfg.get("allow_remote_access", False)):
                return True

        if "allowed_dirs" in body:
            new_dirs, err = _normalize_allowed_dirs(body["allowed_dirs"])
            cur_dirs, _ = _normalize_allowed_dirs(cfg.get("allowed_dirs") or [])
            if err is None and new_dirs != (cur_dirs or []):
                return True
        if "trusted_origins" in body:
            new_origins, err = _normalize_trusted_origins(body["trusted_origins"])
            cur_origins, _ = _normalize_trusted_origins(cfg.get("trusted_origins") or [])
            if err is None and new_origins != (cur_origins or []):
                return True
        if "trusted_hosts" in body:
            new_hosts, err = _normalize_trusted_hosts(body["trusted_hosts"])
            cur_hosts, _ = _normalize_trusted_hosts(cfg.get("trusted_hosts") or [])
            if err is None and new_hosts != (cur_hosts or []):
                return True

        return False

    def _run_heavy_media(self, fn: Any) -> bool:
        acquired = self.heavy_media_sem.acquire(timeout=_HEAVY_MEDIA_ACQUIRE_TIMEOUT)
        if not acquired:
            self._send_json(
                503,
                {"error": "Server is busy processing another OCR/audio task. Please retry shortly."},
                close_conn=True,
                extra_headers={"Retry-After": "2"},
            )
            return False
        try:
            fn()
        finally:
            self.heavy_media_sem.release()
        return True

    def do_HEAD(self) -> None:
        self._begin_request()
        cfg = load_config()
        if not self._check_host_and_origin(cfg):
            return
        try:
            self.send_response(405)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def do_OPTIONS(self) -> None:
        self._begin_request()
        cfg = load_config()
        if not self._check_host_and_origin(cfg):
            return
        self._send_json(405, {"error": "Method not allowed."})

    def do_PUT(self) -> None:
        self._begin_request()
        cfg = load_config()
        if not self._check_host_and_origin(cfg):
            return
        limits = _get_limits_cfg(cfg)
        if not self._check_rate_limit("api", limits["rate_limit_rpm"]):
            return
        if not self._require_auth():
            return
        self._send_json(405, {"error": "Method not allowed."})

    def do_GET(self) -> None:
        self._begin_request()
        cfg = load_config()
        if not self._check_host_and_origin(cfg):
            return

        parsed = urlparse(self.path)
        path = parsed.path

        # Public static pages/assets (no secrets)
        if path in ("/login", "/login.html"):
            self._serve_static("login.html", no_store=True)
            return

        if path in ("/style.css", "/app.js", "/settings.js"):
            self._serve_static(path, no_store=False)
            return

        if path == "/favicon.ico":
            fav = (WEB_DIR / "favicon.ico").resolve()
            if fav.is_relative_to(WEB_DIR.resolve()) and fav.is_file():
                self._serve_static("favicon.ico", no_store=False)
            else:
                try:
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self._send_security_headers()
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    self.close_connection = True
            return

        # Authenticated HTML pages redirect to /login when unauthenticated
        if path in ("/", "/index.html", "/settings", "/settings.html"):
            ok, _ = self._authenticate()
            if not ok:
                next_path = "/settings" if path in ("/settings", "/settings.html") else "/"
                target = "/login" if next_path == "/" else f"/login?next={quote(next_path, safe='/')}"
                self._send_redirect(target)
                return
            if path in ("/", "/index.html"):
                self._serve_static("index.html", no_store=True)
            else:
                self._serve_static("settings.html", no_store=True)
            return

        if not path.startswith("/api/"):
            self._send_json(404, {"error": "Not found"})
            return

        limits = _get_limits_cfg(cfg)
        if not self._check_rate_limit("api", limits["rate_limit_rpm"]):
            return

        client_key = self._client_ip()
        if not self._acquire_concurrency_guard(self.active_guard, "Too many active requests"):
            return
        try:
            self._handle_api_get(parsed, path, cfg)
        finally:
            self.active_guard.release(client_key)

    def _handle_api_get(self, parsed: Any, path: str, cfg: dict[str, Any]) -> None:
        if path == "/api/health":
            qs = parse_qs(parsed.query)
            if (qs.get("detail") or ["0"])[0] == "1":
                if not self._require_auth():
                    return
                self._send_json(200, self._build_system_info(cfg))
                return
            self._send_json(200, {"status": "ok"})
            return

        if path == "/api/auth/status":
            authed, method = self._authenticate()
            self._send_json(
                200,
                {
                    "configured": bool(self.auth_manager.is_configured()),
                    "setup_required": bool(self.auth_manager.is_setup_required()),
                    "authenticated": authed,
                    "auth_method": method if authed else "none",
                    "allow_remote_access": bool(cfg.get("allow_remote_access", False)),
                },
            )
            return

        # Every remaining /api/* endpoint requires authentication independently of Origin.
        if not self._require_auth():
            return

        if path == "/api/system":
            self._send_json(200, self._build_system_info(cfg))
            return

        if path == "/api/config":
            self._send_json(200, redact_config(cfg))
            return

        if path == "/api/ollama/models":
            ollama_url = cfg.get("providers", {}).get("ollama", {}).get("base_url", "http://127.0.0.1:11434")
            self._send_json(200, list_ollama_models(ollama_url))
            return

        if path == "/api/tts/status":
            tts_cfg = cfg.get("tts") or {}
            engine = tts_cfg.get("engine")
            base_url = tts_cfg.get("base_url") or ""
            piper_url = base_url if engine == "piper_http" and base_url else "http://127.0.0.1:5000"
            kokoro_url = base_url if engine == "openai_compat" and base_url else "http://127.0.0.1:8880/v1"
            self._send_json(200, detect_local_tts(piper_url=piper_url, kokoro_url=kokoro_url))
            return

        if path == "/api/stt/status":
            stt_cfg = cfg.get("stt") or {}
            engine = stt_cfg.get("engine")
            base_url = stt_cfg.get("base_url") or ""
            whisper_url = base_url if engine == "whisper_http" and base_url else "http://127.0.0.1:5001/v1"
            compat_host = (urlparse(base_url).hostname or "").lower() if base_url else ""
            compat_url = (
                base_url
                if engine == "openai_compat" and base_url and compat_host != "api.openai.com"
                else "http://127.0.0.1:8080/v1"
            )
            self._send_json(200, detect_local_stt(whisper_url=whisper_url, compat_url=compat_url))
            return

        if path == "/api/ocr/status":
            self._send_json(200, detect_ocr_capabilities())
            return

        if path == "/api/logs":
            qs = parse_qs(parsed.query)
            level = (qs.get("level") or [None])[0]
            source = (qs.get("source") or [None])[0]
            search = (qs.get("q") or [None])[0]
            raw_limit = (qs.get("limit") or ["200"])[0]
            try:
                limit = max(1, min(500, int(raw_limit)))
            except ValueError:
                limit = 200
            self._send_json(200, get_logs(level=level, source=source, search=search, limit=limit))
            return

        if path == "/api/logs/download":
            qs = parse_qs(parsed.query)
            level = (qs.get("level") or [None])[0]
            source = (qs.get("source") or [None])[0]
            search = (qs.get("q") or [None])[0]
            data = get_logs(level=level, source=source, search=search, limit=500)
            txt = format_logs_text(list(reversed(data["logs"]))).encode("utf-8")
            self._send_bytes(
                200,
                txt,
                "text/plain; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="localdesk.log"'},
            )
            return

        if path == "/api/conversations":
            self._send_json(200, {"conversations": self.db.list_conversations()})
            return

        if path == "/api/tasks":
            qs = parse_qs(parsed.query)
            st = (qs.get("status") or [None])[0]
            self._send_json(200, {"tasks": self.db.list_tasks(status=st)})
            return

        parts = [p for p in path.split("/") if p]
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "conversations" and parts[3] == "messages":
            cid = parts[2]
            conv = self.db.get_conversation(cid)
            if not conv:
                self._send_json(404, {"error": "Conversation not found"})
                return
            self._send_json(200, {"conversation": conv, "messages": self.db.get_messages(cid)})
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        self._begin_request()
        cfg = load_config()
        if not self._check_host_and_origin(cfg):
            return

        parsed = urlparse(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._send_json(404, {"error": "Not found"})
            return

        limits = _get_limits_cfg(cfg)
        if not self._check_rate_limit("api", limits["rate_limit_rpm"]):
            return

        # Enforce strict auth rate limits on auth endpoints before reading request bodies.
        if path in ("/api/auth/setup", "/api/auth/login", "/api/auth/password"):
            if not self._check_rate_limit(
                "auth",
                limits["auth_rate_limit_rpm"],
                message="Too many authentication attempts.",
            ):
                return

        if path == "/api/chat":
            if not self._check_rate_limit(
                "chat",
                limits["chat_rate_limit_rpm"],
                message="Chat rate limit exceeded.",
            ):
                return

        client_key = self._client_ip()
        if not self._acquire_concurrency_guard(self.active_guard, "Too many active requests"):
            return
        try:
            self._handle_api_post(path, cfg, limits)
        finally:
            self.active_guard.release(client_key)

    def _handle_api_post(self, path: str, cfg: dict[str, Any], limits: dict[str, int]) -> None:
        # Public auth endpoints
        if path == "/api/auth/setup":
            body = self._read_json_body(max_bytes=_AUTH_MAX_BODY_BYTES)
            if body is None:
                return
            if not self.auth_manager.is_setup_required():
                self._send_json(403, {"error": "Initial password setup is already complete."})
                return
            pw = body.get("password")
            confirm = body.get("confirm_password")
            if not isinstance(pw, str) or len(pw) < _MIN_PASSWORD_LEN:
                self._send_json(400, {"error": f"Password must be at least {_MIN_PASSWORD_LEN} characters."})
                return
            if len(pw) > _MAX_PASSWORD_LEN:
                self._send_json(400, {"error": "Password is too long."})
                return
            if confirm is not None and confirm != pw:
                self._send_json(400, {"error": "Passwords do not match."})
                return
            try:
                setup_res = self.auth_manager.setup_password(pw)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            cookie = self._set_password_session_cookie(setup_res)
            log_event("INFO", "auth", "Initial admin password configured.")
            self._send_json(
                200,
                {"ok": True, "configured": True},
                extra_headers={"Set-Cookie": cookie},
            )
            return

        if path == "/api/auth/login":
            body = self._read_json_body(max_bytes=_AUTH_MAX_BODY_BYTES)
            if body is None:
                return
            if self.auth_manager.is_setup_required():
                self._send_json(403, {"error": "Initial password setup is required.", "setup_required": True})
                return
            pw = body.get("password")
            if not isinstance(pw, str) or not pw or len(pw) > _MAX_PASSWORD_LEN:
                self._send_json(401, {"error": "Invalid password."})
                return
            if not self.auth_manager.has_password():
                self._send_json(403, {"error": "Password login is not configured. Use the configured API token."})
                return
            if not self.auth_manager.verify_password(pw):
                log_event("WARN", "auth", f"Failed login attempt from {self._client_ip()}")
                self._send_json(401, {"error": "Invalid password."})
                return
            token, _ = self.auth_manager.create_session(ttl_sec=_SESSION_TTL_SEC)
            cookie = self._make_session_cookie_header(token)
            log_event("INFO", "auth", "User signed in.")
            self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie})
            return

        if path == "/api/auth/logout":
            token = self.auth_manager.extract_token(self.headers)
            if token:
                try:
                    self.auth_manager.revoke_session(token)
                except Exception:
                    pass
            self._read_json_body(max_bytes=_AUTH_MAX_BODY_BYTES)
            cookie = self.auth_manager.clear_session_cookie(secure=self._is_https_request())
            self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie})
            return

        # All remaining POST /api/* endpoints require authentication independently of Origin.
        if not self._require_auth():
            return

        if path == "/api/auth/password":
            body = self._read_json_body(max_bytes=_AUTH_MAX_BODY_BYTES)
            if body is None:
                return
            if not self.auth_manager.has_password():
                self._send_json(400, {"error": "No password is configured to change."})
                return
            cur_pw = body.get("current_password")
            new_pw = body.get("new_password")
            if not isinstance(cur_pw, str) or not cur_pw:
                self._send_json(403, {"error": "Current password is required.", "reauth_required": True})
                return
            if not isinstance(new_pw, str) or len(new_pw) < _MIN_PASSWORD_LEN:
                self._send_json(400, {"error": f"New password must be at least {_MIN_PASSWORD_LEN} characters."})
                return
            if len(new_pw) > _MAX_PASSWORD_LEN:
                self._send_json(400, {"error": "New password is too long."})
                return
            try:
                changed = self.auth_manager.change_password(cur_pw, new_pw)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            if not changed:
                log_event("WARN", "auth", f"Failed password change attempt from {self._client_ip()}")
                self._send_json(403, {"error": "Current password is incorrect.", "reauth_required": True})
                return
            self.auth_manager.revoke_all_sessions()
            token, _ = self.auth_manager.create_session(ttl_sec=_SESSION_TTL_SEC)
            cookie = self._make_session_cookie_header(token)
            log_event("INFO", "auth", "Admin password changed; previous sessions revoked.")
            self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie})
            return

        if path == "/api/config/reveal":
            self._send_json(
                410,
                {"error": "Key reveal has been disabled for security. Replace or remove the key instead."},
            )
            return

        body_limit = _STT_MAX_BODY_BYTES if path == "/api/stt/transcribe" else _DEFAULT_MAX_BODY_BYTES
        body = self._read_json_body(max_bytes=body_limit)
        if body is None:
            return

        if path == "/api/config":
            self._handle_update_config(cfg, body, limits)
            return

        if path == "/api/tts/speak":
            def _do_tts_speak() -> None:
                tts_cfg = dict(cfg.get("tts") or {})
                text = str(body.get("text") or "").strip()
                voice = body.get("voice") if isinstance(body.get("voice"), str) else None
                speed = body.get("speed")
                try:
                    audio, ctype = synthesize_speech(tts_cfg, cfg, text, voice_override=voice, speed_override=speed)
                    self._send_bytes(200, audio, ctype)
                except TTSError as exc:
                    self._send_json(400, {"error": str(exc)})

            self._run_heavy_media(_do_tts_speak)
            return

        if path == "/api/tts/test":
            def _do_tts_test() -> None:
                tts_cfg = dict(cfg.get("tts") or {})
                for field in ("engine", "voice", "base_url", "model"):
                    if field in body and isinstance(body[field], str):
                        tts_cfg[field] = body[field].strip()
                if "speed" in body:
                    try:
                        val = float(body["speed"])
                        if math.isfinite(val):
                            tts_cfg["speed"] = max(0.5, min(2.0, val))
                    except (TypeError, ValueError):
                        pass
                if isinstance(body.get("api_key"), str) and body["api_key"].strip():
                    tts_cfg["api_key"] = body["api_key"].strip()
                sample = str(body.get("text") or "Hello from LocalDesk AI! Your voice model is ready.")
                try:
                    audio, ctype = synthesize_speech(tts_cfg, cfg, sample)
                    self._send_bytes(200, audio, ctype)
                except TTSError as exc:
                    self._send_json(400, {"error": str(exc)})

            self._run_heavy_media(_do_tts_test)
            return

        if path == "/api/stt/transcribe":
            def _do_stt() -> None:
                stt_cfg = dict(cfg.get("stt") or {})
                audio_b64 = str(body.get("audio_base64") or "").strip()
                if not audio_b64:
                    self._send_json(400, {"error": "No audio data received."})
                    return
                if "," in audio_b64 and audio_b64.startswith("data:"):
                    audio_b64 = audio_b64.split(",", 1)[1]
                try:
                    audio_bytes = base64.b64decode(audio_b64, validate=False)
                except Exception:
                    self._send_json(400, {"error": "Invalid base64 audio payload."})
                    return
                mime_type = str(body.get("mime_type") or "audio/wav")
                filename = str(body.get("filename") or "") or None
                language = body.get("language") if isinstance(body.get("language"), str) else None
                try:
                    result = transcribe_audio(
                        stt_cfg,
                        cfg,
                        audio_bytes,
                        mime_type=mime_type,
                        filename=filename,
                        language_override=language,
                    )
                    self._send_json(200, result)
                except STTError as exc:
                    self._send_json(400, {"error": str(exc)})

            self._run_heavy_media(_do_stt)
            return

        if path == "/api/stt/test":
            stt_cfg = dict(cfg.get("stt") or {})
            for field in ("engine", "language", "base_url", "model"):
                if field in body and isinstance(body[field], str):
                    stt_cfg[field] = body[field].strip()
            if isinstance(body.get("api_key"), str) and body["api_key"].strip():
                stt_cfg["api_key"] = body["api_key"].strip()
            self._send_json(200, test_stt_connection(stt_cfg, cfg))
            return

        if path == "/api/ocr/read":
            def _do_ocr() -> None:
                target = str(body.get("target") or "screen").strip().lower()
                image_path = str(body.get("image_path") or "").strip() or None
                language = str(body.get("language") or (cfg.get("stt") or {}).get("language") or "en")
                try:
                    res = capture_and_ocr(
                        target=target,
                        image_path=image_path,
                        workspace_dir=cfg.get("workspace_dir") or ".",
                        language=language,
                        allowed_dirs=cfg.get("allowed_dirs"),
                    )
                    self._send_json(200, res)
                except PermissionError as exc:
                    self._send_json(403, {"error": str(exc)})
                except OCRError as exc:
                    self._send_json(400, {"error": str(exc)})

            self._run_heavy_media(_do_ocr)
            return

        if path == "/api/config/test":
            pid = str(body.get("provider_id") or "")
            saved = dict(cfg.get("providers", {}).get(pid) or {})
            if not saved:
                self._send_json(404, {"error": "Provider not found"})
                return
            for field in ("type", "base_url", "model", "offline"):
                if field in body and body[field] is not None:
                    saved[field] = body[field]
            if isinstance(body.get("api_key"), str) and body["api_key"].strip():
                saved["api_key"] = body["api_key"].strip()
            result = test_provider_connection(saved)
            self._send_json(200, result)
            return

        if path == "/api/conversations":
            title = str(body.get("title") or "New Chat")
            conv = self.db.create_conversation(title=title)
            self._send_json(201, conv)
            return

        if path == "/api/tasks":
            try:
                task = self.db.create_task(
                    objective=str(body.get("objective") or ""),
                    status=str(body.get("status") or "pending"),
                    plan=body.get("plan"),
                    completed_steps=body.get("completed_steps"),
                    pending_steps=body.get("pending_steps"),
                    errors=body.get("errors"),
                    retries=int(body.get("retries") or 0),
                    required_approvals=body.get("required_approvals"),
                    final_result=str(body.get("final_result") or ""),
                    conversation_id=body.get("conversation_id"),
                )
                self._send_json(201, task)
            except (ValueError, TypeError) as exc:
                self._send_json(400, {"error": str(exc)})
            return

        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "tasks":
            tid = parts[2]
            filtered_updates = {k: v for k, v in body.items() if k in _ALLOWED_TASK_UPDATE_FIELDS}
            try:
                task = self.db.update_task(tid, **filtered_updates)
            except (ValueError, TypeError) as exc:
                self._send_json(400, {"error": str(exc)})
                return
            if not task:
                self._send_json(404, {"error": "Task not found"})
                return
            self._send_json(200, task)
            return

        if path == "/api/approve":
            approval_id = str(body.get("approval_id") or "")
            approved = bool(body.get("approved", False))
            ok = resolve_approval(approval_id, approved)
            self._send_json(200 if ok else 404, {"ok": ok})
            return

        if path == "/api/chat":
            self._handle_chat_sse(body, cfg)
            return

        self._send_json(404, {"error": "Not found"})

    def _handle_update_config(self, cfg: dict[str, Any], body: dict[str, Any], limits: dict[str, int]) -> None:
        # Validate security fields before checking re-auth or mutating cfg.
        parsed_allowed_dirs: list[str] | None = None
        parsed_trusted_origins: list[str] | None = None
        parsed_trusted_hosts: list[str] | None = None

        if "allowed_dirs" in body:
            parsed_allowed_dirs, err = _normalize_allowed_dirs(body["allowed_dirs"])
            if err:
                self._send_json(400, {"error": err})
                return
        if "trusted_origins" in body:
            parsed_trusted_origins, err = _normalize_trusted_origins(body["trusted_origins"])
            if err:
                self._send_json(400, {"error": err})
                return
        if "trusted_hosts" in body:
            parsed_trusted_hosts, err = _normalize_trusted_hosts(body["trusted_hosts"])
            if err:
                self._send_json(400, {"error": err})
                return
        for bool_field in ("allow_privileged_shell", "allow_remote_access"):
            if bool_field in body and not isinstance(body[bool_field], bool):
                self._send_json(400, {"error": f"{bool_field} must be a boolean."})
                return

        if self._needs_reauth_for_config(cfg, body):
            if self.auth_manager.is_configured() and not _is_env_token_method(self._auth_method):
                if not self._check_rate_limit(
                    "auth",
                    limits["auth_rate_limit_rpm"],
                    message="Too many authentication attempts.",
                ):
                    return
                cur_pw = body.get("current_password")
                if not isinstance(cur_pw, str) or not cur_pw or not self.auth_manager.verify_password(cur_pw):
                    log_event("WARN", "config", f"Blocked sensitive config edit without valid re-auth from {self._client_ip()}")
                    self._send_json(
                        403,
                        {
                            "error": "Current password required to modify API keys or security settings.",
                            "reauth_required": True,
                        },
                    )
                    return

        for key in ("active_provider", "workspace_dir", "system_prompt"):
            if key in body and isinstance(body[key], str):
                cfg[key] = body[key]
        if "execution_mode" in body and body["execution_mode"] in ("ask", "auto"):
            cfg["execution_mode"] = body["execution_mode"]
        if "temperature" in body:
            try:
                val = float(body["temperature"])
                if math.isfinite(val):
                    cfg["temperature"] = max(0.0, min(2.0, val))
            except (TypeError, ValueError):
                pass
        if "max_tokens" in body:
            try:
                cfg["max_tokens"] = max(64, min(32768, int(body["max_tokens"])))
            except (TypeError, ValueError):
                pass
        if "max_steps" in body:
            try:
                cfg["max_steps"] = max(1, min(50, int(body["max_steps"])))
            except (TypeError, ValueError):
                pass

        if parsed_allowed_dirs is not None:
            cfg["allowed_dirs"] = parsed_allowed_dirs
        if parsed_trusted_origins is not None:
            cfg["trusted_origins"] = parsed_trusted_origins
        if parsed_trusted_hosts is not None:
            cfg["trusted_hosts"] = parsed_trusted_hosts
        if "allow_privileged_shell" in body:
            cfg["allow_privileged_shell"] = body["allow_privileged_shell"]
        if "allow_remote_access" in body:
            cfg["allow_remote_access"] = body["allow_remote_access"]
        if "limits" in body and isinstance(body["limits"], dict):
            cfg["limits"] = _normalize_limits(body["limits"], base=cfg.get("limits"))

        if isinstance(body.get("providers"), dict):
            for pid, pdata in body["providers"].items():
                if not isinstance(pdata, dict):
                    continue
                target = cfg["providers"].setdefault(pid, {})
                for field in ("label", "type", "base_url", "model", "offline"):
                    if field in pdata:
                        target[field] = pdata[field]
                if pdata.get("clear_api_key"):
                    target["api_key"] = ""
                elif isinstance(pdata.get("api_key"), str) and pdata["api_key"].strip():
                    target["api_key"] = pdata["api_key"].strip()

        if isinstance(body.get("tts"), dict):
            t_in = body["tts"]
            t_cfg = cfg.setdefault("tts", {})
            for field in ("engine", "voice", "base_url", "model"):
                if field in t_in and isinstance(t_in[field], str):
                    t_cfg[field] = t_in[field].strip()
            if "auto_speak" in t_in:
                t_cfg["auto_speak"] = bool(t_in["auto_speak"])
            if "speed" in t_in:
                try:
                    val = float(t_in["speed"])
                    if math.isfinite(val):
                        t_cfg["speed"] = max(0.5, min(2.0, val))
                except (TypeError, ValueError):
                    pass
            if t_in.get("clear_api_key"):
                t_cfg["api_key"] = ""
            elif isinstance(t_in.get("api_key"), str) and t_in["api_key"].strip():
                t_cfg["api_key"] = t_in["api_key"].strip()

        if isinstance(body.get("stt"), dict):
            s_in = body["stt"]
            s_cfg = cfg.setdefault("stt", {})
            for field in ("engine", "language", "base_url", "model"):
                if field in s_in and isinstance(s_in[field], str):
                    s_cfg[field] = s_in[field].strip()
            if "auto_send" in s_in:
                s_cfg["auto_send"] = bool(s_in["auto_send"])
            if "vad_auto_stop" in s_in:
                s_cfg["vad_auto_stop"] = bool(s_in["vad_auto_stop"])
            if "smart_continue" in s_in:
                s_cfg["smart_continue"] = bool(s_in["smart_continue"])
            if "silence_ms" in s_in:
                try:
                    s_cfg["silence_ms"] = max(600, min(5000, int(s_in["silence_ms"])))
                except (TypeError, ValueError):
                    pass
            if s_in.get("clear_api_key"):
                s_cfg["api_key"] = ""
            elif isinstance(s_in.get("api_key"), str) and s_in["api_key"].strip():
                s_cfg["api_key"] = s_in["api_key"].strip()

        save_config(cfg)
        log_event(
            "INFO",
            "config",
            f"Settings saved (provider={cfg.get('active_provider')}, mode={cfg.get('execution_mode')}, "
            f"tts={((cfg.get('tts') or {}).get('engine'))}, stt={((cfg.get('stt') or {}).get('engine'))})",
        )
        self._send_json(200, redact_config(cfg))

    def do_DELETE(self) -> None:
        self._begin_request()
        cfg = load_config()
        if not self._check_host_and_origin(cfg):
            return

        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self._send_json(404, {"error": "Not found"})
            return

        limits = _get_limits_cfg(cfg)
        if not self._check_rate_limit("api", limits["rate_limit_rpm"]):
            return

        client_key = self._client_ip()
        if not self._acquire_concurrency_guard(self.active_guard, "Too many active requests"):
            return
        try:
            if not self._require_auth():
                return
            self._handle_api_delete(parsed)
        finally:
            self.active_guard.release(client_key)

    def _handle_api_delete(self, parsed: Any) -> None:
        parts = [p for p in parsed.path.split("/") if p]

        if parts == ["api", "logs"]:
            removed = clear_logs()
            self._send_json(200, {"cleared": removed})
            return

        if parts == ["api", "conversations"]:
            count = self.db.clear_all_conversations()
            log_event("INFO", "server", f"Cleared all conversations ({count}).")
            self._send_json(200, {"cleared": count})
            return

        if parts == ["api", "tasks"]:
            qs = parse_qs(parsed.query)
            include_active = (qs.get("all") or ["0"])[0] == "1"
            count = self.db.clear_tasks(include_active=include_active)
            self._send_json(200, {"cleared": count})
            return

        if len(parts) == 3 and parts[0] == "api" and parts[1] == "tasks":
            tid = parts[2]
            ok = self.db.delete_task(tid)
            self._send_json(200 if ok else 404, {"deleted": tid, "ok": ok})
            return

        if len(parts) == 4 and parts[0] == "api" and parts[1] == "conversations" and parts[3] == "messages":
            cid = parts[2]
            ok = self.db.clear_conversation(cid)
            self._send_json(200 if ok else 404, {"cleared": cid, "ok": ok})
            return

        if len(parts) == 3 and parts[0] == "api" and parts[1] == "conversations":
            cid = parts[2]
            if not self.db.get_conversation(cid):
                self._send_json(404, {"error": "Conversation not found", "ok": False})
                return
            self.db.delete_conversation(cid)
            self._send_json(200, {"deleted": cid, "ok": True})
            return

        self._send_json(404, {"error": "Not found"})

    def _handle_chat_sse(self, body: dict[str, Any], cfg: dict[str, Any]) -> None:
        message = str(body.get("message") or "").strip()
        cid = str(body.get("conversation_id") or "").strip()
        enable_tools = bool(body.get("enable_tools", True))

        if not message:
            self._send_json(400, {"error": "Message is required"})
            return

        client_key = self._client_ip()
        if not self._acquire_concurrency_guard(self.chat_guard, "Chat concurrency limit reached"):
            return

        slot_handed_to_worker = False
        try:
            if not cid or not self.db.get_conversation(cid):
                conv = self.db.create_conversation("New Chat")
                cid = conv["id"]

            ev_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=512)
            cancel_event = threading.Event()
            done_event = threading.Event()

            def emit(ev_type: str, data: dict[str, Any]) -> None:
                while not cancel_event.is_set():
                    try:
                        ev_queue.put((ev_type, data), timeout=0.5)
                        return
                    except queue.Full:
                        continue

            def worker() -> None:
                try:
                    run_agent_turn(
                        db=self.db,
                        cfg=cfg,
                        conversation_id=cid,
                        user_message=message,
                        emit=emit,
                        enable_tools=enable_tools,
                        cancel_event=cancel_event,
                    )
                except Exception as exc:
                    log_event("ERROR", "server", f"Unhandled agent error: {exc}")
                    emit("error", {"message": f"Internal error: {exc}"})
                    emit("done", {})
                finally:
                    done_event.set()
                    self.chat_guard.release(client_key)

            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self._send_security_headers()
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

            def write_sse(ev_type: str, payload: dict[str, Any]) -> None:
                chunk = f"event: {ev_type}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()

            try:
                write_sse("session", {"conversation_id": cid})
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

            thread = threading.Thread(target=worker, daemon=True)
            slot_handed_to_worker = True
            thread.start()

            ping_ticks = 0
            try:
                while True:
                    try:
                        item = ev_queue.get(timeout=0.5)
                        ev_type, data = item
                        ping_ticks = 0
                        write_sse(ev_type, data)
                    except queue.Empty:
                        if done_event.is_set():
                            break
                        # Keepalive comment roughly every 15s while agent is running
                        ping_ticks += 1
                        if ping_ticks >= 30:
                            ping_ticks = 0
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                cancel_event.set()
                log_event("INFO", "server", "SSE client disconnected; cancellation signaled.")
        finally:
            if not slot_handed_to_worker:
                self.chat_guard.release(client_key)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db: HistoryDB | None = None,
    auth_manager: AuthManager | None = None,
    max_workers: int | None = None,
    max_queue_size: int | None = None,
) -> BoundedThreadingHTTPServer:
    cfg = load_config()
    limits = _get_limits_cfg(cfg)
    eff_workers = (
        max(_LIMIT_BOUNDS["max_workers"][0], min(_LIMIT_BOUNDS["max_workers"][1], int(max_workers)))
        if max_workers is not None
        else limits["max_workers"]
    )
    eff_queue = (
        max(_LIMIT_BOUNDS["max_queue_size"][0], min(_LIMIT_BOUNDS["max_queue_size"][1], int(max_queue_size)))
        if max_queue_size is not None
        else limits["max_queue_size"]
    )

    database = db or HistoryDB()
    auth = auth_manager if auth_manager is not None else AuthManager()

    class BoundHandler(LocalDeskHandler):
        pass

    BoundHandler.db = database
    BoundHandler.auth_manager = auth
    BoundHandler.rate_limiter = SlidingWindowRateLimiter(max_clients=1024)
    BoundHandler.active_guard = ConcurrencyGuard(
        max_global=eff_workers,
        max_per_client=limits["max_active_per_client"],
    )
    BoundHandler.chat_guard = ConcurrencyGuard(
        max_global=limits["max_chat_global"],
        max_per_client=limits["max_chat_per_client"],
    )
    BoundHandler.heavy_media_sem = threading.BoundedSemaphore(limits["max_heavy_media_global"])

    return BoundedThreadingHTTPServer(
        (host, port),
        BoundHandler,
        max_workers=eff_workers,
        max_queue_size=eff_queue,
    )
