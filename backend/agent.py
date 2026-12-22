"""Agentic execution loop with human-in-the-loop approval for LocalDesk AI."""

from __future__ import annotations

import json
import re
import threading
import uuid
from typing import Any, Callable

from backend.config import HistoryDB
from backend.providers import ProviderError, chat_completion
from backend.tools import TOOL_SCHEMAS, execute_tool, is_read_only_tool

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


def _wait_for_approval(approval_id: str, timeout: float = 300.0) -> bool:
    ev = threading.Event()
    with _APPROVAL_LOCK:
        _PENDING_APPROVALS[approval_id] = {"event": ev, "approved": False}
    try:
        signaled = ev.wait(timeout=timeout)
        with _APPROVAL_LOCK:
            entry = _PENDING_APPROVALS.pop(approval_id, None)
            return bool(signaled and entry and entry.get("approved"))
    except Exception:
        with _APPROVAL_LOCK:
            _PENDING_APPROVALS.pop(approval_id, None)
        return False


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
        if name and isinstance(args, dict):
            return [{"id": str(uuid.uuid4())[:8], "name": name, "arguments": args}]
    except json.JSONDecodeError:
        pass
    return []


def run_agent_turn(
    db: HistoryDB,
    cfg: dict[str, Any],
    conversation_id: str,
    user_message: str,
    emit: Callable[[str, dict[str, Any]], None],
    enable_tools: bool = True,
) -> None:
    """Process one user turn, running tools as needed and persisting messages."""
    # Save user message
    db.add_message(conversation_id, "user", user_message)

    # Auto-title new conversations from the first user message
    conv = db.get_conversation(conversation_id)
    if conv and conv.get("title") in ("New Chat", ""):
        short_title = " ".join(user_message.strip().split())[:48]
        if short_title:
            db.update_title(conversation_id, short_title)
            emit("title_updated", {"conversation_id": conversation_id, "title": short_title})

    provider_id = cfg.get("active_provider", "ollama")
    provider_cfg = (cfg.get("providers") or {}).get(provider_id)
    if not provider_cfg:
        emit("error", {"message": f"Unknown provider: {provider_id}"})
        emit("done", {})
        return

    workspace_dir = cfg.get("workspace_dir") or "."
    execution_mode = cfg.get("execution_mode", "ask")
    system_prompt = cfg.get("system_prompt") or ""
    if enable_tools:
        system_prompt += (
            f"\n\nCurrent workspace directory: {workspace_dir}. "
            "Use tools when the user asks you to inspect files, check the system, or perform tasks."
        )

    # Load recent conversation history (keep last 24 messages so small local LLMs stay fast)
    history = db.get_messages(conversation_id)[-24:]
    llm_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for h in history:
        if h["role"] in ("user", "assistant"):
            llm_messages.append({"role": h["role"], "content": h["content"]})

    tools = TOOL_SCHEMAS if enable_tools else None
    max_steps = 8

    for _step in range(max_steps):
        emit("thinking", {"provider": provider_cfg.get("label", provider_id), "model": provider_cfg.get("model", "")})
        try:
            resp = chat_completion(
                provider_cfg=provider_cfg,
                messages=llm_messages,
                tools=tools,
                temperature=float(cfg.get("temperature", 0.3)),
                max_tokens=int(cfg.get("max_tokens", 2048)),
            )
        except ProviderError as exc:
            emit("error", {"message": str(exc)})
            emit("done", {})
            return

        content = resp.get("content") or ""
        tool_calls = resp.get("tool_calls") or []
        if enable_tools and not tool_calls:
            tool_calls = _extract_fallback_tool_call(content)

        if not tool_calls:
            # Final assistant answer
            db.add_message(
                conversation_id,
                "assistant",
                content,
                meta={"provider": provider_id, "model": provider_cfg.get("model", "")},
            )
            emit("assistant_message", {"content": content})
            emit("done", {})
            return

        # Record assistant tool-call message in LLM context
        llm_messages.append({"role": "assistant", "content": content, "tool_calls": tool_calls})

        for tc in tool_calls:
            tname = tc["name"]
            targs = tc.get("arguments") or {}
            tid = tc.get("id") or str(uuid.uuid4())[:8]

            needs_approval = execution_mode != "auto" and not is_read_only_tool(tname)
            approved = True

            if needs_approval:
                approval_id = str(uuid.uuid4())
                emit(
                    "approval_required",
                    {
                        "approval_id": approval_id,
                        "tool_id": tid,
                        "name": tname,
                        "arguments": targs,
                    },
                )
                approved = _wait_for_approval(approval_id)
            else:
                emit("tool_start", {"tool_id": tid, "name": tname, "arguments": targs})

            if approved:
                result = execute_tool(tname, targs, workspace_dir)
                status = "completed"
            else:
                result = "User denied permission to run this action."
                status = "denied"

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
                meta={"name": tname, "arguments": targs, "status": status},
            )
            llm_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tid,
                    "name": tname,
                    "content": result,
                }
            )

    # If max_steps reached, wrap up
    final_msg = "Reached the maximum number of tool steps for this turn. Let me know if you want me to continue."
    db.add_message(conversation_id, "assistant", final_msg)
    emit("assistant_message", {"content": final_msg})
    emit("done", {})
