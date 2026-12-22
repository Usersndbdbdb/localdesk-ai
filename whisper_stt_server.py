#!/usr/bin/env python3
"""Lightweight local OpenAI-compatible Speech-to-Text (STT) server using faster-whisper.

Designed for 12 GB RAM Linux & Windows desktops (CPU int8 quantization + Silero VAD).
Serves:
  - GET  /health                   -> {"status": "ok", "model": ..., "device": ..., "compute_type": ...}
  - GET  /v1/models                -> {"data": [{"id": ..., "object": "model"}]}
  - POST /v1/audio/transcriptions  -> multipart/form-data (file, optional language) -> {"text": ..., "language": ...}

Usage (run inside .stt-venv created by setup-stt.sh / setup-stt-windows.bat):
  python whisper_stt_server.py --model base.en --port 5001
  python whisper_stt_server.py --model small --compute-type int8 --device cpu
"""

from __future__ import annotations

import argparse
import email.policy
import json
import os
import sys
import tempfile
import threading
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


def parse_multipart(content_type: str, raw_body: bytes) -> tuple[dict[str, str], tuple[str, bytes] | None]:
    """Parse multipart/form-data with stdlib email.parser (Python 3.12+ safe, no cgi module)."""
    header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    msg = BytesParser(policy=email.policy.HTTP).parsebytes(header_bytes + raw_body)
    fields: dict[str, str] = {}
    file_part: tuple[str, bytes] | None = None

    if not msg.is_multipart():
        return fields, None

    for part in msg.iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        name = part.get_param("name", header="content-disposition") or ""
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename or name == "file":
            file_part = (Path(filename or "audio.wav").name, payload)
        elif name:
            fields[name] = payload.decode("utf-8", errors="replace").strip()
    return fields, file_part


def main() -> int:
    parser = argparse.ArgumentParser(description="Local faster-whisper STT server for LocalDesk AI")
    parser.add_argument(
        "--model",
        default=os.environ.get("LOCALDESK_STT_MODEL", "base.en"),
        help="Whisper model name (tiny.en, base.en, small.en, tiny, base, small; default: base.en)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5001, help="Port to listen on (default: 5001)")
    parser.add_argument("--device", default="cpu", help="Inference device: cpu or cuda (default: cpu)")
    parser.add_argument(
        "--compute-type",
        default="int8",
        help="Quantization type: int8, float16, or float32 (default: int8 for low RAM)",
    )
    parser.add_argument(
        "--download-root",
        default=str(Path(__file__).resolve().parent / "stt-models"),
        help="Directory to cache downloaded Whisper models (default: ./stt-models)",
    )
    args = parser.parse_args()

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except Exception as exc:
        print(f"Error importing faster_whisper: {exc}", file=sys.stderr)
        print("Run ./setup-stt.sh (Linux) or .\\setup-stt-windows.bat (Windows) first.", file=sys.stderr)
        return 1

    model_dir = Path(args.download_root).expanduser().resolve()
    model_dir.mkdir(parents=True, exist_ok=True)
    print(f"Loading faster-whisper '{args.model}' (device={args.device}, compute_type={args.compute_type})...")
    model = WhisperModel(
        args.model,
        device=args.device,
        compute_type=args.compute_type,
        download_root=str(model_dir),
    )
    infer_lock = threading.Lock()

    class WhisperHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *log_args: Any) -> None:
            pass

        def _send_json(self, status: int, obj: dict[str, Any]) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0].rstrip("/")
            if path in ("", "/health"):
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "model": args.model,
                        "device": args.device,
                        "compute_type": args.compute_type,
                    },
                )
                return
            if path in ("/v1/models", "/models"):
                self._send_json(200, {"data": [{"id": args.model, "object": "model"}]})
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0].rstrip("/")
            if path not in ("/v1/audio/transcriptions", "/audio/transcriptions"):
                self._send_json(404, {"error": "Not found"})
                return

            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 25 * 1024 * 1024:
                self._send_json(400, {"error": "Invalid audio upload size"})
                return

            ctype = self.headers.get("Content-Type", "")
            raw = self.rfile.read(length)
            fields, file_part = parse_multipart(ctype, raw)
            if not file_part or not file_part[1]:
                self._send_json(400, {"error": "Missing audio 'file' field"})
                return

            fname, audio_bytes = file_part
            suffix = Path(fname).suffix or ".wav"
            lang = fields.get("language") or None
            if lang and lang.lower() in ("auto", "detect"):
                lang = None

            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                tmp_path = Path(tf.name)
                tf.write(audio_bytes)

            try:
                with infer_lock:
                    segments, info = model.transcribe(
                        str(tmp_path),
                        language=lang,
                        beam_size=1,
                        vad_filter=True,
                    )
                    text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
                self._send_json(
                    200,
                    {
                        "text": text,
                        "language": getattr(info, "language", lang or ""),
                        "duration": round(float(getattr(info, "duration", 0.0)), 2),
                    },
                )
            except Exception as exc:
                self._send_json(500, {"error": f"Transcription failed: {exc}"})
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    server = ThreadingHTTPServer((args.host, args.port), WhisperHandler)
    print(f"Whisper STT server ready at http://{args.host}:{args.port}/v1 (model: {args.model})")
    print("In LocalDesk AI -> Settings -> Speech-to-Text, choose 'Whisper HTTP Server (Offline)'.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Whisper STT server...")
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
