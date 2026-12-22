"""Configuration and SQLite conversation storage for LocalDesk AI."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from backend.tts import DEFAULT_TTS_CONFIG

_CONFIG_LOCK = threading.RLock()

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
        "providers": {k: dict(v) for k, v in DEFAULT_PROVIDERS.items()},
        "tts": dict(DEFAULT_TTS_CONFIG),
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
        except (json.JSONDecodeError, OSError):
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
        ):
            if k in loaded:
                merged[k] = loaded[k]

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
        return merged


def save_config(cfg: dict[str, Any]) -> None:
    with _CONFIG_LOCK:
        cfg_path = get_config_path()
        tmp_path = cfg_path.with_suffix(".tmp")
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
    return safe


class HistoryDB:
    """Thread-safe SQLite storage for conversations and messages."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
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
                """
            )

    def create_conversation(self, title: str = "New Chat") -> dict[str, Any]:
        cid = str(uuid.uuid4())
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (cid, title[:120], now, now),
            )
        return {"id": cid, "title": title[:120], "created_at": now, "updated_at": now}

    def list_conversations(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_conversation(self, cid: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
        return dict(row) if row else None

    def update_title(self, cid: str, title: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title[:120], time.time(), cid),
            )

    def clear_conversation(self, cid: str) -> bool:
        """Delete all messages in a conversation and reset its title."""
        now = time.time()
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM conversations")
            return int(cur.rowcount or 0)

    def delete_conversation(self, cid: str) -> bool:
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, role, content, meta_json, now),
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, cid))
            return int(cur.lastrowid)

    def get_messages(self, cid: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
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
