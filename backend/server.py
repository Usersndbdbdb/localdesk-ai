"""Lightweight HTTP + SSE server for LocalDesk AI (with gzip, ETag, Origin check, and Clear/Test/Reveal APIs)."""

from __future__ import annotations

import gzip
import hashlib
import json
import mimetypes
import platform
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from backend.agent import resolve_approval, run_agent_turn
from backend.config import HistoryDB, load_config, redact_config, save_config
from backend.logs import clear_logs, format_logs_text, get_logs, log_event
from backend.ocr import OCRError, capture_and_ocr, detect_ocr_capabilities
from backend.providers import list_ollama_models, test_provider_connection
from backend.tools import execute_tool
from backend.stt import STTError, detect_local_stt, test_stt_connection, transcribe_audio
from backend.tts import TTSError, detect_local_tts, synthesize_speech

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# Ensure correct MIME types even on Windows where registry mappings can be stale
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}

_STATIC_CACHE: dict[str, tuple[float, bytes, bytes, str, str]] = {}
_CACHE_LOCK = threading.Lock()
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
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


def _is_valid_host_header(host_header: str | None, server_port: int | None = None) -> bool:
    if not host_header:
        return True
    parsed = urlparse(f"http://{host_header}")
    if parsed.hostname not in _LOOPBACK_HOSTS:
        return False
    if server_port is not None and parsed.port is not None and parsed.port != server_port:
        return False
    return True


def _is_local_origin(origin: str | None, host_header: str | None = None, server_port: int | None = None) -> bool:
    if not _is_valid_host_header(host_header, server_port):
        return False
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.hostname not in _LOOPBACK_HOSTS:
        return False
    if server_port is not None and parsed.port != server_port:
        return False
    if host_header:
        host_parsed = urlparse(f"http://{host_header}")
        if parsed.netloc != host_parsed.netloc:
            return False
    return True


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

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send_json(self, status: int, data: Any, close_conn: bool = False) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if close_conn:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, status: int, data: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self, max_bytes: int = 2_000_000) -> dict[str, Any] | None:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len.strip() == "":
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
            return {}
        if length > max_bytes:
            self._send_json(413, {"error": f"Request body too large (max {max_bytes} bytes)."}, close_conn=True)
            return None
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Malformed JSON request body."})
            return None
        if not isinstance(parsed, dict):
            self._send_json(400, {"error": "JSON body must be an object."})
            return None
        return parsed

    def _check_origin(self) -> bool:
        server_port = self.server.server_address[1] if hasattr(self.server, "server_address") else None
        origin = self.headers.get("Origin")
        host_header = self.headers.get("Host")
        if not _is_local_origin(origin, host_header, server_port=server_port):
            log_event("WARN", "server", f"Blocked cross-origin/invalid-host request (Host={host_header}, Origin={origin})")
            self._send_json(403, {"error": "Cross-origin requests are blocked for security."})
            return False
        return True

    def _serve_static(self, rel_path: str) -> None:
        safe_rel = rel_path.lstrip("/") or "index.html"
        target = (WEB_DIR / safe_rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._send_json(404, {"error": "Not found"})
            return

        raw, gz, etag, ctype = _load_static_cached(target)
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return

        accept_enc = self.headers.get("Accept-Encoding", "")
        use_gz = "gzip" in accept_enc and len(raw) > 512
        payload = gz if use_gz else raw

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html", "/settings", "/settings.html", "/style.css", "/app.js", "/settings.js"):
            if path == "/":
                self._serve_static("index.html")
            elif path == "/settings":
                self._serve_static("settings.html")
            else:
                self._serve_static(path)
            return

        if path.startswith("/api/") and not self._check_origin():
            return

        if path == "/api/health":
            cfg = load_config()
            sys_txt = execute_tool("system_info", {}, cfg.get("workspace_dir", "."))
            self._send_json(
                200,
                {
                    "status": "ok",
                    "os_name": platform.system(),
                    "system_info": sys_txt,
                },
            )
            return

        if path == "/api/config":
            self._send_json(200, redact_config(load_config()))
            return

        if path == "/api/ollama/models":
            cfg = load_config()
            ollama_url = cfg.get("providers", {}).get("ollama", {}).get("base_url", "http://127.0.0.1:11434")
            self._send_json(200, list_ollama_models(ollama_url))
            return

        if path == "/api/tts/status":
            cfg = load_config()
            tts_cfg = cfg.get("tts") or {}
            engine = tts_cfg.get("engine")
            base_url = tts_cfg.get("base_url") or ""
            piper_url = base_url if engine == "piper_http" and base_url else "http://127.0.0.1:5000"
            kokoro_url = base_url if engine == "openai_compat" and base_url else "http://127.0.0.1:8880/v1"
            self._send_json(200, detect_local_tts(piper_url=piper_url, kokoro_url=kokoro_url))
            return

        if path == "/api/stt/status":
            cfg = load_config()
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
                limit = int(raw_limit)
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
        if not self._check_origin():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        body_limit = 24_000_000 if path == "/api/stt/transcribe" else 2_000_000
        body = self._read_json_body(max_bytes=body_limit)
        if body is None:
            return

        if path == "/api/config":
            cfg = load_config()
            for key in ("active_provider", "execution_mode", "workspace_dir", "system_prompt"):
                if key in body and isinstance(body[key], str):
                    cfg[key] = body[key]
            if "temperature" in body:
                try:
                    cfg["temperature"] = max(0.0, min(2.0, float(body["temperature"])))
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
                        t_cfg["speed"] = max(0.5, min(2.0, float(t_in["speed"])))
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
            return

        if path == "/api/tts/speak":
            cfg = load_config()
            tts_cfg = dict(cfg.get("tts") or {})
            text = str(body.get("text") or "").strip()
            voice = body.get("voice") if isinstance(body.get("voice"), str) else None
            speed = body.get("speed")
            try:
                audio, ctype = synthesize_speech(tts_cfg, cfg, text, voice_override=voice, speed_override=speed)
                self._send_bytes(200, audio, ctype)
            except TTSError as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if path == "/api/tts/test":
            cfg = load_config()
            tts_cfg = dict(cfg.get("tts") or {})
            for field in ("engine", "voice", "base_url", "model"):
                if field in body and isinstance(body[field], str):
                    tts_cfg[field] = body[field].strip()
            if "speed" in body:
                try:
                    tts_cfg["speed"] = max(0.5, min(2.0, float(body["speed"])))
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
            return

        if path == "/api/stt/transcribe":
            import base64 as _b64

            cfg = load_config()
            stt_cfg = dict(cfg.get("stt") or {})
            audio_b64 = str(body.get("audio_base64") or "").strip()
            if not audio_b64:
                self._send_json(400, {"error": "No audio data received."})
                return
            if "," in audio_b64 and audio_b64.startswith("data:"):
                audio_b64 = audio_b64.split(",", 1)[1]
            try:
                audio_bytes = _b64.b64decode(audio_b64, validate=False)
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
            return

        if path == "/api/stt/test":
            cfg = load_config()
            stt_cfg = dict(cfg.get("stt") or {})
            for field in ("engine", "language", "base_url", "model"):
                if field in body and isinstance(body[field], str):
                    stt_cfg[field] = body[field].strip()
            if isinstance(body.get("api_key"), str) and body["api_key"].strip():
                stt_cfg["api_key"] = body["api_key"].strip()
            self._send_json(200, test_stt_connection(stt_cfg, cfg))
            return

        if path == "/api/ocr/read":
            cfg = load_config()
            target = str(body.get("target") or "screen").strip().lower()
            image_path = str(body.get("image_path") or "").strip() or None
            language = str(body.get("language") or (cfg.get("stt") or {}).get("language") or "en")
            try:
                res = capture_and_ocr(
                    target=target,
                    image_path=image_path,
                    workspace_dir=cfg.get("workspace_dir") or ".",
                    language=language,
                )
                self._send_json(200, res)
            except OCRError as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if path == "/api/config/reveal":
            pid = str(body.get("provider_id") or "")
            cfg = load_config()
            pdata = cfg.get("providers", {}).get(pid)
            if not pdata:
                self._send_json(404, {"error": "Provider not found"})
                return
            self._send_json(200, {"provider_id": pid, "api_key": pdata.get("api_key") or ""})
            return

        if path == "/api/config/test":
            pid = str(body.get("provider_id") or "")
            cfg = load_config()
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
            self._handle_chat_sse(body)
            return

        self._send_json(404, {"error": "Not found"})

    def do_DELETE(self) -> None:
        if not self._check_origin():
            return
        parsed = urlparse(self.path)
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
        cancel_event = threading.Event()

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
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                log_event("ERROR", "server", f"Unhandled agent error: {exc}")
                emit("error", {"message": f"Internal error: {exc}"})
                emit("done", {})
            finally:
                ev_queue.put(None)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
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
                try:
                    item = ev_queue.get(timeout=15.0)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if item is None:
                    break
                ev_type, data = item
                write_sse(ev_type, data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            cancel_event.set()
            log_event("INFO", "server", "SSE client disconnected; cancellation signaled.")


def create_server(host: str = "127.0.0.1", port: int = 8765, db: HistoryDB | None = None) -> ThreadingHTTPServer:
    database = db or HistoryDB()

    class BoundHandler(LocalDeskHandler):
        pass

    BoundHandler.db = database
    return ThreadingHTTPServer((host, port), BoundHandler)
