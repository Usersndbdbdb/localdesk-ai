"""Agentic execution loop with human-in-the-loop approval for LocalDesk AI."""

from __future__ import annotations

import json
import platform
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

from backend.config import HistoryDB
from backend.logs import log_event
from backend.providers import ProviderError, chat_completion
from backend.tools import (
    TOOL_SCHEMAS,
    classify_shell_command,
    execute_tool,
    is_read_only_tool,
    resolve_allowed_path,
)

MAX_TOOL_RESULT_CONTEXT_CHARS = 6000
MAX_HISTORY_MESSAGES = 16
MAX_HISTORY_MSG_CHARS = 4000

# Pending approval requests: approval_id -> {"event": Event, "approved": bool}
_PENDING_APPROVALS: dict[str, dict[str, Any]] = {}
_APPROVAL_LOCK = threading.Lock()


def resolve_approval(approval_id: str, approved: bool) -> bool:
    with _APPROVAL_LOCK:
        entry = _PENDING_APPROVALS.get(approval_id)
        if not entry:
            return False
        entry["approved"] = approved
        entry["event"].set()
        return True


def _register_approval(approval_id: str) -> threading.Event:
    ev = threading.Event()
    with _APPROVAL_LOCK:
        _PENDING_APPROVALS[approval_id] = {"event": ev, "approved": False}
    return ev


def _wait_for_approval(
    approval_id: str,
    timeout: float = 300.0,
    cancel_event: threading.Event | None = None,
    ev: threading.Event | None = None,
) -> bool:
    if ev is None:
        ev = _register_approval(approval_id)
    try:
        elapsed = 0.0
        while elapsed < timeout:
            if cancel_event and cancel_event.is_set():
                return False
            if ev.wait(timeout=0.5):
                with _APPROVAL_LOCK:
                    entry = _PENDING_APPROVALS.pop(approval_id, None)
                    return bool(entry and entry.get("approved"))
            elapsed += 0.5
        return False
    finally:
        with _APPROVAL_LOCK:
            _PENDING_APPROVALS.pop(approval_id, None)


def _is_outside_workspace(
    tname: str,
    targs: dict[str, Any],
    workspace_dir: str,
    allowed_dirs: list[str] | None = None,
) -> bool:
    if tname in ("list_dir", "read_file", "search_files", "write_file"):
        raw_path = str(targs.get("path") or "").strip()
        if not raw_path:
            return False
    elif tname == "read_screen" and str(targs.get("target") or "").strip().lower() == "image":
        raw_path = str(targs.get("image_path") or "").strip()
        if not raw_path:
            return False
    else:
        return False
    try:
        resolve_allowed_path(raw_path, workspace_dir, allowed_dirs=allowed_dirs)
        return False
    except Exception:
        return True


def _trim_for_context(text: str, limit: int = MAX_TOOL_RESULT_CONTEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n... [truncated {len(text) - limit} chars for context]"


def _extract_fallback_tool_call(text: str) -> list[dict[str, Any]]:
    """Parse JSON tool calls emitted as text by small local models without native tool support."""
    if not text:
        return []
    match = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
        name = data.get("name") or data.get("tool")
        args = data.get("arguments") or data.get("args") or {}
        if isinstance(name, str) and name.strip() and isinstance(args, dict):
            return [{"id": str(uuid.uuid4())[:8], "name": name.strip(), "arguments": args}]
    except (json.JSONDecodeError, AttributeError):
        pass
    return []


def run_agent_turn(
    db: HistoryDB,
    cfg: dict[str, Any],
    conversation_id: str,
    user_message: str,
    emit: Callable[[str, dict[str, Any]], None],
    enable_tools: bool = True,
    cancel_event: threading.Event | None = None,
) -> None:
    """Process one user turn, running tools as needed and persisting messages."""
    db.add_message(conversation_id, "user", user_message)

    conv = db.get_conversation(conversation_id)
    if conv and conv.get("title") in ("New Chat", ""):
        short_title = " ".join(user_message.strip().split())[:48]
        if short_title:
            db.update_title(conversation_id, short_title)
            emit("title_updated", {"conversation_id": conversation_id, "title": short_title})

    provider_id = cfg.get("active_provider", "ollama")
    provider_cfg = (cfg.get("providers") or {}).get(provider_id)
    if not provider_cfg:
        log_event("ERROR", "agent", f"Unknown provider: {provider_id}")
        emit("error", {"message": f"Unknown provider: {provider_id}"})
        emit("done", {})
        return

    workspace_dir = cfg.get("workspace_dir") or "."
    allowed_dirs = cfg.get("allowed_dirs") if isinstance(cfg.get("allowed_dirs"), list) else None
    allow_privileged_shell = bool(cfg.get("allow_privileged_shell", False))
    execution_mode = cfg.get("execution_mode", "ask")
    os_name = platform.system()
    system_prompt = cfg.get("system_prompt") or ""
    if enable_tools:
        system_prompt += (
            f"\n\nHost OS: {os_name}. Current workspace directory: {workspace_dir}. "
            "Use tools when the user asks you to inspect files, check the system, or perform tasks. "
            "To open desktop applications, software, folders, files, or websites, ALWAYS use `open_app` instead of `run_shell` so GUI apps launch detached without blocking. "
            "To read text on the user's screen or inside a screenshot/image file, use `read_screen`. "
            "For multi-step or long-running tasks, use `manage_task` and `list_tasks` to persist status, plan, steps, errors, retries, and approvals in SQLite. "
            "File access is restricted to the workspace and configured allowed directories; shell commands always require user approval."
        )
        try:
            active_tasks = [
                t
                for t in db.list_tasks(limit=20)
                if t.get("status") in ("waiting_approval", "in_progress", "blocked", "pending")
            ][:5]
            if active_tasks:
                summary_lines = [
                    f"- {t['id']} [{t['status']}]: {t['objective']} ({len(t['completed_steps'])} done, {len(t['pending_steps'])} pending)"
                    for t in active_tasks
                ]
                system_prompt += "\nActive persisted tasks:\n" + "\n".join(summary_lines)
        except Exception:
            pass

    # Filter user/assistant FIRST so heavy tool rows never crowd out the user's question.
    # Keep history compact for 12 GB RAM / Intel i3 local Ollama models.
    all_history = [h for h in db.get_messages(conversation_id) if h["role"] in ("user", "assistant")]
    history = all_history[-MAX_HISTORY_MESSAGES:]
    llm_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for idx, h in enumerate(history):
        msg_content = str(h.get("content") or "")
        if idx < len(history) - 1 and len(msg_content) > MAX_HISTORY_MSG_CHARS:
            msg_content = _trim_for_context(msg_content, MAX_HISTORY_MSG_CHARS)
        llm_messages.append({"role": h["role"], "content": msg_content})

    tools = TOOL_SCHEMAS if enable_tools else None
    raw_steps = cfg.get("max_steps", 8)
    try:
        max_steps = max(1, min(50, 8 if raw_steps is None else int(raw_steps)))
    except (TypeError, ValueError):
        max_steps = 8

    log_event(
        "INFO",
        "agent",
        f"Turn started (provider={provider_id}, model={provider_cfg.get('model', '')}, tools={enable_tools})",
        {"conversation_id": conversation_id, "execution_mode": execution_mode, "max_steps": max_steps},
    )

    for _step in range(max_steps):
        if cancel_event and cancel_event.is_set():
            log_event("INFO", "agent", "Turn cancelled by client.")
            emit("done", {"cancelled": True})
            return

        emit(
            "thinking",
            {
                "provider": provider_cfg.get("label", provider_id),
                "model": provider_cfg.get("model", ""),
            },
        )
        try:
            temp = float(cfg["temperature"]) if cfg.get("temperature") is not None else 0.3
            max_tok = int(cfg["max_tokens"]) if cfg.get("max_tokens") is not None else 2048
        except (TypeError, ValueError):
            temp, max_tok = 0.3, 2048

        try:
            resp = chat_completion(
                provider_cfg=provider_cfg,
                messages=llm_messages,
                tools=tools,
                temperature=temp,
                max_tokens=max_tok,
            )
        except ProviderError as exc:
            log_event("ERROR", "agent", f"Provider error ({provider_id}): {exc}")
            emit("error", {"message": str(exc)})
            emit("done", {})
            return

        if cancel_event and cancel_event.is_set():
            emit("done", {"cancelled": True})
            return

        content = resp.get("content") or ""
        tool_calls = resp.get("tool_calls") or []
        gemini_parts = resp.get("gemini_parts")
        if enable_tools and not tool_calls:
            tool_calls = _extract_fallback_tool_call(content)

        if not tool_calls:
            db.add_message(
                conversation_id,
                "assistant",
                content,
                meta={"provider": provider_id, "model": provider_cfg.get("model", "")},
            )
            log_event("INFO", "agent", f"Turn finished ({len(content)} chars).")
            emit("assistant_message", {"content": content})
            emit("done", {})
            return

        # Record assistant tool-call message in LLM context, preserving Gemini thoughtSignature parts verbatim
        assistant_ctx: dict[str, Any] = {
            "role": "assistant",
            "content": content,
            "tool_calls": tool_calls,
        }
        if gemini_parts:
            assistant_ctx["gemini_parts"] = gemini_parts
        llm_messages.append(assistant_ctx)

        for tc in tool_calls:
            if cancel_event and cancel_event.is_set():
                emit("done", {"cancelled": True})
                return

            tname = tc["name"]
            targs = tc.get("arguments") or {}
            tid = tc.get("id") or str(uuid.uuid4())[:8]

            is_destructive_task_op = tname == "manage_task" and str(targs.get("action") or "").strip() == "delete"
            outside_allowed = _is_outside_workspace(tname, targs, workspace_dir, allowed_dirs=allowed_dirs)

            risk_tier = "normal"
            risk_reason = ""
            if tname == "run_shell":
                shell_cls = classify_shell_command(str(targs.get("command") or ""))
                risk_tier = str(shell_cls.get("tier") or "restricted")
                risk_reason = str(shell_cls.get("reason") or "")
            elif is_destructive_task_op:
                risk_tier = "restricted"
                risk_reason = "Deletes a persistent task from SQLite."
            elif tname == "write_file":
                risk_tier = "restricted"
                risk_reason = "Creates or overwrites a file on disk."
            elif outside_allowed:
                risk_tier = "restricted"
                risk_reason = "Target path is outside allowed directories or protected."
            elif tname == "open_app":
                risk_tier = "normal"
                risk_reason = "Launches an external application, file, or URL."

            if tname == "run_shell":
                # Mandatory explicit approval for EVERY shell command, even in execution_mode == "auto".
                needs_approval = True
            else:
                needs_approval = execution_mode != "auto" and (
                    not is_read_only_tool(tname) or is_destructive_task_op or outside_allowed
                )
            approved = True

            if needs_approval:
                approval_id = str(uuid.uuid4())
                ev = _register_approval(approval_id)
                try:
                    log_event(
                        "INFO",
                        "tool",
                        f"Approval requested: {tname} (risk_tier={risk_tier})",
                        {"arguments": targs, "risk_tier": risk_tier, "risk_reason": risk_reason},
                    )
                    emit(
                        "approval_required",
                        {
                            "approval_id": approval_id,
                            "tool_id": tid,
                            "name": tname,
                            "arguments": targs,
                            "risk_tier": risk_tier,
                            "risk_reason": risk_reason,
                        },
                    )
                    approved = _wait_for_approval(approval_id, cancel_event=cancel_event, ev=ev)
                finally:
                    with _APPROVAL_LOCK:
                        _PENDING_APPROVALS.pop(approval_id, None)
                if cancel_event and cancel_event.is_set():
                    emit("done", {"cancelled": True})
                    return
            else:
                emit("tool_start", {"tool_id": tid, "name": tname, "arguments": targs})

            if approved:
                result = execute_tool(
                    tname,
                    targs,
                    workspace_dir,
                    db=db,
                    conversation_id=conversation_id,
                    allowed_dirs=allowed_dirs,
                    allow_privileged_shell=allow_privileged_shell,
                )
                status = "completed"
                lv = "WARN" if result.startswith("Error") else "INFO"
                log_event(lv, "tool", f"Tool {tname} -> {status} (risk_tier={risk_tier})", result[:600])
                if tname == "manage_task":
                    emit("tasks_updated", {"task_id": targs.get("task_id", "")})
            else:
                result = "User denied permission to run this action."
                status = "denied"
                log_event(
                    "WARN",
                    "tool",
                    f"Tool {tname} denied by user or timed out (risk_tier={risk_tier})",
                    {"arguments": targs, "risk_tier": risk_tier, "risk_reason": risk_reason},
                )

            emit(
                "tool_result",
                {
                    "tool_id": tid,
                    "name": tname,
                    "arguments": targs,
                    "status": status,
                    "output": result,
                },
            )
            db.add_message(
                conversation_id,
                "tool",
                result,
                meta={"name": tname, "arguments": targs, "status": status, "risk_tier": risk_tier},
            )
            context_result = _trim_for_context(result, MAX_TOOL_RESULT_CONTEXT_CHARS)
            tool_ctx: dict[str, Any] = {
                "role": "tool",
                "tool_call_id": tid,
                "name": tname,
                "content": context_result,
            }
            if tc.get("raw_id"):
                tool_ctx["raw_tool_call_id"] = tc["raw_id"]
            llm_messages.append(tool_ctx)

    final_msg = f"Reached the maximum of {max_steps} tool steps for this turn. Let me know if you want me to continue (or raise Max Steps in Advanced settings)."
    log_event("WARN", "agent", f"Reached max_steps={max_steps}")
    db.add_message(conversation_id, "assistant", final_msg)
    emit("assistant_message", {"content": final_msg})
    emit("done", {})
