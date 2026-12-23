"""Cross-platform desktop tools (Linux, Windows, macOS) for LocalDesk AI."""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import webbrowser
from pathlib import Path
from typing import Any

READ_ONLY_TOOLS = {"system_info", "list_dir", "read_file", "search_files", "list_tasks", "manage_task"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache"}
READ_FILE_MAX_BYTES = 2 * 1024 * 1024  # 2 MB cap
READ_FILE_MAX_CHARS = 12_000
SEARCH_MAX_CHARS = 6_000
SEARCH_MAX_MATCHES = 50
SEARCH_MAX_FILE_BYTES = 512_000
RUN_SHELL_MAX_CHARS = 6_000
RUN_SHELL_MAX_CAPTURE_BYTES = 256 * 1024
_MAX_SYMLINK_HOPS = 40

_SENSITIVE_DIRS = {".ssh", ".gnupg", ".aws"}
_SENSITIVE_LOCALDESK_FILENAMES = {
    "auth.json",
    "localdesk.log",
    "localdesk.log.1",
    "history.db",
    "history.db-wal",
    "history.db-shm",
    "history.db-journal",
}
_WIN_SENSITIVE_RE = re.compile(
    r"/windows/(?:system32/config|repair)/(?:sam|system|security)(?:$|\.|/)",
    re.IGNORECASE,
)

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "system_info",
            "description": "Get system information: OS, CPU cores, RAM usage, disk space, and workspace path.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories in a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Directory path (relative to workspace or absolute). Defaults to workspace.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of a text file (up to 12000 characters).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to read."},
                    "start_line": {"type": "integer", "description": "Optional 1-based start line."},
                    "end_line": {"type": "integer", "description": "Optional 1-based end line."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file with the given text content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to write."},
                    "content": {"type": "string", "description": "Full text content to write."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search for a text pattern or filename inside a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Text or regex pattern to search for."},
                    "path": {"type": "string", "description": "Directory to search in (defaults to workspace)."},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a shell command (bash on Linux/macOS, PowerShell on Windows) and return stdout, stderr, and exit code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute."},
                    "timeout": {"type": "integer", "description": "Timeout in seconds (default 30, max 120)."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Launch a desktop application/software, open a file or folder, or open a website URL in a detached window (non-blocking). Use this instead of run_shell whenever the user asks to open an app, software, folder, file, or website.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "App name (e.g. 'chrome', 'notepad', 'calculator', 'vscode', 'spotify', 'explorer', 'settings'), executable/file/folder path, or URL ('https://...').",
                    },
                    "args": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional arguments to pass to the application (e.g. a file path or URL).",
                    },
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_screen",
            "description": "Capture the user's screen or active window (or inspect an image file) and extract visible text with offline OCR. Use this when the user asks you to read, explain, inspect, or debug what is currently on their screen or in a screenshot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "enum": ["screen", "active_window", "image"],
                        "description": "What to read: 'screen' (primary monitor, default), 'active_window' (currently focused window), or 'image' (existing image file path).",
                    },
                    "image_path": {
                        "type": "string",
                        "description": "Path to a screenshot/image file (used only when target is 'image').",
                    },
                    "language": {
                        "type": "string",
                        "description": "Optional OCR language code (default 'en', or 'hi', 'auto').",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_tasks",
            "description": "List persistent tasks saved in SQLite (survives restarts), including status, plan, completed/pending steps, errors, retries, and required approvals.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "description": "Optional status filter.",
                        "enum": [
                            "pending",
                            "in_progress",
                            "waiting_approval",
                            "completed",
                            "partial",
                            "failed",
                            "blocked",
                            "cancelled",
                        ],
                    },
                    "limit": {"type": "integer", "description": "Max tasks to return (default 25)."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_task",
            "description": "Create, update, inspect, track errors/retries/approvals, or delete persistent tasks in SQLite.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Action to perform on a task.",
                        "enum": [
                            "create",
                            "get",
                            "update",
                            "add_completed_step",
                            "add_error",
                            "increment_retry",
                            "delete",
                        ],
                    },
                    "task_id": {"type": "string", "description": "Task ID (required except for create)."},
                    "objective": {"type": "string", "description": "Clear goal/objective of the task."},
                    "status": {
                        "type": "string",
                        "description": "Task status.",
                        "enum": [
                            "pending",
                            "in_progress",
                            "waiting_approval",
                            "completed",
                            "partial",
                            "failed",
                            "blocked",
                            "cancelled",
                        ],
                    },
                    "plan": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Ordered list of planned steps.",
                    },
                    "completed_steps": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Completed step descriptions.",
                    },
                    "pending_steps": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Remaining step descriptions.",
                    },
                    "errors": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Full list of error messages.",
                    },
                    "retries": {"type": "integer", "description": "Retry count."},
                    "required_approvals": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Actions awaiting user approval.",
                    },
                    "final_result": {"type": "string", "description": "Verified final outcome summary."},
                    "step": {"type": "string", "description": "Single completed step (for add_completed_step)."},
                    "error": {"type": "string", "description": "Single error string (for add_error)."},
                },
                "required": ["action"],
            },
        },
    },
]


def get_allowed_roots(workspace_dir: str, allowed_dirs: list[str] | None = None) -> list[Path]:
    """Return canonical allowed root directories (workspace_dir plus valid allowed_dirs)."""
    ws_raw = Path(workspace_dir or ".").expanduser()
    ws_root = Path(os.path.realpath(str(ws_raw)))
    roots: list[Path] = [ws_root]
    seen: set[str] = {str(ws_root)}

    if allowed_dirs:
        for entry in allowed_dirs:
            if not isinstance(entry, str):
                continue
            cleaned = entry.strip()
            if not cleaned or "\x00" in cleaned:
                continue
            try:
                cand = Path(cleaned).expanduser()
                if not cand.is_absolute():
                    cand = ws_root / cand
                cand_real = Path(os.path.realpath(str(cand)))
                if cand_real.is_dir() and str(cand_real) not in seen:
                    seen.add(str(cand_real))
                    roots.append(cand_real)
            except OSError:
                continue
    return roots


def _raw_allowed_root_pairs(workspace_dir: str, allowed_dirs: list[str] | None = None) -> list[tuple[Path, Path]]:
    """Map lexical abspath roots and realpath roots so OS ancestor symlinks (e.g. /var -> /private/var) work."""
    pairs: list[tuple[Path, Path]] = []
    seen: set[tuple[str, str]] = set()
    ws_exp = Path(os.path.abspath(os.path.expanduser(workspace_dir or ".")))
    ws_real = Path(os.path.realpath(str(ws_exp)))
    for raw, real in ((ws_exp, ws_real), (ws_real, ws_real)):
        key = (str(raw), str(real))
        if key not in seen:
            seen.add(key)
            pairs.append((raw, real))

    if allowed_dirs:
        for entry in allowed_dirs:
            if not isinstance(entry, str):
                continue
            cleaned = entry.strip()
            if not cleaned or "\x00" in cleaned:
                continue
            try:
                exp = Path(cleaned).expanduser()
                abs_p = Path(os.path.abspath(str(exp if exp.is_absolute() else (ws_real / exp))))
                real_p = Path(os.path.realpath(str(abs_p)))
                if not real_p.is_dir():
                    continue
                for raw, real in ((abs_p, real_p), (real_p, real_p)):
                    key = (str(raw), str(real))
                    if key not in seen:
                        seen.add(key)
                        pairs.append((raw, real))
            except OSError:
                continue
    # Match longest prefix first
    pairs.sort(key=lambda item: len(str(item[0])), reverse=True)
    return pairs


def _is_within_roots(target: Path, allowed_roots: list[Path]) -> bool:
    for root in allowed_roots:
        try:
            if target.is_relative_to(root):
                return True
        except ValueError:
            continue
    return False


def _is_sensitive_path(target: Path) -> bool:
    """Return True if target points to a sensitive LocalDesk, credential, or OS secret path."""
    norm_lower = str(target).replace("\\", "/").lower()
    name_lower = target.name.lower()
    parts_lower = {p.lower() for p in target.parts}

    # Sensitive directories (.ssh, .gnupg, .aws)
    if parts_lower & _SENSITIVE_DIRS:
        return True

    # .env and .env.* files
    if name_lower == ".env" or name_lower.startswith(".env."):
        return True

    # LocalDesk sensitive filenames anywhere
    if name_lower in _SENSITIVE_LOCALDESK_FILENAMES:
        return True

    # LocalDesk config.json and exact configured data files
    try:
        from backend.config import get_config_path, get_data_dir, get_db_path

        data_dir = Path(os.path.realpath(str(get_data_dir())))
        cfg_real = Path(os.path.realpath(str(get_config_path())))
        db_real = Path(os.path.realpath(str(get_db_path())))
        target_real = Path(os.path.realpath(str(target)))
        if target_real == cfg_real:
            return True
        for suffix in ("", "-wal", "-shm", "-journal"):
            if str(target_real) == f"{db_real}{suffix}":
                return True
        for log_name in ("localdesk.log", "localdesk.log.1", "auth.json", "config.json"):
            if target_real == data_dir / log_name:
                return True
    except Exception:
        pass

    if name_lower == "config.json" and ("localdesk-ai" in norm_lower or "localdesk" in target.parent.name.lower()):
        return True

    # POSIX shadow / sudoers
    if norm_lower in ("/etc/shadow", "/etc/shadow-", "/etc/gshadow", "/etc/gshadow-", "/etc/sudoers"):
        return True
    if norm_lower in ("/private/etc/shadow", "/private/etc/sudoers"):
        return True
    if norm_lower.startswith("/etc/sudoers.d/") or norm_lower.startswith("/private/etc/sudoers.d/"):
        return True

    # Windows SAM / SYSTEM / SECURITY registry hives
    if _WIN_SENSITIVE_RE.search(norm_lower):
        return True

    return False


def _walk_and_validate_symlinks(
    start_root: Path,
    rel_parts: list[str],
    allowed_roots: list[Path],
    max_hops: int = _MAX_SYMLINK_HOPS,
) -> Path:
    """Resolve path components starting at start_root, rejecting symlink escapes and loops."""
    current = start_root
    pending = list(rel_parts)
    hops = 0

    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            current = current.parent
            continue
        nxt = current / part
        try:
            is_link = os.path.islink(nxt)
        except OSError as exc:
            raise PermissionError(f"Access denied: cannot inspect path ({exc}).") from exc

        if is_link:
            hops += 1
            if hops > max_hops:
                raise PermissionError("Access denied: symlink loop detected.")
            try:
                link_raw = os.readlink(nxt)
            except OSError as exc:
                raise PermissionError(f"Access denied: cannot read symlink ({exc}).") from exc
            if "\x00" in link_raw:
                raise PermissionError("Access denied: symlink target contains NUL byte.")
            try:
                link_resolved = Path(os.path.realpath(str(nxt)))
            except (RuntimeError, OSError) as exc:
                raise PermissionError(f"Access denied: invalid symlink or loop ({exc}).") from exc
            if not _is_within_roots(link_resolved, allowed_roots):
                raise PermissionError("Access denied: symlink target escapes allowed directories.")
            link_path = Path(link_raw)
            if link_path.is_absolute():
                current = Path(link_path.anchor) if link_path.anchor else Path("/")
                new_parts = list(link_path.parts[1:] if link_path.anchor else link_path.parts)
            else:
                new_parts = list(link_path.parts)
            pending = new_parts + pending
            continue

        current = nxt

    return current


def resolve_allowed_path(
    raw_path: str | None,
    workspace_dir: str,
    allowed_dirs: list[str] | None = None,
    must_exist: bool = False,
) -> Path:
    """Validate and canonically resolve a path within allowed_roots, blocking traversal, escaping symlinks, loops, and sensitive paths."""
    allowed_roots = get_allowed_roots(workspace_dir, allowed_dirs)
    ws_root = allowed_roots[0]

    if raw_path is None or str(raw_path).strip() == "":
        if _is_sensitive_path(ws_root):
            raise PermissionError("Access denied: workspace points to a sensitive path.")
        if must_exist and not ws_root.exists():
            raise FileNotFoundError(f"Path does not exist: {ws_root}")
        return ws_root

    raw_str = str(raw_path)
    if "\x00" in raw_str:
        raise PermissionError("Invalid path: contains NUL byte.")

    try:
        expanded = Path(raw_str).expanduser()
        if not expanded.is_absolute():
            logical_candidate = ws_root / expanded
            current = _walk_and_validate_symlinks(ws_root, list(expanded.parts), allowed_roots)
        else:
            logical_candidate = expanded
            matched_pair: tuple[Path, Path] | None = None
            for raw_base, real_base in _raw_allowed_root_pairs(workspace_dir, allowed_dirs):
                try:
                    if expanded.is_relative_to(raw_base):
                        matched_pair = (raw_base, real_base)
                        break
                except ValueError:
                    continue
            if matched_pair is not None:
                raw_base, real_base = matched_pair
                rel = expanded.relative_to(raw_base)
                current = _walk_and_validate_symlinks(real_base, list(rel.parts), allowed_roots)
            else:
                anchor = Path(expanded.anchor) if expanded.anchor else Path("/")
                rem = list(expanded.parts[1:] if expanded.anchor else expanded.parts)
                current = _walk_and_validate_symlinks(anchor, rem, allowed_roots)

        # Final canonical resolution via both realpath and Path.resolve(strict=False)
        target = Path(os.path.realpath(str(current))).resolve(strict=False)
    except PermissionError:
        raise
    except (RuntimeError, OSError, ValueError) as exc:
        raise PermissionError(f"Access denied: invalid path or symlink loop ({exc}).") from exc

    if not _is_within_roots(target, allowed_roots):
        raise PermissionError(f"Access denied: '{raw_str.strip()}' is outside allowed directories.")

    if _is_sensitive_path(target) or _is_sensitive_path(logical_candidate):
        raise PermissionError(f"Access denied: '{target.name}' is a protected sensitive path.")

    if must_exist and not target.exists():
        raise FileNotFoundError(f"Path does not exist: {target}")

    return target


def _resolve_path(raw_path: str | None, workspace_dir: str, allowed_dirs: list[str] | None = None) -> Path:
    return resolve_allowed_path(raw_path, workspace_dir, allowed_dirs=allowed_dirs)


_PRIVILEGED_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(sudo|su|doas|pkexec|runas|gsudo)\b", re.IGNORECASE), "uses privilege escalation"),
    (
        re.compile(r"\b(chmod|chown)\b[^\n;|&]*\s(-[a-zA-Z]*[rR]|--recursive)\b", re.IGNORECASE),
        "recursively modifies permissions or ownership",
    ),
    (
        re.compile(
            r"\b(chmod|chown)\b[^\n;|&]*\s(/etc|/usr|/bin|/sbin|/lib|/lib64|/boot|/dev|/proc|/sys|/root|/var|/opt|/System|/Library|C:\\Windows|/(?:\s|$))",
            re.IGNORECASE,
        ),
        "modifies permissions or ownership on system paths",
    ),
    (
        re.compile(
            r"\brm\b[^\n;|&]*(?:\s+-[a-zA-Z]*r[a-zA-Z]*|\s+--recursive)[^\n;|&]*\s+(?:/|/\*|~|\$HOME|\*|\.|[A-Za-z]:\\|/(?:etc|usr|bin|sbin|boot|lib|lib64|var|opt|root|home|System|Library)(?:/\S*)?)(?:\s|$)",
            re.IGNORECASE,
        ),
        "destructive recursive delete",
    ),
    (
        re.compile(
            r"\bRemove-Item\b(?=[^\n;|&]*-Recurse\b)[^\n;|&]*\s+(?:[A-Za-z]:\\|/|~|\$env:USERPROFILE|\*|\.)(?:\s|$)",
            re.IGNORECASE,
        ),
        "destructive recursive delete",
    ),
    (
        re.compile(r"\b(rmdir|rd)\b[^\n;|&]*(?:/s|/q)[^\n;|&]*\s+[A-Za-z]:\\(?:\s|$)", re.IGNORECASE),
        "destructive recursive directory wipe",
    ),
    (
        re.compile(
            r"\b(mkfs(?:\.\w+)?|mke2fs|wipefs|shred|fdisk|sfdisk|parted|gdisk|diskpart|format-volume|clear-disk|initialize-disk|bcdedit)\b",
            re.IGNORECASE,
        ),
        "disk, partition, or boot modification",
    ),
    (re.compile(r"\bdd\b[^\n;|&]*\bif=", re.IGNORECASE), "raw disk/block write via dd"),
    (re.compile(r"\bformat\s+[a-zA-Z]:", re.IGNORECASE), "formats a disk volume"),
    (
        re.compile(r"\breg(?:\.exe)?\s+(add|delete|import|restore|unload)\b", re.IGNORECASE),
        "modifies Windows registry",
    ),
    (
        re.compile(r"\b(set-itemproperty|new-itemproperty|remove-itemproperty)\b[^\n;|&]*(hklm:|hkcu:|registry::)", re.IGNORECASE),
        "modifies Windows registry",
    ),
    (
        re.compile(r"\bnet(?:\.exe)?\s+(user|localgroup|group|share|stop|start)\b", re.IGNORECASE),
        "modifies accounts, groups, shares, or services",
    ),
    (re.compile(r"\b(icacls|takeown)(?:\.exe)?\b", re.IGNORECASE), "modifies Windows ACLs or file ownership"),
    (re.compile(r"\bset-executionpolicy\b", re.IGNORECASE), "changes PowerShell execution policy"),
    (
        re.compile(r"\b(systemctl|service)\s+(stop|disable|mask|restart|reload|enable|start)\b", re.IGNORECASE),
        "controls system services",
    ),
    (
        re.compile(r"\bsc(?:\.exe)?\s+(stop|delete|config|create|start)\b", re.IGNORECASE),
        "controls Windows services",
    ),
    (re.compile(r"\b(stop-service|disable-service|set-service)\b", re.IGNORECASE), "controls Windows services"),
    (
        re.compile(
            r"\b(apt|apt-get|yum|dnf|pacman|zypper|apk|brew|winget|choco|scoop)\s+(install|remove|purge|uninstall|upgrade|dist-upgrade|autoremove|update)\b",
            re.IGNORECASE,
        ),
        "installs, removes, or upgrades system packages",
    ),
    (re.compile(r"\bpacman\b[^\n;|&]*\s-[SRU]", re.IGNORECASE), "modifies packages via pacman"),
    (
        re.compile(r"\b(pip|pip3|python3?\s+-m\s+pip)\s+(install|uninstall)\b", re.IGNORECASE),
        "installs or uninstalls Python packages",
    ),
    (re.compile(r"\bnpm\s+(install|i|uninstall)\b[^\n;|&]*(-g|--global)\b", re.IGNORECASE), "modifies global npm packages"),
    (
        re.compile(
            r"\b(curl|wget|iwr|invoke-webrequest|irm|invoke-restmethod)\b[^\n]*\|\s*(sudo\s+)?(sh|bash|zsh|dash|fish|python|python3|perl|ruby|node|powershell|pwsh|cmd|iex|invoke-expression)\b",
            re.IGNORECASE,
        ),
        "downloads and pipes remote code into a shell or interpreter",
    ),
    (re.compile(r"\b(invoke-expression|iex)\b", re.IGNORECASE), "dynamic code execution via Invoke-Expression/iex"),
    (
        re.compile(r"\b(powershell|pwsh)(?:\.exe)?\b[^\n]*\s-(enc|encodedcommand)\b", re.IGNORECASE),
        "encoded PowerShell execution",
    ),
    (re.compile(r"\b(ssh|scp|sftp)\b", re.IGNORECASE), "remote shell or file transfer"),
    (
        re.compile(r"\b(nc|ncat|netcat|socat)\b[^\n]*(-e|-c|exec:|/bin/(?:ba)?sh|cmd\.exe|powershell)", re.IGNORECASE),
        "reverse-shell or remote-exec network pattern",
    ),
    (re.compile(r"/dev/(?:tcp|udp)/", re.IGNORECASE), "shell network socket redirection"),
    (re.compile(r"\bmkfifo\b[^\n]*\b(nc|ncat|netcat|sh|bash)\b", re.IGNORECASE), "reverse-shell FIFO pattern"),
    (
        re.compile(r"\b(shutdown|reboot|poweroff|halt|init\s+[06]|restart-computer|stop-computer)\b", re.IGNORECASE),
        "shuts down or reboots the host",
    ),
]

_SAFE_COMMANDS = {
    "ls",
    "dir",
    "pwd",
    "whoami",
    "id",
    "hostname",
    "date",
    "uptime",
    "uname",
    "arch",
    "df",
    "du",
    "free",
    "ps",
    "nproc",
    "lscpu",
    "lsblk",
    "sw_vers",
    "systeminfo",
    "ver",
    "ipconfig",
    "ifconfig",
    "echo",
    "head",
    "tail",
    "wc",
    "grep",
    "get-location",
    "get-date",
    "get-process",
    "get-computerinfo",
    "get-uptime",
    "get-volume",
    "get-psdrive",
}
_SAFE_GIT_SUBCOMMANDS = {"status", "log", "diff"}
_UNSAFE_GIT_FLAGS = ("--output", "--ext-diff", "--exec", "--open-files-in-pager", "--paginate", "--textconv")


def _split_shell_segments(command: str) -> list[str] | None:
    """Split a command on ;, &&, ||, &, and | outside quotes. Returns None on unbalanced quotes or trailing &."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escape = False
    i = 0
    n = len(command)

    while i < n:
        ch = command[i]
        if escape:
            buf.append(ch)
            escape = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            buf.append(ch)
            escape = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue

        if not in_single and not in_double:
            if ch == ";":
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 1
                continue
            if ch == "&":
                if i + 1 < n and command[i + 1] == "&":
                    seg = "".join(buf).strip()
                    if not seg:
                        return None
                    segments.append(seg)
                    buf = []
                    i += 2
                    continue
                # Single '&' backgrounds or chains — require non-empty rhs and flag below
                seg = "".join(buf).strip()
                if not seg:
                    return None
                segments.append(seg)
                buf = []
                i += 1
                if not command[i:].strip():
                    return None
                continue
            if ch == "|":
                step = 2 if (i + 1 < n and command[i + 1] == "|") else 1
                seg = "".join(buf).strip()
                if not seg:
                    return None
                segments.append(seg)
                buf = []
                i += step
                if not command[i:].strip():
                    return None
                continue

        buf.append(ch)
        i += 1

    if in_single or in_double:
        return None
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _is_safe_segment(segment: str) -> tuple[bool, str]:
    """Return (is_safe, reason) for one command segment with no redirection or substitution."""
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        return False, "Unbalanced quotes or complex shell syntax."
    if not tokens:
        return False, "Empty command segment."

    # Reject inline env assignments (e.g. FOO=bar ls)
    if "=" in tokens[0] and not tokens[0].startswith(("http://", "https://")):
        return False, f"Sets environment variables ({tokens[0]})."

    raw_cmd = tokens[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    cmd = raw_cmd[:-4] if raw_cmd.endswith(".exe") else raw_cmd
    args = tokens[1:]

    # Block environment dumping via PowerShell providers (e.g. dir env:)
    if any(a.lower().startswith("env:") for a in args):
        return False, "Accesses environment variables via Env:."

    if cmd == "git":
        if not args or args[0].lower() not in _SAFE_GIT_SUBCOMMANDS:
            sub = args[0] if args else "(none)"
            return False, f"Runs git subcommand '{sub}'."
        for arg in args[1:]:
            if arg.lower().startswith(_UNSAFE_GIT_FLAGS):
                return False, f"Uses git flag '{arg}'."
        return True, "Read-only git inspection."

    if cmd in _SAFE_COMMANDS:
        return True, f"Read-only command ({cmd})."

    return False, f"Command '{cmd}' is not on the read-only safe list."


def classify_shell_command(command: str) -> dict[str, Any]:
    """Classify a shell command into 'safe', 'restricted', or 'privileged' with a concise reason."""
    cmd = str(command or "").strip()
    if not cmd:
        return {"tier": "restricted", "reason": "Empty command."}
    if "\x00" in cmd:
        return {"tier": "privileged", "reason": "Contains NUL byte control character."}

    for pat, reason in _PRIVILEGED_PATTERNS:
        if pat.search(cmd):
            return {"tier": "privileged", "reason": f"Privileged command: {reason}."}

    # Safe commands must never contain newlines, redirection, or command/process substitution.
    if "\n" in cmd or "\r" in cmd:
        return {"tier": "restricted", "reason": "Multi-line shell script."}
    if ">" in cmd:
        return {"tier": "restricted", "reason": "Uses output redirection (>)."}
    if "$(" in cmd or "`" in cmd or "<(" in cmd or ">(" in cmd:
        return {"tier": "restricted", "reason": "Uses command or process substitution."}

    segments = _split_shell_segments(cmd)
    if not segments:
        return {"tier": "restricted", "reason": "Complex shell chaining or unbalanced quotes."}

    for seg in segments:
        ok, reason = _is_safe_segment(seg)
        if not ok:
            return {"tier": "restricted", "reason": reason}

    return {"tier": "safe", "reason": "Strictly read-only inspection command."}


def _is_sensitive_env_key(key: str) -> bool:
    upper = key.upper()
    if upper in ("LOCALDESK_API_TOKEN", "GOOGLE_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        return True
    if upper.startswith(("OPENAI_", "ANTHROPIC_", "GEMINI_", "LOCALDESK_")):
        return True
    if upper.endswith(("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD", "_PASS", "_PRIVATE_KEY")):
        return True
    return False


def _build_restricted_shell_env() -> dict[str, str]:
    """Return a minimal, secret-scrubbed environment for run_shell subprocesses."""
    if platform.system() == "Windows":
        allowed_keys = (
            "PATH",
            "HOME",
            "USERPROFILE",
            "HOMEDRIVE",
            "HOMEPATH",
            "LANG",
            "TEMP",
            "TMP",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "NUMBER_OF_PROCESSORS",
            "OS",
            "PROCESSOR_ARCHITECTURE",
            "APPDATA",
            "LOCALAPPDATA",
            "PROGRAMDATA",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
        )
    else:
        allowed_keys = (
            "PATH",
            "HOME",
            "LANG",
            "LC_ALL",
            "LC_CTYPE",
            "TERM",
            "USER",
            "LOGNAME",
            "SHELL",
            "TMPDIR",
            "TMP",
            "TEMP",
        )

    env: dict[str, str] = {}
    for key in allowed_keys:
        if _is_sensitive_env_key(key):
            continue
        val = os.environ.get(key)
        if val is not None:
            env[key] = val

    env.setdefault("PATH", os.defpath)
    env.setdefault("HOME", str(Path.home()))
    env.setdefault("LANG", "C.UTF-8")
    tmp_dir = env.get("TMP") or env.get("TMPDIR") or tempfile.gettempdir()
    env.setdefault("TMP", tmp_dir)
    if platform.system() != "Windows":
        env.setdefault("TMPDIR", tmp_dir)
    return env


def _drain_stream_bounded(stream: Any, buf: bytearray, max_bytes: int, truncated_flag: list[bool]) -> None:
    try:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            remaining = max_bytes - len(buf)
            if remaining > 0:
                buf.extend(chunk[:remaining])
            if len(chunk) > remaining:
                truncated_flag[0] = True
    except OSError:
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _run_bounded_shell(
    argv: list[str],
    cwd: str,
    env: dict[str, str],
    timeout: int,
    max_capture_bytes: int = RUN_SHELL_MAX_CAPTURE_BYTES,
) -> tuple[int, str, str, bool]:
    """Run a subprocess with bounded stdout/stderr buffering and clean process-group kill on timeout."""
    kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "shell": False,
    }
    is_win = platform.system() == "Windows"
    if not is_win:
        kwargs["start_new_session"] = True
    else:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    proc = subprocess.Popen(argv, **kwargs)
    out_buf = bytearray()
    err_buf = bytearray()
    out_trunc = [False]
    err_trunc = [False]
    t_out = threading.Thread(
        target=_drain_stream_bounded,
        args=(proc.stdout, out_buf, max_capture_bytes, out_trunc),
        daemon=True,
    )
    t_err = threading.Thread(
        target=_drain_stream_bounded,
        args=(proc.stderr, err_buf, max_capture_bytes, err_trunc),
        daemon=True,
    )
    t_out.start()
    t_err.start()

    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if not is_win and hasattr(os, "killpg"):
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        proc.wait(timeout=5)
        t_out.join(timeout=2)
        t_err.join(timeout=2)
        raise

    t_out.join(timeout=2)
    t_err.join(timeout=2)
    stdout = out_buf.decode("utf-8", errors="replace")
    stderr = err_buf.decode("utf-8", errors="replace")
    return rc, stdout, stderr, (out_trunc[0] or err_trunc[0])


def _get_mem_info() -> dict[str, str]:
    info: dict[str, str] = {}
    system = platform.system()

    if system == "Windows":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat_obj = MEMORYSTATUSEX()
            stat_obj.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat_obj)):  # type: ignore[attr-defined]
                info["MemTotal"] = f"{stat_obj.ullTotalPhys / (1024**3):.2f} GB"
                info["MemAvailable"] = f"{stat_obj.ullAvailPhys / (1024**3):.2f} GB"
        except Exception:
            pass
        return info

    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith(("MemTotal:", "MemAvailable:")):
                    k, v = line.split(":", 1)
                    kb = int(v.strip().split()[0])
                    info[k] = f"{kb / (1024 * 1024):.2f} GB"
    except OSError:
        pass
    return info


def is_read_only_tool(name: str) -> bool:
    return name in READ_ONLY_TOOLS


def _shell_command_argv(cmd: str) -> list[str]:
    if platform.system() == "Windows":
        pwsh = shutil.which("pwsh") or shutil.which("powershell")
        if pwsh:
            return [pwsh, "-NoProfile", "-NonInteractive", "-Command", cmd]
        return ["cmd", "/c", cmd]
    # Use -c (non-login) so shell profiles do not re-inject scrubbed secret env vars.
    return ["bash", "-c", cmd]


def _format_task(t: dict[str, Any]) -> str:
    lines = [
        f"ID: {t['id']} | Status: {t['status']} | Retries: {t['retries']}",
        f"Objective: {t['objective']}",
    ]
    if t.get("plan"):
        lines.append("Plan: " + " | ".join(t["plan"]))
    if t.get("completed_steps"):
        lines.append("Completed: " + " | ".join(t["completed_steps"]))
    if t.get("pending_steps"):
        lines.append("Pending: " + " | ".join(t["pending_steps"]))
    if t.get("required_approvals"):
        lines.append("Required approvals: " + " | ".join(t["required_approvals"]))
    if t.get("errors"):
        lines.append("Errors: " + " | ".join(t["errors"]))
    if t.get("final_result"):
        lines.append(f"Final result: {t['final_result']}")
    return "\n".join(lines)


_SAFE_URI_RE = re.compile(
    r"^(https?|mailto|ms-settings|ms-screenclip|ms-photos|ms-clock|whatsapp|calculator):",
    re.IGNORECASE,
)

_WINDOWS_APP_ALIASES: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "calculator": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "windows terminal": ["wt.exe", "powershell.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "task manager": ["taskmgr.exe"],
    "taskmgr": ["taskmgr.exe"],
    "control panel": ["control.exe"],
    "settings": ["ms-settings:"],
    "windows settings": ["ms-settings:"],
    "snipping tool": ["SnippingTool.exe", "ms-screenclip:"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "brave": ["brave.exe"],
    "vscode": ["Code.exe", "code.cmd"],
    "vs code": ["Code.exe", "code.cmd"],
    "visual studio code": ["Code.exe", "code.cmd"],
    "code": ["Code.exe", "code.cmd"],
    "vlc": ["vlc.exe"],
    "discord": ["Discord.exe"],
    "spotify": ["Spotify.exe"],
    "telegram": ["Telegram.exe"],
    "whatsapp": ["whatsapp:"],
    "word": ["winword.exe"],
    "excel": ["excel.exe"],
    "powerpoint": ["powerpnt.exe"],
    "obs": ["obs64.exe"],
    "obs studio": ["obs64.exe"],
}

_POSIX_APP_ALIASES: dict[str, list[str]] = {
    "chrome": ["google-chrome", "chromium", "chromium-browser"],
    "google chrome": ["google-chrome", "chromium", "chromium-browser"],
    "firefox": ["firefox"],
    "brave": ["brave-browser", "brave"],
    "edge": ["microsoft-edge"],
    "vscode": ["code"],
    "vs code": ["code"],
    "visual studio code": ["code"],
    "code": ["code"],
    "calculator": ["gnome-calculator", "kcalc", "galculator", "xcalc"],
    "calc": ["gnome-calculator", "kcalc", "galculator", "xcalc"],
    "terminal": ["x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "alacritty", "kitty"],
    "files": ["nautilus", "dolphin", "thunar", "nemo", "xdg-open"],
    "explorer": ["nautilus", "dolphin", "thunar", "nemo", "xdg-open"],
    "vlc": ["vlc"],
    "spotify": ["spotify"],
    "discord": ["discord"],
    "telegram": ["telegram-desktop", "Telegram"],
    "notepad": ["gedit", "kate", "mousepad", "xed", "nano"],
    "settings": ["gnome-control-center", "systemsettings"],
}


def _spawn_detached(argv: list[str], cwd: str | None = None) -> None:
    kwargs: dict[str, Any] = {
        "shell": False,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "cwd": cwd if cwd and os.path.isdir(cwd) else None,
    }
    if platform.system() == "Windows":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        kwargs["creationflags"] = flags
        kwargs["close_fds"] = True
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(argv, **kwargs)


def _win_find_app_path_registry(exe_name: str) -> str | None:
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return None
    name = exe_name if exe_name.lower().endswith(".exe") else f"{exe_name}.exe"
    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "")
                if val and os.path.isfile(str(val).strip('"')):
                    return str(val).strip('"')
        except OSError:
            continue
    return None


def _win_find_start_menu_shortcuts(query: str) -> tuple[Path | None, list[str]]:
    q = query.strip().lower()
    dirs = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs",
    ]
    exact: list[Path] = []
    partial: list[Path] = []
    for base in dirs:
        if not base.is_dir():
            continue
        try:
            for lnk in base.rglob("*.lnk"):
                stem = lnk.stem.lower()
                if "uninstall" in stem:
                    continue
                if stem == q:
                    exact.append(lnk)
                elif q in stem:
                    partial.append(lnk)
        except OSError:
            continue
    if exact:
        return exact[0], []
    if partial:
        partial.sort(key=lambda p: len(p.stem))
        return partial[0], [p.stem for p in partial[:5]]
    return None, []


def _win_find_uwp_app_id(query: str) -> str | None:
    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if not pwsh:
        return None
    env = dict(os.environ)
    env["LOCALDESK_APP_QUERY"] = query.strip().lower()
    ps_script = (
        "$q = $env:LOCALDESK_APP_QUERY; "
        "$apps = Get-StartApps | Where-Object { $_.Name -and $_.AppID }; "
        "$m = $apps | Where-Object { $_.Name.ToLower() -eq $q } | Select-Object -First 1; "
        "if (-not $m) { $m = $apps | Where-Object { $_.Name.ToLower().Contains($q) } | Select-Object -First 1 }; "
        "if ($m) { Write-Output $m.AppID }"
    )
    try:
        proc = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-Command", ps_script],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
        app_id = (proc.stdout or "").strip().splitlines()
        return app_id[0].strip() if proc.returncode == 0 and app_id else None
    except Exception:
        return None


def _open_app(
    target: str,
    app_args: list[str],
    workspace_dir: str,
    allowed_dirs: list[str] | None = None,
) -> str:
    clean = str(target or "").strip()
    if not clean:
        return "Error: target is required."
    if any(ch in clean for ch in ("\x00", "\r", "\n")):
        return "Error: target contains invalid control characters."
    safe_args = [a for a in app_args[:20] if not any(ch in a for ch in ("\x00", "\r", "\n"))]

    system = platform.system()
    cwd = workspace_dir if os.path.isdir(workspace_dir) else str(Path.home())

    # 1. Safe URI schemes (web URLs, Windows ms-settings:, etc.)
    if _SAFE_URI_RE.match(clean):
        if system == "Windows" and hasattr(os, "startfile"):
            os.startfile(clean)  # type: ignore[attr-defined]
        else:
            webbrowser.open(clean)
        return f"Opened: {clean}"

    # Reject unsafe URI schemes like javascript: or file:
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]{1,}:", clean) and not (len(clean) >= 2 and clean[1] == ":"):
        return f"Error: Unsupported URI scheme in '{clean}'. Use http://, https://, an app name, or a file/folder path."

    key = clean.lower()
    alias_map = _WINDOWS_APP_ALIASES if system == "Windows" else _POSIX_APP_ALIASES
    looks_like_path = (
        any(sep in clean for sep in ("/", "\\"))
        or clean.startswith(("~", "."))
        or (len(clean) >= 2 and clean[1] == ":")
    )

    # 2. Direct existing file, folder, or executable path (don't let bare workspace entries shadow known app aliases)
    if looks_like_path or key not in alias_map:
        candidate_path = Path(clean).expanduser()
        if not candidate_path.is_absolute():
            ws_candidate = Path(workspace_dir).expanduser() / candidate_path
            if ws_candidate.exists() or os.path.islink(ws_candidate):
                candidate_path = ws_candidate
        if candidate_path.exists() or os.path.islink(candidate_path):
            try:
                resolved = resolve_allowed_path(clean, workspace_dir, allowed_dirs=allowed_dirs)
            except PermissionError as exc:
                return f"Error: {exc}"
            if system == "Windows" and hasattr(os, "startfile"):
                if safe_args and resolved.suffix.lower() in (".exe", ".com"):
                    _spawn_detached([str(resolved), *safe_args], cwd=cwd)
                else:
                    os.startfile(str(resolved))  # type: ignore[attr-defined]
            else:
                if (
                    resolved.is_file()
                    and os.access(resolved, os.X_OK)
                    and resolved.suffix.lower() not in (".txt", ".md", ".pdf", ".png", ".jpg")
                ):
                    _spawn_detached([str(resolved), *safe_args], cwd=cwd)
                else:
                    opener = shutil.which("open") if system == "Darwin" else shutil.which("xdg-open")
                    if not opener:
                        return f"Error: No system opener found (xdg-open/open) for '{resolved}'."
                    _spawn_detached([opener, str(resolved)], cwd=cwd)
            return f"Opened: {resolved}"

    if system == "Windows" and hasattr(os, "startfile"):
        candidates = _WINDOWS_APP_ALIASES.get(key, [clean])
        for cand in candidates:
            if _SAFE_URI_RE.match(cand):
                try:
                    os.startfile(cand)  # type: ignore[attr-defined]
                    return f"Launched: {clean} ({cand})"
                except OSError:
                    continue
            found = shutil.which(cand) or _win_find_app_path_registry(cand)
            if found:
                if safe_args and Path(found).suffix.lower() in (".exe", ".com"):
                    _spawn_detached([found, *safe_args], cwd=cwd)
                else:
                    os.startfile(found)  # type: ignore[attr-defined]
                return f"Launched: {clean} ({found})"

        lnk, _matches = _win_find_start_menu_shortcuts(clean)
        if lnk:
            os.startfile(str(lnk))  # type: ignore[attr-defined]
            return f"Launched: {lnk.stem} ({lnk})"

        app_id = _win_find_uwp_app_id(clean)
        if app_id:
            os.startfile(f"shell:AppsFolder\\{app_id}")  # type: ignore[attr-defined]
            return f"Launched Store app: {clean} ({app_id})"

        return (
            f"Error: Could not find application '{clean}' on Windows. "
            "Try the exact Start Menu name or full .exe path."
        )

    # Linux / macOS
    if system == "Darwin":
        if safe_args:
            _spawn_detached(["open", "-a", clean, *safe_args], cwd=cwd)
        else:
            _spawn_detached(["open", "-a", clean], cwd=cwd)
        return f"Launched: {clean}"

    candidates = _POSIX_APP_ALIASES.get(key, [clean])
    for cand in candidates:
        found = shutil.which(cand)
        if found:
            if cand == "xdg-open" and not safe_args:
                _spawn_detached([found, cwd], cwd=cwd)
            else:
                _spawn_detached([found, *safe_args], cwd=cwd)
            return f"Launched: {clean} ({found})"

    gtk_launch = shutil.which("gtk-launch")
    if gtk_launch:
        for base in (Path("/usr/share/applications"), Path.home() / ".local" / "share" / "applications"):
            if not base.is_dir():
                continue
            for desktop in base.glob("*.desktop"):
                if key in desktop.stem.lower():
                    _spawn_detached([gtk_launch, desktop.stem], cwd=cwd)
                    return f"Launched: {desktop.stem}"

    return f"Error: Could not find application '{clean}' on {system}. Try passing the exact executable name or path."


def _open_readonly_nofollow(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    return os.open(str(path), flags)


def _stream_read_file(target: Path, start_line: int, end_line: int | None) -> str:
    """Stream text lines with O_NOFOLLOW, 2 MB read cap, and 12000-char output cap."""
    try:
        fd = _open_readonly_nofollow(target)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return "Error: Refusing to follow symlink while reading file."
        if exc.errno == errno.ENOENT:
            return f"Error: File not found: {target}"
        if exc.errno == errno.EISDIR:
            return f"Error: Not a regular file: {target}"
        return f"Error: Cannot open file: {exc}"

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return f"Error: File not found or not a regular file: {target}"
    except OSError as exc:
        os.close(fd)
        return f"Error: Cannot stat file: {exc}"

    line_no = 0
    at_line_start = True
    line_prefix_added = False
    bytes_read = 0
    out_parts: list[str] = []
    out_chars = 0
    truncated = False
    hit_byte_cap = False

    with os.fdopen(fd, "rb") as f:
        while True:
            remaining = READ_FILE_MAX_BYTES - bytes_read
            if remaining <= 0:
                hit_byte_cap = True
                break
            chunk = f.readline(min(remaining, 65536))
            if not chunk:
                break
            bytes_read += len(chunk)
            if at_line_start:
                line_no += 1
                line_prefix_added = False
            at_line_start = chunk.endswith(b"\n")

            if end_line is not None and line_no > end_line:
                break
            if line_no < start_line:
                continue

            text_chunk = chunk.decode("utf-8", errors="replace")
            if text_chunk.endswith("\r\n"):
                text_chunk = text_chunk[:-2]
            elif text_chunk.endswith("\n"):
                text_chunk = text_chunk[:-1]

            if not line_prefix_added:
                prefix = ("\n" if out_parts else "") + f"{line_no}: "
                line_prefix_added = True
            else:
                prefix = ""
            addition = prefix + text_chunk

            if out_chars + len(addition) > READ_FILE_MAX_CHARS:
                keep = READ_FILE_MAX_CHARS - out_chars
                if keep > 0:
                    out_parts.append(addition[:keep])
                truncated = True
                break
            out_parts.append(addition)
            out_chars += len(addition)

    if not out_parts:
        if hit_byte_cap and line_no < start_line:
            return f"(reached 2 MB read cap at line {line_no} before start_line {start_line})"
        if start_line > line_no and line_no > 0:
            return f"(start_line {start_line} is past end of file; total lines: {line_no})"
        return "(empty file)"

    result = "".join(out_parts)
    if truncated:
        return result + "\n... [truncated]"
    if hit_byte_cap:
        return result + "\n... [stopped at 2 MB read cap]"
    return result


def _atomic_write_nofollow(target: Path, content: str, allowed_roots: list[Path]) -> None:
    """Create parent dirs within allowed roots and write atomically using O_NOFOLLOW/dir_fd on POSIX."""
    data = content.encode("utf-8")
    parent = target.parent

    # Create missing parent dirs without traversing symlinks
    if not parent.exists():
        matching_root: Path | None = None
        for root in allowed_roots:
            try:
                if parent.is_relative_to(root):
                    matching_root = root
                    break
            except ValueError:
                continue
        if matching_root is None:
            raise PermissionError("Access denied: target parent directory is outside allowed roots.")
        cur = matching_root
        for part in parent.relative_to(matching_root).parts:
            cur = cur / part
            if os.path.islink(cur):
                raise PermissionError("Access denied: refusing to traverse symlink while creating directory.")
            if not cur.exists():
                cur.mkdir(exist_ok=True)
            elif not cur.is_dir():
                raise NotADirectoryError(f"Parent path is not a directory: {cur}")

    if not _is_within_roots(Path(os.path.realpath(str(parent))), allowed_roots):
        raise PermissionError("Access denied: target parent directory escapes allowed directories.")

    nofollow = getattr(os, "O_NOFOLLOW", 0)
    use_dir_fd = (
        platform.system() != "Windows"
        and hasattr(os, "O_DIRECTORY")
        and nofollow != 0
        and os.open in os.supports_dir_fd
        and os.replace in os.supports_dir_fd
        and os.unlink in os.supports_dir_fd
    )
    tmp_base = f".{target.name}.{os.getpid()}.{threading.get_ident()}"

    if use_dir_fd:
        dir_flags = os.O_RDONLY | os.O_DIRECTORY | nofollow
        try:
            dir_fd = os.open(str(parent), dir_flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise PermissionError("Access denied: target parent directory is a symlink.") from exc
            raise
        tmp_name = ""
        try:
            fd = -1
            for attempt in range(8):
                cand = f"{tmp_base}.{attempt}.tmp"
                try:
                    fd = os.open(cand, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o644, dir_fd=dir_fd)
                    tmp_name = cand
                    break
                except FileExistsError:
                    continue
            if fd < 0:
                raise OSError("Could not create temporary file for atomic write.")
            try:
                view = memoryview(data)
                written = 0
                while written < len(view):
                    n = os.write(fd, view[written:])
                    if n <= 0:
                        raise OSError("Short write while saving file.")
                    written += n
            finally:
                os.close(fd)
            os.replace(tmp_name, target.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            tmp_name = ""
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name, dir_fd=dir_fd)
                except OSError:
                    pass
            os.close(dir_fd)
        return

    # Windows / fallback path
    if os.path.islink(parent):
        raise PermissionError("Access denied: target parent directory is a symlink.")
    tmp_path: Path | None = None
    fd = -1
    for attempt in range(8):
        cand_path = parent / f"{tmp_base}.{attempt}.tmp"
        try:
            fd = os.open(str(cand_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o644)
            tmp_path = cand_path
            break
        except FileExistsError:
            continue
    if fd < 0 or tmp_path is None:
        raise OSError("Could not create temporary file for atomic write.")
    try:
        try:
            view = memoryview(data)
            written = 0
            while written < len(view):
                n = os.write(fd, view[written:])
                if n <= 0:
                    raise OSError("Short write while saving file.")
                written += n
        finally:
            os.close(fd)
        os.replace(str(tmp_path), str(target))
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def execute_tool(
    name: str,
    args: dict[str, Any],
    workspace_dir: str,
    db: Any = None,
    conversation_id: str | None = None,
    allowed_dirs: list[str] | None = None,
    allow_privileged_shell: bool = False,
) -> str:
    """Execute a tool and return a concise string result."""
    try:
        if name == "open_app":
            raw_args = args.get("args")
            app_args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
            return _open_app(str(args.get("target") or ""), app_args, workspace_dir, allowed_dirs=allowed_dirs)

        if name == "read_screen":
            from backend.ocr import OCRError, capture_and_ocr

            try:
                res = capture_and_ocr(
                    target=str(args.get("target") or "screen"),
                    image_path=str(args.get("image_path") or "") or None,
                    workspace_dir=workspace_dir,
                    language=str(args.get("language") or "en"),
                    allowed_dirs=allowed_dirs,
                )
            except OCRError as exc:
                return f"Error: {exc}"
            if not res["text"]:
                return f"No readable text detected ({res['target']}, engine: {res['engine']})."
            header = f"[Screen OCR via {res['engine']} — {res['target']}, {res['chars']} chars]"
            return f"{header}\n{res['text']}"

        if name == "list_tasks":
            if db is None:
                return "Error: Task database is unavailable."
            status_filter = str(args.get("status") or "").strip() or None
            limit = int(args.get("limit") or 25)
            tasks = db.list_tasks(status=status_filter, limit=limit)
            if not tasks:
                return "No tasks found."
            return "\n---\n".join(_format_task(t) for t in tasks)

        if name == "manage_task":
            if db is None:
                return "Error: Task database is unavailable."
            action = str(args.get("action") or "").strip()
            task_id = str(args.get("task_id") or "").strip()
            if action == "create":
                objective = str(args.get("objective") or "").strip()
                if not objective:
                    return "Error: objective is required for action='create'."
                task = db.create_task(
                    objective=objective,
                    status=str(args.get("status") or "pending"),
                    plan=args.get("plan"),
                    completed_steps=args.get("completed_steps"),
                    pending_steps=args.get("pending_steps"),
                    errors=args.get("errors"),
                    retries=int(args.get("retries") or 0),
                    required_approvals=args.get("required_approvals"),
                    final_result=str(args.get("final_result") or ""),
                    conversation_id=conversation_id,
                )
                return "Task created:\n" + _format_task(task)
            if not task_id:
                return f"Error: task_id is required for action='{action}'."
            if action == "get":
                task = db.get_task(task_id)
                return _format_task(task) if task else f"Error: Task not found: {task_id}"
            if action == "delete":
                ok = db.delete_task(task_id)
                return f"Deleted task {task_id}." if ok else f"Error: Task not found: {task_id}"
            if action == "add_completed_step":
                step_txt = str(args.get("step") or "").strip()
                if not step_txt:
                    return "Error: step is required for action='add_completed_step'."
                task = db.update_task(
                    task_id,
                    step=step_txt,
                    status=args.get("status"),
                    final_result=args.get("final_result"),
                )
                return ("Task updated:\n" + _format_task(task)) if task else f"Error: Task not found: {task_id}"
            if action == "add_error":
                err_txt = str(args.get("error") or "").strip()
                if not err_txt:
                    return "Error: error is required for action='add_error'."
                task = db.update_task(
                    task_id,
                    error=err_txt,
                    status=args.get("status"),
                )
                return ("Task updated:\n" + _format_task(task)) if task else f"Error: Task not found: {task_id}"
            if action == "increment_retry":
                task = db.update_task(
                    task_id,
                    increment_retry=True,
                    status=args.get("status"),
                    error=args.get("error"),
                )
                return ("Task updated:\n" + _format_task(task)) if task else f"Error: Task not found: {task_id}"
            if action == "update":
                updates: dict[str, Any] = {}
                for field in (
                    "objective",
                    "status",
                    "plan",
                    "completed_steps",
                    "pending_steps",
                    "errors",
                    "retries",
                    "required_approvals",
                    "final_result",
                ):
                    if field in args and args[field] is not None:
                        updates[field] = args[field]
                if args.get("step"):
                    updates["step"] = args["step"]
                if args.get("error"):
                    updates["error"] = args["error"]
                task = db.update_task(task_id, **updates)
                return ("Task updated:\n" + _format_task(task)) if task else f"Error: Task not found: {task_id}"
            return f"Error: Unknown manage_task action '{action}'."

        if name == "system_info":
            mem = _get_mem_info()
            disk_root = workspace_dir if os.path.exists(workspace_dir) else (Path.home().anchor or "/")
            disk = shutil.disk_usage(disk_root)
            return (
                f"OS: {platform.system()} {platform.release()} ({platform.machine()})\n"
                f"Python: {platform.python_version()}\n"
                f"CPU cores: {os.cpu_count()}\n"
                f"RAM Total: {mem.get('MemTotal', 'unknown')}, Available: {mem.get('MemAvailable', 'unknown')}\n"
                f"Disk Free: {disk.free / (1024**3):.1f} GB / {disk.total / (1024**3):.1f} GB\n"
                f"Workspace: {workspace_dir}"
            )

        if name == "list_dir":
            target = resolve_allowed_path(args.get("path"), workspace_dir, allowed_dirs=allowed_dirs, must_exist=True)
            if not target.is_dir():
                return f"Error: Not a directory: {target}"
            allowed_roots = get_allowed_roots(workspace_dir, allowed_dirs)
            def _dir_sort_key(p: Path) -> tuple[bool, str]:
                try:
                    is_real_dir = stat.S_ISDIR(p.lstat().st_mode)
                except OSError:
                    is_real_dir = False
                return (not is_real_dir, p.name.lower())

            entries = sorted(target.iterdir(), key=_dir_sort_key)
            lines = []
            for entry in entries[:200]:
                try:
                    if entry.is_symlink():
                        try:
                            link_real = Path(os.path.realpath(str(entry)))
                            suffix = " [symlink]" if _is_within_roots(link_real, allowed_roots) else " [blocked symlink]"
                        except (RuntimeError, OSError):
                            suffix = " [blocked symlink]"
                    else:
                        lst = entry.lstat()
                        suffix = "/" if stat.S_ISDIR(lst.st_mode) else f" ({lst.st_size} B)"
                except OSError:
                    suffix = ""
                lines.append(f"{entry.name}{suffix}")
            extra = f"\n... ({len(entries) - 200} more)" if len(entries) > 200 else ""
            return f"Contents of {target}:\n" + ("\n".join(lines) if lines else "(empty)") + extra

        if name == "read_file":
            target = resolve_allowed_path(args.get("path"), workspace_dir, allowed_dirs=allowed_dirs)
            start = max(1, int(args["start_line"])) if args.get("start_line") is not None else 1
            raw_end = args.get("end_line")
            if raw_end is not None:
                end_int = int(raw_end)
                if end_int <= 0 or end_int < start:
                    return "(no lines in requested range)"
                end_line: int | None = end_int
            else:
                end_line = None
            return _stream_read_file(target, start, end_line)

        if name == "write_file":
            target = resolve_allowed_path(args.get("path"), workspace_dir, allowed_dirs=allowed_dirs)
            content = str(args.get("content", ""))
            allowed_roots = get_allowed_roots(workspace_dir, allowed_dirs)
            _atomic_write_nofollow(target, content, allowed_roots)
            return f"Wrote {len(content)} characters to {target}"

        if name == "search_files":
            pattern = str(args.get("pattern", "")).strip()
            if not pattern:
                return "Error: pattern is required"
            target = resolve_allowed_path(args.get("path"), workspace_dir, allowed_dirs=allowed_dirs, must_exist=True)
            allowed_roots = get_allowed_roots(workspace_dir, allowed_dirs)
            rg = shutil.which("rg")
            if rg:
                rg_argv = [
                    rg,
                    "-n",
                    "--no-follow",
                    "--max-filesize",
                    "512K",
                    "--max-count",
                    str(SEARCH_MAX_MATCHES),
                    "-g",
                    "!.env",
                    "-g",
                    "!.env.*",
                    "-g",
                    "!.ssh/**",
                    "-g",
                    "!.gnupg/**",
                    "-g",
                    "!.aws/**",
                    "-g",
                    "!auth.json",
                    "-g",
                    "!history.db*",
                    "-g",
                    "!localdesk.log*",
                    "--",
                    pattern,
                    str(target),
                ]
                proc = subprocess.run(
                    rg_argv,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    timeout=15,
                )
                if proc.returncode == 2:
                    err = (proc.stderr or "").strip()
                    return f"Error: Invalid search pattern: {err[:400]}"
                safe_lines: list[str] = []
                for line in (proc.stdout or "").splitlines():
                    if not line:
                        continue
                    path_part = line.split(":", 1)[0]
                    if _is_sensitive_path(Path(path_part)):
                        continue
                    safe_lines.append(line[:240])
                    if len(safe_lines) >= SEARCH_MAX_MATCHES:
                        break
                out = "\n".join(safe_lines)
                if len(out) > SEARCH_MAX_CHARS:
                    out = out[:SEARCH_MAX_CHARS] + "\n... [truncated]"
                return out if out else "No matches found."

            matches: list[str] = []
            total_chars = 0
            for root, dirs, files in os.walk(target, followlinks=False):
                next_dirs: list[str] = []
                for d in dirs:
                    if d in SKIP_DIRS or d.lower() in _SENSITIVE_DIRS:
                        continue
                    dpath = Path(root) / d
                    if os.path.islink(dpath):
                        continue
                    next_dirs.append(d)
                dirs[:] = next_dirs
                for fname in files:
                    fpath = Path(root) / fname
                    if _is_sensitive_path(fpath):
                        continue
                    if os.path.islink(fpath):
                        try:
                            real_fp = Path(os.path.realpath(str(fpath)))
                            if not _is_within_roots(real_fp, allowed_roots) or _is_sensitive_path(real_fp):
                                continue
                        except (RuntimeError, OSError):
                            continue
                    if pattern.lower() in fname.lower():
                        entry_line = f"FILE: {fpath}"
                        matches.append(entry_line)
                        total_chars += len(entry_line) + 1
                        if len(matches) >= SEARCH_MAX_MATCHES or total_chars >= SEARCH_MAX_CHARS:
                            return "\n".join(matches)[:SEARCH_MAX_CHARS]
                    try:
                        fd = _open_readonly_nofollow(fpath)
                    except OSError:
                        continue
                    try:
                        st = os.fstat(fd)
                        if not stat.S_ISREG(st.st_mode) or st.st_size > SEARCH_MAX_FILE_BYTES:
                            os.close(fd)
                            continue
                    except OSError:
                        os.close(fd)
                        continue
                    try:
                        with os.fdopen(fd, "r", encoding="utf-8", errors="ignore") as f:
                            for idx, line in enumerate(f, 1):
                                if pattern in line:
                                    hit = f"{fpath}:{idx}: {line.rstrip()[:200]}"
                                    matches.append(hit)
                                    total_chars += len(hit) + 1
                                    if len(matches) >= SEARCH_MAX_MATCHES or total_chars >= SEARCH_MAX_CHARS:
                                        return "\n".join(matches)[:SEARCH_MAX_CHARS]
                    except OSError:
                        continue
            return "\n".join(matches)[:SEARCH_MAX_CHARS] if matches else "No matches found."

        if name == "run_shell":
            cmd = str(args.get("command", "")).strip()
            if not cmd:
                return "Error: command is required"
            shell_cls = classify_shell_command(cmd)
            if shell_cls["tier"] == "privileged" and not allow_privileged_shell:
                return (
                    f"Error: Privileged shell command blocked ({shell_cls['reason']}). "
                    "To allow privileged commands, enable 'Allow Privileged Shell' in Settings -> Security."
                )
            timeout = min(120, max(1, int(args.get("timeout") or 30)))
            cwd = workspace_dir if os.path.isdir(workspace_dir) else str(Path.home())
            env = _build_restricted_shell_env()
            rc, stdout, stderr, capture_truncated = _run_bounded_shell(
                _shell_command_argv(cmd),
                cwd=cwd,
                env=env,
                timeout=timeout,
                max_capture_bytes=RUN_SHELL_MAX_CAPTURE_BYTES,
            )
            out = (stdout or "") + (f"\n[stderr]\n{stderr}" if stderr else "")
            if len(out) > RUN_SHELL_MAX_CHARS:
                out = out[:RUN_SHELL_MAX_CHARS] + "\n... [truncated]"
            elif capture_truncated:
                out = out.rstrip() + "\n... [truncated]"
            return f"Exit code: {rc}\n{out.strip()}".strip()

        return f"Error: Unknown tool '{name}'"
    except PermissionError as exc:
        return f"Error: {exc}"
    except FileNotFoundError as exc:
        return f"Error: {exc}"
    except subprocess.TimeoutExpired:
        return f"Error: Tool '{name}' timed out."
    except Exception as exc:
        return f"Error executing '{name}': {exc}"
