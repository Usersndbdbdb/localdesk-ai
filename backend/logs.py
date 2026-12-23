"""Lightweight thread-safe ring buffer + rotating file logger with automatic secret redaction."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

MAX_LOG_ENTRIES = 500
MAX_LOG_FILE_BYTES = 1_000_000  # 1 MB per file, keeps 1 backup (.1)
VALID_LEVELS = ("DEBUG", "INFO", "WARN", "ERROR")
_LEVEL_ALIASES = {"WARNING": "WARN", "ERR": "ERROR", "CRITICAL": "ERROR"}

_LOCK = threading.RLock()
_BUFFER: deque[dict[str, Any]] = deque(maxlen=MAX_LOG_ENTRIES)
_LOADED_FOR_PATH: str | None = None
_SEQ = 0

_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}", re.IGNORECASE),
    re.compile(r"((?:x-goog-api-key|x-api-key|authorization)[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;]{8,})", re.IGNORECASE),
    re.compile(r"([?&](?:key|api_key|token|access_token)=)([^&\s\"']+)", re.IGNORECASE),
    re.compile(r"(\"api_key\"\s*:\s*\")([^\"]+)(\")", re.IGNORECASE),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z_\-]{12,})\b"),
]


def _data_dir() -> Path:
    env_dir = os.environ.get("LOCALDESK_DATA_DIR")
    path = Path(env_dir).expanduser() if env_dir else (Path.home() / ".local" / "share" / "localdesk-ai")
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_log_path() -> Path:
    return _data_dir() / "localdesk.log"


def redact_secrets(text: str) -> str:
    """Mask API keys, bearer tokens, and query-param secrets in log text."""
    out = str(text or "")
    for pat in _SECRET_PATTERNS:
        if pat.groups == 3:
            out = pat.sub(r"\1[REDACTED]\3", out)
        elif pat.groups == 2:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def _normalize_level(level: str) -> str:
    upper = str(level or "INFO").strip().upper()
    upper = _LEVEL_ALIASES.get(upper, upper)
    return upper if upper in VALID_LEVELS else "INFO"


def _ensure_loaded_locked() -> None:
    global _LOADED_FOR_PATH, _SEQ
    path = get_log_path()
    path_str = str(path)
    if _LOADED_FOR_PATH == path_str:
        return
    _LOADED_FOR_PATH = path_str
    _BUFFER.clear()
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-MAX_LOG_ENTRIES:]
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if isinstance(entry, dict) and entry.get("message") is not None:
                    _SEQ += 1
                    entry.setdefault("id", _SEQ)
                    _BUFFER.append(entry)
            except json.JSONDecodeError:
                continue
    except OSError:
        pass


def _rotate_if_needed_locked(path: Path) -> None:
    try:
        if path.is_file() and path.stat().st_size >= MAX_LOG_FILE_BYTES:
            backup = path.with_suffix(path.suffix + ".1")
            if backup.exists():
                backup.unlink()
            path.replace(backup)
    except OSError:
        pass


def log_event(
    level: str,
    source: str,
    message: str,
    details: str | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record a redacted log entry in memory and append it to localdesk.log."""
    global _SEQ
    norm_level = _normalize_level(level)
    norm_source = str(source or "app").strip().lower()[:32] or "app"
    clean_msg = redact_secrets(str(message or "")).strip()[:2000]

    clean_details = ""
    if details is not None:
        if isinstance(details, dict):
            try:
                raw_det = json.dumps(details, ensure_ascii=False)
            except Exception:
                raw_det = str(details)
        else:
            raw_det = str(details)
        clean_details = redact_secrets(raw_det).strip()[:4000]

    ts = time.time()
    entry: dict[str, Any] = {
        "ts": round(ts, 3),
        "level": norm_level,
        "source": norm_source,
        "message": clean_msg,
    }
    if clean_details:
        entry["details"] = clean_details

    with _LOCK:
        _ensure_loaded_locked()
        _SEQ += 1
        entry["id"] = _SEQ
        _BUFFER.append(entry)

        path = get_log_path()
        try:
            _rotate_if_needed_locked(path)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except OSError:
            pass
    return entry


def get_logs(
    level: str | None = None,
    source: str | None = None,
    search: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """Return filtered newest-first logs plus level counts and file path."""
    safe_limit = max(1, min(MAX_LOG_ENTRIES, int(limit or 200)))
    want_level = _normalize_level(level) if level and str(level).strip().upper() not in ("", "ALL") else None
    want_source = str(source).strip().lower() if source and str(source).strip().lower() not in ("", "all") else None
    query = str(search or "").strip().lower()

    with _LOCK:
        _ensure_loaded_locked()
        all_entries = list(_BUFFER)
        path_str = str(get_log_path())

    counts = {"ERROR": 0, "WARN": 0, "INFO": 0, "DEBUG": 0}
    sources_seen: set[str] = set()
    for e in all_entries:
        lv = _normalize_level(str(e.get("level") or "INFO"))
        counts[lv] = counts.get(lv, 0) + 1
        if e.get("source"):
            sources_seen.add(str(e["source"]))

    filtered: list[dict[str, Any]] = []
    for e in reversed(all_entries):
        if want_level and _normalize_level(str(e.get("level") or "INFO")) != want_level:
            continue
        if want_source and str(e.get("source") or "").lower() != want_source:
            continue
        if query:
            hay = f"{e.get('source', '')} {e.get('message', '')} {e.get('details', '')}".lower()
            if query not in hay:
                continue
        filtered.append(e)
        if len(filtered) >= safe_limit:
            break

    return {
        "logs": filtered,
        "total": len(all_entries),
        "matched": len(filtered),
        "counts": counts,
        "sources": sorted(sources_seen),
        "log_path": path_str,
    }


def clear_logs() -> int:
    """Clear in-memory log buffer and remove localdesk.log files."""
    with _LOCK:
        _ensure_loaded_locked()
        removed = len(_BUFFER)
        _BUFFER.clear()
        path = get_log_path()
        for target in (path, path.with_suffix(path.suffix + ".1")):
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
    return removed


def format_logs_text(entries: list[dict[str, Any]]) -> str:
    """Render log entries as readable plain text for copy/download."""
    lines: list[str] = []
    for e in entries:
        ts_val = float(e.get("ts") or 0)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts_val)) if ts_val else ""
        lv = str(e.get("level") or "INFO").ljust(5)
        src = str(e.get("source") or "app")
        msg = str(e.get("message") or "")
        line = f"[{stamp}] {lv} [{src}] {msg}"
        if e.get("details"):
            line += f" | {e['details']}"
        lines.append(line)
    return "\n".join(lines)
