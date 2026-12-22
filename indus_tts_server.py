#!/usr/bin/env python3
"""Lightweight local HTTP wrapper for Indus-Labs/indus-pocket-tts.

Loads the model once in memory (with --int8 by default) and serves the exact
same HTTP contract that LocalDesk AI's "Piper HTTP Server" TTS mode expects:
  - GET  /voices  -> {"inaya": {}}
  - POST /        -> JSON {"text": "..."} -> audio/wav bytes

Usage (run with the Python environment where torch + pocket-tts are installed):
  python indus_tts_server.py --model-dir "C:\\path\\to\\indus-pocket-tts"
  python indus_tts_server.py --model-dir /path/to/indus-pocket-tts --digits en
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


def main() -> int:
    parser = argparse.ArgumentParser(description="Local HTTP server for Indus-Labs/indus-pocket-tts")
    parser.add_argument(
        "--model-dir",
        default=os.environ.get("INDUS_TTS_DIR", "indus-pocket-tts"),
        help="Path to the indus-pocket-tts folder containing speak.py",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5000, help="Port to listen on (default: 5000)")
    parser.add_argument("--full-precision", action="store_true", help="Disable int8 quantization")
    parser.add_argument(
        "--digits",
        choices=("en", "hi"),
        default="en",
        help="How to read identifiers/OTPs/numbers (default: en for English)",
    )
    args = parser.parse_args()

    os.environ.setdefault("ID_DIGITS", args.digits)

    model_dir = Path(args.model_dir).expanduser().resolve()
    speak_py = model_dir / "speak.py"
    if not speak_py.is_file():
        print(f"Error: Could not find speak.py in {model_dir}", file=sys.stderr)
        print("Pass the correct folder with --model-dir <path-to-indus-pocket-tts>.", file=sys.stderr)
        return 1

    sys.path.insert(0, str(model_dir))
    try:
        from speak import load, synthesize  # type: ignore[import-not-found]
    except Exception as exc:
        print(f"Error importing speak.py from {model_dir}: {exc}", file=sys.stderr)
        print("Make sure you run this script with the Python env where torch & pocket-tts are installed.", file=sys.stderr)
        return 1

    use_int8 = not args.full_precision
    print(f"Loading Indus Pocket TTS from {model_dir} (int8={use_int8}, ID_DIGITS={os.environ['ID_DIGITS']})...")
    model, voice = load(int8=use_int8)
    synth_lock = threading.Lock()

    class IndusHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *log_args: Any) -> None:
            pass

        def do_GET(self) -> None:
            if self.path.rstrip("/") == "/voices":
                body = json.dumps({"inaya": {"name": "Inaya (Indus Pocket TTS)"}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 100_000:
                self.send_response(400)
                self.end_headers()
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                self.send_response(400)
                self.end_headers()
                return

            text = str(payload.get("text") or "").strip()
            if not text:
                self.send_response(400)
                self.end_headers()
                return

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                wav_path = Path(tf.name)
            try:
                with synth_lock:
                    synthesize(model, voice, text, str(wav_path))
                audio = wav_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(audio)))
                self.end_headers()
                self.wfile.write(audio)
            except Exception as exc:
                err = json.dumps({"error": str(exc)}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
            finally:
                try:
                    wav_path.unlink(missing_ok=True)
                except OSError:
                    pass

    server = ThreadingHTTPServer((args.host, args.port), IndusHandler)
    print(f"Indus Pocket TTS server ready at http://{args.host}:{args.port}")
    print("In LocalDesk AI -> Settings -> Voice / TTS, pick 'Piper HTTP Server' (port 5000) and click 'Test Voice'.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Indus Pocket TTS server...")
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
