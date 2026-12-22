#!/usr/bin/env python3
"""LocalDesk AI - Lightweight Linux Desktop AI Assistant (Offline + API Keys)."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser

from backend.config import HistoryDB, load_config
from backend.server import create_server


def main() -> int:
    parser = argparse.ArgumentParser(description="LocalDesk AI - Offline & API-Key AI Desktop Assistant")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on (default: 8765)")
    parser.add_argument("--open", action="store_true", help="Open the UI in your default browser")
    args = parser.parse_args()

    load_config()
    db = HistoryDB()
    server = create_server(host=args.host, port=args.port, db=db)
    url = f"http://{args.host}:{args.port}"

    print(f"LocalDesk AI running at {url}")
    print("Press Ctrl+C to stop.")

    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down LocalDesk AI...")
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
