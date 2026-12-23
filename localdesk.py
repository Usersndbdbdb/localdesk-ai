#!/usr/bin/env python3
"""LocalDesk AI - Lightweight Linux Desktop AI Assistant (Offline + API Keys)."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser

from backend.config import HistoryDB, load_config
from backend.logs import get_log_path, log_event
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
    host_display = f"[{args.host}]" if ":" in args.host and not args.host.startswith("[") else args.host
    url = f"http://{host_display}:{server.server_address[1]}"

    log_event("INFO", "app", f"LocalDesk AI started at {url}", {"python": sys.version.split()[0], "log_path": str(get_log_path())})
    print(f"LocalDesk AI running at {url}")
    print(f"Log file: {get_log_path()}")
    print("Press Ctrl+C to stop.")

    if args.open:
        timer = threading.Timer(0.6, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down LocalDesk AI...")
        log_event("INFO", "app", "LocalDesk AI stopped by user.")
        server.shutdown()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
