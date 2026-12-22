"""Lightweight HTTP + SSE server for LocalDesk AI."""

from __future__ import annotations

import json
import mimetypes
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.agent import resolve_approval, run_agent_turn
from backend.config import HistoryDB, load_config, redact_config, save_config
from backend.providers import list_ollama_models
from backend.tools import execute_tool

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class LocalDeskHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    db: HistoryDB = None  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        # Keep terminal output clean; only log errors if needed
        pass

    def _send_json(self, status: int, data: Any) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _serve_static(self, rel_path: str) -> None:
        safe_rel = rel_path.lstrip("/") or "index.html"
        target = (WEB_DIR / safe_rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._send_json(404, {"error": "Not found"})
            return
        ctype, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html", "/style.css", "/app.js"):
            self._serve_static("index.html" if path == "/" else path)
            return

        if path == "/api/health":
            cfg = load_config()
            sys_txt = execute_tool("system_info", {}, cfg.get("workspace_dir", "."))
            self._send_json(200, {"status": "ok", "system_info": sys_txt})
            return

        if path == "/api/config":
            self._send_json(200, redact_config(load_config()))
            return

        if path == "/api/ollama/models":
            cfg = load_config()
            ollama_url = cfg.get("providers", {}).get("ollama", {}).get("base_url", "http://127.0.0.1:11434")
            self._send_json(200, list_ollama_models(ollama_url))
            return

        if path == "/api/conversations":
            self._send_json(200, {"conversations": self.db.list_conversations()})
            return

        if path.startswith("/api/conversations/") and path.endswith("/messages"):
            cid = path.split("/")[3]
            conv = self.db.get_conversation(cid)
            if not conv:
                self._send_json(404, {"error": "Conversation not found"})
                return
            self._send_json(200, {"conversation": conv, "messages": self.db.get_messages(cid)})
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._read_json_body()

        if path == "/api/config":
            cfg = load_config()
            for key in ("active_provider", "execution_mode", "workspace_dir", "system_prompt"):
                if key in body and isinstance(body[key], str):
                    cfg[key] = body[key]
            if "temperature" in body:
                cfg["temperature"] = float(body["temperature"])
            if "max_tokens" in body:
                cfg["max_tokens"] = int(body["max_tokens"])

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

            save_config(cfg)
            self._send_json(200, redact_config(cfg))
            return

        if path == "/api/conversations":
            title = str(body.get("title") or "New Chat")
            conv = self.db.create_conversation(title=title)
            self._send_json(201, conv)
            return

        if path == "/api/approve":
            approval_id = str(body.get("approval_id") or "")
            approved = bool(body.get("approved", False))
            ok = resolve_approval(approval_id, approved)
            self._send_json(200 if ok else 404, {"ok": ok})
            return

        if path == "/api/chat":
            self._handle_chat_sse(body)
            return

        self._send_json(404, {"error": "Not found"})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/conversations/"):
            cid = path.split("/")[3]
            self.db.delete_conversation(cid)
            self._send_json(200, {"deleted": cid})
            return
        self._send_json(404, {"error": "Not found"})

    def _handle_chat_sse(self, body: dict[str, Any]) -> None:
        message = str(body.get("message") or "").strip()
        cid = str(body.get("conversation_id") or "").strip()
        enable_tools = bool(body.get("enable_tools", True))

        if not message:
            self._send_json(400, {"error": "Message is required"})
            return

        if not cid or not self.db.get_conversation(cid):
            conv = self.db.create_conversation("New Chat")
            cid = conv["id"]

        cfg = load_config()
        ev_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()

        def emit(ev_type: str, data: dict[str, Any]) -> None:
            ev_queue.put((ev_type, data))

        def worker() -> None:
            try:
                run_agent_turn(
                    db=self.db,
                    cfg=cfg,
                    conversation_id=cid,
                    user_message=message,
                    emit=emit,
                    enable_tools=enable_tools,
                )
            except Exception as exc:
                emit("error", {"message": f"Internal error: {exc}"})
                emit("done", {})
            finally:
                ev_queue.put(None)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def write_sse(ev_type: str, payload: dict[str, Any]) -> None:
            chunk = f"event: {ev_type}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()

        write_sse("session", {"conversation_id": cid})
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        try:
            while True:
                item = ev_queue.get()
                if item is None:
                    break
                ev_type, data = item
                write_sse(ev_type, data)
        except (BrokenPipeError, ConnectionResetError):
            pass


def create_server(host: str = "127.0.0.1", port: int = 8765, db: HistoryDB | None = None) -> ThreadingHTTPServer:
    database = db or HistoryDB()

    class BoundHandler(LocalDeskHandler):
        pass

    BoundHandler.db = database
    return ThreadingHTTPServer((host, port), BoundHandler)
