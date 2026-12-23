#!/usr/bin/env python3
"""LocalDesk AI - Lightweight Linux Desktop AI Assistant (Offline + API Keys)."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import threading
import webbrowser

from backend.auth import AuthManager
from backend.config import HistoryDB, load_config
from backend.limits import DEFAULT_MAX_QUEUE_SIZE, DEFAULT_MAX_WORKERS
from backend.logs import get_log_path, log_event
from backend.server import create_server

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().strip("[]").lower()
    return normalized in _LOOPBACK_HOSTS


def _run_setup_password(auth_manager: AuthManager) -> int:
    if auth_manager.auth_path.exists():
        print(
            f"Error: Auth file already exists at {auth_manager.auth_path}. "
            "Use Settings / POST /api/auth/password to change it, or remove the file manually to reset.",
            file=sys.stderr,
        )
        return 1
    try:
        pw1 = getpass.getpass("Enter new LocalDesk AI password (min 8 characters): ")
        pw2 = getpass.getpass("Confirm password: ")
    except (EOFError, KeyboardInterrupt):
        print("\nPassword setup cancelled.", file=sys.stderr)
        return 1
    if pw1 != pw2:
        print("Error: Passwords do not match.", file=sys.stderr)
        return 1
    try:
        auth_manager.setup_password(pw1)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Password configured and saved to {auth_manager.auth_path} (mode 0600).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="LocalDesk AI - Offline & API-Key AI Desktop Assistant")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on (default: 8765)")
    parser.add_argument("--open", action="store_true", help="Open the UI in your default browser")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Explicitly allow binding to a non-loopback host (requires auth configured)",
    )
    parser.add_argument(
        "--setup-password",
        action="store_true",
        help="Interactively set the LocalDesk AI password hash in auth.json and exit",
    )
    parser.add_argument(
        "--service-user",
        default=None,
        help="Recommended dedicated non-root OS user for running as a service (informational note)",
    )
    args = parser.parse_args()

    cfg = load_config()
    auth_manager = AuthManager()

    if args.setup_password:
        return _run_setup_password(auth_manager)

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        suggested = args.service_user or "localdesk"
        print(
            f"Warning: Running as root is strongly discouraged. "
            f"Create and run under a dedicated non-privileged user (e.g. '{suggested}') with its own LOCALDESK_DATA_DIR.",
            file=sys.stderr,
        )
    elif args.service_user:
        print(
            f"Service-user note: Intended to run under dedicated non-root user '{args.service_user}' "
            "with minimal home/workspace permissions."
        )

    is_loopback = _is_loopback_host(args.host)
    allow_remote = bool(args.allow_remote or cfg.get("allow_remote_access", False))
    if not is_loopback:
        missing: list[str] = []
        if not auth_manager.is_configured():
            missing.append(
                "authentication is not configured (run `python3 localdesk.py --setup-password` "
                "or set the LOCALDESK_API_TOKEN environment variable)"
            )
        if not allow_remote:
            missing.append(
                "remote access is not enabled (pass `--allow-remote` or set "
                "`\"allow_remote_access\": true` in config.json)"
            )
        if missing:
            print(
                f"Refusing to bind LocalDesk AI to non-loopback host '{args.host}':\n"
                + "\n".join(f"  - {reason}" for reason in missing)
                + "\nFor remote access, also place LocalDesk AI behind an HTTPS reverse proxy "
                "(e.g. Caddy, Nginx, or Tailscale) and run under a dedicated non-root service user.",
                file=sys.stderr,
            )
            return 1

    limits_cfg = cfg.get("limits") if isinstance(cfg.get("limits"), dict) else {}
    max_workers = int(limits_cfg.get("max_workers", DEFAULT_MAX_WORKERS))
    max_queue_size = int(limits_cfg.get("max_queue_size", DEFAULT_MAX_QUEUE_SIZE))

    db = HistoryDB()
    server = create_server(
        host=args.host,
        port=args.port,
        db=db,
        auth_manager=auth_manager,
        max_workers=max_workers,
        max_queue_size=max_queue_size,
    )
    host_display = f"[{args.host}]" if ":" in args.host and not args.host.startswith("[") else args.host
    url = f"http://{host_display}:{server.server_address[1]}"

    log_event(
        "INFO",
        "app",
        f"LocalDesk AI started at {url}",
        {
            "python": sys.version.split()[0],
            "log_path": str(get_log_path()),
            "remote_mode": not is_loopback,
            "max_workers": max_workers,
            "max_queue_size": max_queue_size,
        },
    )
    print(f"LocalDesk AI running at {url}")
    print(f"Log file: {get_log_path()}")
    if is_loopback and auth_manager.is_setup_required():
        print(f"First-time setup: open {url}/login to set a password, or run `python3 localdesk.py --setup-password`.")
    if not is_loopback:
        print(
            "Remote mode enabled. Ensure traffic is protected with HTTPS (reverse proxy/VPN) "
            "and LocalDesk runs as a dedicated non-root user."
        )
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
