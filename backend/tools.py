"""Cross-platform desktop tools (Linux, Windows, macOS) for LocalDesk AI."""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

READ_ONLY_TOOLS = {"system_info", "list_dir", "read_file", "search_files"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache"}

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
]


def _resolve_path(raw_path: str | None, workspace_dir: str) -> Path:
    base = Path(workspace_dir).expanduser().resolve()
    if not raw_path or raw_path.strip() == "":
        return base
    p = Path(raw_path).expanduser()
    if not p.is_absolute():
        p = base / p
    return p.resolve()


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

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                info["MemTotal"] = f"{stat.ullTotalPhys / (1024**3):.2f} GB"
                info["MemAvailable"] = f"{stat.ullAvailPhys / (1024**3):.2f} GB"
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
    return ["bash", "-lc", cmd]


def execute_tool(name: str, args: dict[str, Any], workspace_dir: str) -> str:
    """Execute a tool and return a concise string result."""
    try:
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
            target = _resolve_path(args.get("path"), workspace_dir)
            if not target.exists():
                return f"Error: Directory does not exist: {target}"
            if not target.is_dir():
                return f"Error: Not a directory: {target}"
            entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            lines = []
            for entry in entries[:200]:
                try:
                    suffix = "/" if entry.is_dir() else f" ({entry.stat().st_size} B)"
                except OSError:
                    suffix = ""
                lines.append(f"{entry.name}{suffix}")
            extra = f"\n... ({len(entries) - 200} more)" if len(entries) > 200 else ""
            return f"Contents of {target}:\n" + ("\n".join(lines) if lines else "(empty)") + extra

        if name == "read_file":
            target = _resolve_path(args.get("path"), workspace_dir)
            if not target.exists() or not target.is_file():
                return f"Error: File not found: {target}"
            text = target.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            start = max(1, int(args.get("start_line") or 1))
            end = int(args.get("end_line") or len(lines))
            slice_lines = lines[start - 1 : end]
            joined = "\n".join(f"{i}: {line}" for i, line in enumerate(slice_lines, start=start))
            if len(joined) > 12000:
                joined = joined[:12000] + "\n... [truncated]"
            return joined or "(empty file)"

        if name == "write_file":
            target = _resolve_path(args.get("path"), workspace_dir)
            content = str(args.get("content", ""))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return f"Wrote {len(content)} characters to {target}"

        if name == "search_files":
            pattern = str(args.get("pattern", "")).strip()
            if not pattern:
                return "Error: pattern is required"
            target = _resolve_path(args.get("path"), workspace_dir)
            if not target.exists():
                return f"Error: Path does not exist: {target}"
            rg = shutil.which("rg")
            if rg:
                proc = subprocess.run(
                    [rg, "-n", "--max-count", "50", pattern, str(target)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                )
                out = proc.stdout.strip()
                return out[:8000] if out else "No matches found."
            matches: list[str] = []
            for root, dirs, files in os.walk(target):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for fname in files:
                    fpath = Path(root) / fname
                    if pattern.lower() in fname.lower():
                        matches.append(f"FILE: {fpath}")
                    try:
                        if fpath.stat().st_size > 512_000:
                            continue
                        for idx, line in enumerate(
                            fpath.read_text(encoding="utf-8", errors="ignore").splitlines(), 1
                        ):
                            if pattern in line:
                                matches.append(f"{fpath}:{idx}: {line[:200]}")
                                if len(matches) >= 50:
                                    return "\n".join(matches)
                    except OSError:
                        continue
            return "\n".join(matches) if matches else "No matches found."

        if name == "run_shell":
            cmd = str(args.get("command", "")).strip()
            if not cmd:
                return "Error: command is required"
            timeout = min(120, max(1, int(args.get("timeout") or 30)))
            cwd = workspace_dir if os.path.isdir(workspace_dir) else str(Path.home())
            proc = subprocess.run(
                _shell_command_argv(cmd),
                cwd=cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            out = (proc.stdout or "") + (f"\n[stderr]\n{proc.stderr}" if proc.stderr else "")
            if len(out) > 8000:
                out = out[:8000] + "\n... [truncated]"
            return f"Exit code: {proc.returncode}\n{out.strip()}".strip()

        return f"Error: Unknown tool '{name}'"
    except subprocess.TimeoutExpired:
        return f"Error: Tool '{name}' timed out."
    except Exception as exc:
        return f"Error executing '{name}': {exc}"
