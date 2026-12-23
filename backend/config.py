"""Configuration and SQLite conversation storage for LocalDesk AI."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from backend.limits import (
    DEFAULT_AUTH_RATE_LIMIT_RPM,
    DEFAULT_CHAT_RATE_LIMIT_RPM,
    DEFAULT_MAX_ACTIVE_PER_CLIENT,
    DEFAULT_MAX_CHAT_GLOBAL,
    DEFAULT_MAX_HEAVY_MEDIA_GLOBAL,
    DEFAULT_MAX_QUEUE_SIZE,
    DEFAULT_MAX_WORKERS,
    DEFAULT_RATE_LIMIT_RPM,
)
from backend.logs import log_event
from backend.stt import DEFAULT_STT_CONFIG
from backend.tts import DEFAULT_TTS_CONFIG

_CONFIG_LOCK = threading.RLock()

DEFAULT_LIMITS_CONFIG: dict[str, int] = {
    "max_workers": DEFAULT_MAX_WORKERS,
    "max_queue_size": DEFAULT_MAX_QUEUE_SIZE,
    "rate_limit_rpm": DEFAULT_RATE_LIMIT_RPM,
    "auth_rate_limit_rpm": DEFAULT_AUTH_RATE_LIMIT_RPM,
    "chat_rate_limit_rpm": DEFAULT_CHAT_RATE_LIMIT_RPM,
    "max_chat_global": DEFAULT_MAX_CHAT_GLOBAL,
    "max_active_per_client": DEFAULT_MAX_ACTIVE_PER_CLIENT,
    "max_heavy_media_global": DEFAULT_MAX_HEAVY_MEDIA_GLOBAL,
}

_LIMIT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_workers": (1, 64),
    "max_queue_size": (1, 128),
    "rate_limit_rpm": (1, 6000),
    "auth_rate_limit_rpm": (1, 600),
    "chat_rate_limit_rpm": (1, 600),
    "max_chat_global": (1, 16),
    "max_active_per_client": (1, 32),
    "max_heavy_media_global": (1, 8),
}

DEFAULT_PROVIDERS: dict[str, dict[str, Any]] = {
    "ollama": {
        "label": "Ollama (Offline Local)",
        "type": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "api_key": "",
        "model": "qwen2.5:3b",
        "offline": True,
    },
    "llamacpp": {
        "label": "LM Studio / llama.cpp (Offline)",
        "type": "openai",
        "base_url": "http://127.0.0.1:1234/v1",
        "api_key": "local",
        "model": "local-model",
        "offline": True,
    },
    "openai": {
        "label": "OpenAI",
        "type": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "gpt-4o-mini",
        "offline": False,
    },
    "anthropic": {
        "label": "Anthropic (Claude)",
        "type": "anthropic",
        "base_url": "https://api.anthropic.com",
        "api_key": "",
        "model": "claude-3-5-haiku-latest",
        "offline": False,
    },
    "gemini": {
        "label": "Google Gemini",
        "type": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_key": "",
        "model": "gemini-2.5-flash",
        "offline": False,
    },
    "openrouter": {
        "label": "OpenRouter",
        "type": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": "",
        "model": "openai/gpt-4o-mini",
        "offline": False,
    },
    "custom": {
        "label": "Custom OpenAI-Compatible",
        "type": "openai",
        "base_url": "http://127.0.0.1:8000/v1",
        "api_key": "",
        "model": "",
        "offline": False,
    },
}

DEFAULT_SYSTEM_PROMPT = (
    "You are LocalDesk AI, a helpful, concise, and capable desktop assistant. "
    "You can chat with the user and perform real work on their computer using your tools "
    "(reading/writing files, listing directories, searching files, checking system info, and running shell commands). "
    "Always prefer safe, non-destructive commands and explain clearly what you did."
)


def _clean_string_list(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    return [item.strip() for item in val if isinstance(item, str) and item.strip()]


def _merge_limits(raw: Any) -> dict[str, int]:
    merged = dict(DEFAULT_LIMITS_CONFIG)
    if not isinstance(raw, dict):
        return merged
    for key, (lo, hi) in _LIMIT_BOUNDS.items():
        if key not in raw:
            continue
        val = raw[key]
        if isinstance(val, bool):
            continue
        try:
            num = int(val)
        except (TypeError, ValueError):
            continue
        merged[key] = max(lo, min(hi, num))
    return merged


def get_data_dir() -> Path:
    env_dir = os.environ.get("LOCALDESK_DATA_DIR")
    if env_dir:
        path = Path(env_dir).expanduser()
    else:
        path = Path.home() / ".local" / "share" / "localdesk-ai"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_path() -> Path:
    return get_data_dir() / "config.json"


def get_db_path() -> Path:
    return get_data_dir() / "history.db"


def _default_config() -> dict[str, Any]:
    return {
        "active_provider": "ollama",
        "execution_mode": "ask",  # "ask" | "auto"
        "workspace_dir": str(Path.home()),
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "temperature": 0.3,
        "max_tokens": 2048,
        "max_steps": 8,
        "trusted_origins": [],
        "trusted_hosts": [],
        "allowed_dirs": [],
        "allow_privileged_shell": False,
        "allow_remote_access": False,
        "require_auth_for_localhost": True,
        "limits": dict(DEFAULT_LIMITS_CONFIG),
        "providers": {k: dict(v) for k, v in DEFAULT_PROVIDERS.items()},
        "tts": dict(DEFAULT_TTS_CONFIG),
        "stt": dict(DEFAULT_STT_CONFIG),
    }


def load_config() -> dict[str, Any]:
    with _CONFIG_LOCK:
        cfg_path = get_config_path()
        default_cfg = _default_config()
        if not cfg_path.exists():
            save_config(default_cfg)
            return default_cfg

        try:
            with cfg_path.open("r", encoding="utf-8") as f:
                loaded = json.load(f)
        except json.JSONDecodeError as exc:
            backup = cfg_path.with_name(f"{cfg_path.name}.corrupt.{int(time.time())}")
            try:
                cfg_path.replace(backup)
                log_event("ERROR", "config", f"Corrupted config.json backed up to {backup.name}: {exc}")
            except OSError:
                log_event("ERROR", "config", f"Corrupted config.json could not be parsed: {exc}")
            return default_cfg
        except OSError as exc:
            log_event("ERROR", "config", f"Failed to read config.json: {exc}")
            return default_cfg

        if not isinstance(loaded, dict):
            return default_cfg

        merged = dict(default_cfg)
        for k in (
            "active_provider",
            "execution_mode",
            "workspace_dir",
            "system_prompt",
            "temperature",
            "max_tokens",
            "max_steps",
        ):
            if k in loaded:
                merged[k] = loaded[k]

        for k in ("trusted_origins", "trusted_hosts", "allowed_dirs"):
            if k in loaded:
                merged[k] = _clean_string_list(loaded[k])

        for k in ("allow_privileged_shell", "allow_remote_access", "require_auth_for_localhost"):
            if isinstance(loaded.get(k), bool):
                merged[k] = loaded[k]

        merged["limits"] = _merge_limits(loaded.get("limits"))

        providers = {k: dict(v) for k, v in DEFAULT_PROVIDERS.items()}
        loaded_providers = loaded.get("providers")
        if isinstance(loaded_providers, dict):
            for pid, pdata in loaded_providers.items():
                if not isinstance(pdata, dict):
                    continue
                if pid in providers:
                    providers[pid].update(pdata)
                else:
                    providers[pid] = dict(pdata)
        merged["providers"] = providers

        tts_cfg = dict(DEFAULT_TTS_CONFIG)
        if isinstance(loaded.get("tts"), dict):
            tts_cfg.update(loaded["tts"])
        merged["tts"] = tts_cfg

        stt_cfg = dict(DEFAULT_STT_CONFIG)
        if isinstance(loaded.get("stt"), dict):
            stt_cfg.update(loaded["stt"])
        merged["stt"] = stt_cfg
        return merged


def save_config(cfg: dict[str, Any]) -> None:
    with _CONFIG_LOCK:
        cfg_path = get_config_path()
        tmp_path = cfg_path.with_name(f".{cfg_path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        tmp_path.replace(cfg_path)
        try:
            os.chmod(cfg_path, 0o600)
        except OSError:
            pass


def mask_api_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "•" * max(4, len(key))
    return f"{key[:4]}...{key[-4:]}"


def redact_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of config with API keys masked for safe UI display."""
    safe = json.loads(json.dumps(cfg))
    safe["config_path"] = str(get_config_path())
    for pdata in safe.get("providers", {}).values():
        key = str(pdata.get("api_key") or "")
        pdata["has_api_key"] = bool(key)
        pdata["api_key_masked"] = mask_api_key(key)
        pdata.pop("api_key", None)
    tts_data = safe.get("tts")
    if isinstance(tts_data, dict):
        tkey = str(tts_data.get("api_key") or "")
        tts_data["has_api_key"] = bool(tkey)
        tts_data["api_key_masked"] = mask_api_key(tkey)
        tts_data.pop("api_key", None)
    stt_data = safe.get("stt")
    if isinstance(stt_data, dict):
        skey = str(stt_data.get("api_key") or "")
        stt_data["has_api_key"] = bool(skey)
        stt_data["api_key_masked"] = mask_api_key(skey)
        stt_data.pop("api_key", None)
    return safe


class HistoryDB:
    """Thread-safe SQLite storage for conversations and messages."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA cache_size = -8000")
            conn.execute("PRAGMA temp_store = MEMORY")
            return conn
        except Exception:
            conn.close()
            raise

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connection() as conn:
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.OperationalError:
                pass
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
                CREATE INDEX IF NOT EXISTS idx_conv_updated ON conversations(updated_at DESC);
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT,
                    objective TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    plan TEXT NOT NULL DEFAULT '[]',
                    completed_steps TEXT NOT NULL DEFAULT '[]',
                    pending_steps TEXT NOT NULL DEFAULT '[]',
                    errors TEXT NOT NULL DEFAULT '[]',
                    retries INTEGER NOT NULL DEFAULT 0,
                    required_approvals TEXT NOT NULL DEFAULT '[]',
                    final_result TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_updated ON tasks(updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
                """
            )

    def create_conversation(self, title: str = "New Chat") -> dict[str, Any]:
        cid = str(uuid.uuid4())
        now = time.time()
        with self._lock, self._connection() as conn:
            conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (cid, title[:120], now, now),
            )
        return {"id": cid, "title": title[:120], "created_at": now, "updated_at": now}

    def list_conversations(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_conversation(self, cid: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
        return dict(row) if row else None

    def update_title(self, cid: str, title: str) -> None:
        with self._lock, self._connection() as conn:
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title[:120], time.time(), cid),
            )

    def clear_conversation(self, cid: str) -> bool:
        """Delete all messages in a conversation and reset its title."""
        now = time.time()
        with self._lock, self._connection() as conn:
            exists = conn.execute("SELECT 1 FROM conversations WHERE id = ?", (cid,)).fetchone()
            if not exists:
                return False
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (cid,))
            conn.execute(
                "UPDATE conversations SET title = 'New Chat', updated_at = ? WHERE id = ?",
                (now, cid),
            )
            return True

    def clear_all_conversations(self) -> int:
        """Delete all conversations and messages."""
        with self._lock, self._connection() as conn:
            cur = conn.execute("DELETE FROM conversations")
            return int(cur.rowcount or 0)

    def delete_conversation(self, cid: str) -> bool:
        with self._lock, self._connection() as conn:
            cur = conn.execute("DELETE FROM conversations WHERE id = ?", (cid,))
            return bool(cur.rowcount)

    def add_message(
        self,
        cid: str,
        role: str,
        content: str,
        meta: dict[str, Any] | None = None,
    ) -> int:
        now = time.time()
        meta_json = json.dumps(meta or {})
        with self._lock, self._connection() as conn:
            cur = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, role, content, meta_json, now),
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, cid))
            return int(cur.lastrowid)

    def get_messages(self, cid: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id, role, content, meta, created_at FROM messages WHERE conversation_id = ? ORDER BY id ASC",
                (cid,),
            ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            try:
                item["meta"] = json.loads(item["meta"] or "{}")
            except json.JSONDecodeError:
                item["meta"] = {}
            result.append(item)
        return result

    # --- Persistent Tasks ---
    VALID_TASK_STATUSES = {
        "pending",
        "in_progress",
        "waiting_approval",
        "completed",
        "partial",
        "failed",
        "blocked",
        "cancelled",
    }

    @staticmethod
    def _clean_str_list(val: Any) -> list[str]:
        if val is None:
            return []
        if isinstance(val, str):
            s = val.strip()
            return [s] if s else []
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
        return [str(val).strip()]

    @staticmethod
    def _decode_task(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        for field in ("plan", "completed_steps", "pending_steps", "errors", "required_approvals"):
            try:
                parsed = json.loads(item.get(field) or "[]")
                item[field] = parsed if isinstance(parsed, list) else []
            except (json.JSONDecodeError, TypeError):
                item[field] = []
        item["retries"] = int(item.get("retries") or 0)
        item["final_result"] = str(item.get("final_result") or "")
        return item

    def create_task(
        self,
        objective: str,
        *,
        status: str = "pending",
        plan: list[str] | None = None,
        completed_steps: list[str] | None = None,
        pending_steps: list[str] | None = None,
        errors: list[str] | None = None,
        retries: int = 0,
        required_approvals: list[str] | None = None,
        final_result: str = "",
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        obj = str(objective or "").strip()[:500]
        if not obj:
            raise ValueError("Task objective is required.")
        st = status if status in self.VALID_TASK_STATUSES else "pending"
        tid = f"task-{uuid.uuid4().hex[:8]}"
        now = time.time()
        clean_plan = self._clean_str_list(plan)
        clean_completed = self._clean_str_list(completed_steps)
        # Default pending_steps to plan minus completed_steps when plan is given
        if pending_steps is None and clean_plan:
            done_set = {s.lower() for s in clean_completed}
            clean_pending = [s for s in clean_plan if s.lower() not in done_set]
        else:
            clean_pending = self._clean_str_list(pending_steps)
        clean_errors = self._clean_str_list(errors)
        clean_approvals = self._clean_str_list(required_approvals)
        conv_ref = conversation_id if conversation_id and self.get_conversation(conversation_id) else None
        with self._lock, self._connection() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, conversation_id, objective, status, plan, completed_steps,
                    pending_steps, errors, retries, required_approvals, final_result,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    conv_ref,
                    obj,
                    st,
                    json.dumps(clean_plan),
                    json.dumps(clean_completed),
                    json.dumps(clean_pending),
                    json.dumps(clean_errors),
                    max(0, int(retries or 0)),
                    json.dumps(clean_approvals),
                    str(final_result or "")[:4000],
                    now,
                    now,
                ),
            )
        return self.get_task(tid)  # type: ignore[return-value]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._decode_task(row) if row else None

    def list_tasks(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(1, min(200, int(limit or 100)))
        if status and status not in self.VALID_TASK_STATUSES:
            return []
        with self._connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM tasks
                    ORDER BY
                        CASE status
                            WHEN 'waiting_approval' THEN 0
                            WHEN 'in_progress' THEN 1
                            WHEN 'blocked' THEN 2
                            WHEN 'pending' THEN 3
                            WHEN 'partial' THEN 4
                            WHEN 'failed' THEN 5
                            WHEN 'completed' THEN 6
                            WHEN 'cancelled' THEN 7
                            ELSE 8
                        END,
                        updated_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [self._decode_task(r) for r in rows]

    def update_task(self, task_id: str, **updates: Any) -> dict[str, Any] | None:
        with self._lock:
            current = self.get_task(task_id)
            if not current:
                return None

            objective = str(updates["objective"]).strip()[:500] if "objective" in updates and updates["objective"] is not None else current["objective"]
            if not objective:
                objective = current["objective"]
            status = current["status"]
            if "status" in updates and updates["status"] in self.VALID_TASK_STATUSES:
                status = updates["status"]

            plan = self._clean_str_list(updates["plan"]) if "plan" in updates and updates["plan"] is not None else list(current["plan"])
            completed = self._clean_str_list(updates["completed_steps"]) if "completed_steps" in updates and updates["completed_steps"] is not None else list(current["completed_steps"])
            pending = self._clean_str_list(updates["pending_steps"]) if "pending_steps" in updates and updates["pending_steps"] is not None else list(current["pending_steps"])
            errors = self._clean_str_list(updates["errors"]) if "errors" in updates and updates["errors"] is not None else list(current["errors"])
            approvals = self._clean_str_list(updates["required_approvals"]) if "required_approvals" in updates and updates["required_approvals"] is not None else list(current["required_approvals"])
            retries = max(0, int(updates["retries"])) if "retries" in updates and updates["retries"] is not None else int(current["retries"])
            final_result = str(updates["final_result"])[:4000] if "final_result" in updates and updates["final_result"] is not None else current["final_result"]

            if updates.get("step"):
                step_txt = str(updates["step"]).strip()
                if step_txt:
                    if step_txt not in completed:
                        completed.append(step_txt)
                    pending = [p for p in pending if p.lower() != step_txt.lower()]

            if updates.get("error"):
                err_txt = str(updates["error"]).strip()
                if err_txt:
                    errors.append(err_txt[:1000])

            if updates.get("increment_retry"):
                retries += 1

            now = time.time()
            with self._connection() as conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET objective = ?, status = ?, plan = ?, completed_steps = ?,
                        pending_steps = ?, errors = ?, retries = ?, required_approvals = ?,
                        final_result = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        objective,
                        status,
                        json.dumps(plan),
                        json.dumps(completed),
                        json.dumps(pending),
                        json.dumps(errors),
                        retries,
                        json.dumps(approvals),
                        final_result,
                        now,
                        task_id,
                    ),
                )
            return self.get_task(task_id)

    def delete_task(self, task_id: str) -> bool:
        with self._lock, self._connection() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return bool(cur.rowcount)

    def clear_tasks(self, include_active: bool = False) -> int:
        with self._lock, self._connection() as conn:
            if include_active:
                cur = conn.execute("DELETE FROM tasks")
            else:
                cur = conn.execute(
                    "DELETE FROM tasks WHERE status IN ('completed', 'cancelled', 'failed')"
                )
            return int(cur.rowcount or 0)

