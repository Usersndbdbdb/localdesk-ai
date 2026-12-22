"""Cross-platform desktop tools (Linux, Windows, macOS) for LocalDesk AI."""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

READ_ONLY_TOOLS = {"system_info", "list_dir", "read_file", "search_files", "list_tasks", "manage_task"}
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


def execute_tool(
    name: str,
    args: dict[str, Any],
    workspace_dir: str,
    db: Any = None,
    conversation_id: str | None = None,
) -> str:
    """Execute a tool and return a concise string result."""
    try:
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
