"""Unified LLM provider client (Ollama offline, llama.cpp, OpenAI, Anthropic, Gemini, OpenRouter)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from typing import Any


class ProviderError(Exception):
    """Raised when an LLM provider returns an error or is unreachable."""


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 120,
    method: str | None = None,
) -> dict[str, Any]:
    req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers=req_headers,
        method=method or ("POST" if payload is not None else "GET"),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise ProviderError(f"HTTP {exc.code}: {err_body[:500]}") from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"Connection failed ({url}): {exc.reason}") from exc
    except Exception as exc:
        raise ProviderError(f"Request error: {exc}") from exc


def list_ollama_models(base_url: str = "http://127.0.0.1:11434") -> dict[str, Any]:
    """Query local Ollama server for installed models."""
    url = base_url.rstrip("/") + "/api/tags"
    try:
        data = _http_json(url, timeout=3)
        models = [
            {
                "name": m.get("name", ""),
                "size_gb": round(m.get("size", 0) / (1024**3), 2),
                "parameter_size": (m.get("details") or {}).get("parameter_size", ""),
            }
            for m in data.get("models", [])
            if m.get("name")
        ]
        return {"online": True, "models": models}
    except ProviderError as exc:
        return {"online": False, "models": [], "error": str(exc)}


def _parse_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def chat_completion(
    provider_cfg: dict[str, Any],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.3,
    max_tokens: int = 2048,
) -> dict[str, Any]:
    """Send a chat completion request to the configured provider."""
    ptype = provider_cfg.get("type", "openai")
    base_url = (provider_cfg.get("base_url") or "").rstrip("/")
    api_key = provider_cfg.get("api_key") or ""
    model = provider_cfg.get("model") or ""

    if not model:
        raise ProviderError("No model configured for the active provider.")
    if not provider_cfg.get("offline") and ptype in ("openai", "anthropic", "gemini") and not api_key:
        raise ProviderError(
            f"API key is missing for {provider_cfg.get('label', ptype)}. "
            "Open Settings to add your API key, or switch to Ollama for offline use."
        )

    if ptype == "ollama":
        return _call_ollama(base_url, model, messages, tools, temperature, max_tokens)
    if ptype == "anthropic":
        return _call_anthropic(base_url, api_key, model, messages, tools, temperature, max_tokens)
    if ptype == "gemini":
        return _call_gemini(base_url, api_key, model, messages, tools, temperature, max_tokens)
    return _call_openai(base_url, api_key, model, messages, tools, temperature, max_tokens)


def _call_ollama(
    base_url: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    ollama_msgs = []
    for m in messages:
        msg: dict[str, Any] = {"role": m["role"], "content": m.get("content") or ""}
        if m.get("tool_calls"):
            msg["tool_calls"] = [
                {
                    "function": {
                        "name": tc["name"],
                        "arguments": tc["arguments"],
                    }
                }
                for tc in m["tool_calls"]
            ]
        ollama_msgs.append(msg)

    payload: dict[str, Any] = {
        "model": model,
        "messages": ollama_msgs,
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
        },
    }
    if tools:
        payload["tools"] = tools

    try:
        res = _http_json(f"{base_url}/api/chat", payload=payload, timeout=180)
    except ProviderError as exc:
        # Some tiny local models don't support Ollama's native `tools` parameter.
        if tools and ("does not support tools" in str(exc).lower() or "400" in str(exc)):
            payload.pop("tools", None)
            res = _http_json(f"{base_url}/api/chat", payload=payload, timeout=180)
        else:
            raise

    message = res.get("message") or {}
    tool_calls = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        tool_calls.append(
            {
                "id": str(uuid.uuid4())[:8],
                "name": fn.get("name", ""),
                "arguments": _parse_args(fn.get("arguments")),
            }
        )
    return {"content": message.get("content") or "", "tool_calls": tool_calls}


def _call_openai(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    oai_msgs = []
    for m in messages:
        role = m["role"]
        if role == "tool":
            oai_msgs.append(
                {
                    "role": "tool",
                    "tool_call_id": m.get("tool_call_id", "call_0"),
                    "content": m.get("content") or "",
                }
            )
        elif role == "assistant" and m.get("tool_calls"):
            oai_msgs.append(
                {
                    "role": "assistant",
                    "content": m.get("content") or None,
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["arguments"]),
                            },
                        }
                        for tc in m["tool_calls"]
                    ],
                }
            )
        else:
            oai_msgs.append({"role": role, "content": m.get("content") or ""})

    payload: dict[str, Any] = {
        "model": model,
        "messages": oai_msgs,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools

    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    res = _http_json(f"{base_url}/chat/completions", payload=payload, headers=headers, timeout=120)
    choice = (res.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    tool_calls = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        tool_calls.append(
            {
                "id": tc.get("id") or str(uuid.uuid4())[:8],
                "name": fn.get("name", ""),
                "arguments": _parse_args(fn.get("arguments")),
            }
        )
    return {"content": message.get("content") or "", "tool_calls": tool_calls}


def _call_anthropic(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    system_parts = []
    anth_msgs = []
    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m.get("content") or "")
        elif role == "tool":
            anth_msgs.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": m.get("tool_call_id", "call_0"),
                            "content": m.get("content") or "",
                        }
                    ],
                }
            )
        elif role == "assistant" and m.get("tool_calls"):
            blocks: list[dict[str, Any]] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for tc in m["tool_calls"]:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc["name"],
                        "input": tc["arguments"],
                    }
                )
            anth_msgs.append({"role": "assistant", "content": blocks})
        else:
            anth_msgs.append({"role": role, "content": m.get("content") or ""})

    payload: dict[str, Any] = {
        "model": model,
        "messages": anth_msgs,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    if tools:
        payload["tools"] = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "input_schema": t["function"]["parameters"],
            }
            for t in tools
        ]

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    res = _http_json(f"{base_url}/v1/messages", payload=payload, headers=headers, timeout=120)
    text_parts = []
    tool_calls = []
    for block in res.get("content") or []:
        if block.get("type") == "text":
            text_parts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            tool_calls.append(
                {
                    "id": block.get("id") or str(uuid.uuid4())[:8],
                    "name": block.get("name", ""),
                    "arguments": _parse_args(block.get("input")),
                }
            )
    return {"content": "\n".join(text_parts).strip(), "tool_calls": tool_calls}


def _call_gemini(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    system_parts = []
    contents = []
    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m.get("content") or "")
        elif role == "tool":
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "functionResponse": {
                                "name": m.get("name", "tool"),
                                "response": {"result": m.get("content") or ""},
                            }
                        }
                    ],
                }
            )
        elif role == "assistant" and m.get("tool_calls"):
            parts: list[dict[str, Any]] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for tc in m["tool_calls"]:
                parts.append({"functionCall": {"name": tc["name"], "args": tc["arguments"]}})
            contents.append({"role": "model", "parts": parts})
        else:
            g_role = "model" if role == "assistant" else "user"
            contents.append({"role": g_role, "parts": [{"text": m.get("content") or ""}]})

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    if tools:
        payload["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": t["function"]["name"],
                        "description": t["function"]["description"],
                        "parameters": t["function"]["parameters"],
                    }
                    for t in tools
                ]
            }
        ]

    url = f"{base_url}/models/{model}:generateContent?key={api_key}"
    res = _http_json(url, payload=payload, timeout=120)
    cand = (res.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text_parts = []
    tool_calls = []
    for p in parts:
        if "text" in p:
            text_parts.append(p["text"])
        elif "functionCall" in p:
            fc = p["functionCall"]
            tool_calls.append(
                {
                    "id": str(uuid.uuid4())[:8],
                    "name": fc.get("name", ""),
                    "arguments": _parse_args(fc.get("args")),
                }
            )
    return {"content": "\n".join(text_parts).strip(), "tool_calls": tool_calls}
