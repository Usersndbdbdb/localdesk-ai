"""Unified LLM provider client (Ollama offline, LM Studio/llama.cpp, OpenAI, Anthropic, Gemini, OpenRouter)."""

from __future__ import annotations

import copy
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any


from backend.logs import log_event, redact_secrets


class ProviderError(Exception):
    """Raised when an LLM provider returns an error or is unreachable."""


def _validate_http_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ProviderError(f"Unsupported URL scheme or host in '{redact_secrets(url)}'. Only http:// and https:// are allowed.")


def _strip_query(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


def _friendly_connection_error(url: str, reason: Any) -> str:
    safe_url = redact_secrets(_strip_query(url))
    text = redact_secrets(str(reason))
    if "10061" in text or "Connection refused" in text or "actively refused" in text:
        parsed = urllib.parse.urlparse(safe_url)
        host = parsed.hostname or "localhost"
        port_part = f":{parsed.port}" if parsed.port else ""
        hint = (
            f"Nothing is listening on {host}{port_part}. "
            "If using Ollama, start it (`ollama serve`, port 11434). "
            "If using LM Studio, start the local server (usually port 1234). "
            "If using a cloud API (Gemini / OpenAI / Anthropic / OpenRouter), select that provider in Settings instead of Custom."
        )
        return f"Connection refused ({safe_url}): {hint}"
    return f"Connection failed ({safe_url}): {text}"


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 120,
    method: str | None = None,
) -> dict[str, Any]:
    _validate_http_url(url)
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
        err_body = redact_secrets(exc.read().decode("utf-8", errors="replace"))
        msg = f"HTTP {exc.code}: {err_body[:800]}"
        log_event("ERROR", "llm", f"HTTP {exc.code} from {_strip_query(url)}", err_body[:800])
        raise ProviderError(msg) from exc
    except urllib.error.URLError as exc:
        msg = _friendly_connection_error(url, exc.reason)
        log_event("ERROR", "llm", msg)
        raise ProviderError(msg) from exc
    except Exception as exc:
        msg = f"Request error: {redact_secrets(str(exc))}"
        log_event("ERROR", "llm", msg)
        raise ProviderError(msg) from exc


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


def test_provider_connection(provider_cfg: dict[str, Any]) -> dict[str, Any]:
    """Quickly verify connectivity and credentials without incurring large token usage."""
    ptype = provider_cfg.get("type", "openai")
    base_url = (provider_cfg.get("base_url") or "").rstrip("/")
    api_key = (provider_cfg.get("api_key") or "").strip()
    model = (provider_cfg.get("model") or "").strip()

    if not base_url:
        return {"ok": False, "message": "Base URL is required."}

    if not provider_cfg.get("offline") and ptype in ("openai", "anthropic", "gemini") and not api_key:
        return {"ok": False, "message": "API key is missing for this cloud provider."}

    try:
        if ptype == "ollama":
            res = list_ollama_models(base_url)
            if not res["online"]:
                return {"ok": False, "message": res.get("error") or "Ollama is unreachable."}
            names = [m["name"] for m in res.get("models", [])]
            if model and names and model not in names:
                return {
                    "ok": True,
                    "message": f"Connected to Ollama ({len(names)} models found). Note: '{model}' is not pulled yet.",
                }
            log_event("INFO", "llm", f"Ollama test OK ({len(names)} models)")
            return {
                "ok": True,
                "message": f"Connected to Ollama ({len(names)} model(s) installed).",
            }

        if ptype == "gemini":
            headers = {"x-goog-api-key": api_key} if api_key else {}
            if model:
                clean_model = model.removeprefix("models/")
                _http_json(
                    f"{base_url}/models/{urllib.parse.quote(clean_model, safe='')}",
                    headers=headers,
                    timeout=12,
                )
                log_event("INFO", "llm", f"Gemini test OK (model: {clean_model})")
                return {"ok": True, "message": f"Connected to Gemini! Model '{clean_model}' is available."}
            data = _http_json(f"{base_url}/models", headers=headers, timeout=12)
            count = len(data.get("models") or [])
            log_event("INFO", "llm", f"Gemini test OK ({count} models)")
            return {"ok": True, "message": f"Connected to Gemini ({count} models accessible)."}

        if ptype == "anthropic":
            if not model:
                return {"ok": False, "message": "Model name is required to test Anthropic."}
            payload = {
                "model": model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
            }
            headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
            _http_json(f"{base_url}/v1/messages", payload=payload, headers=headers, timeout=15)
            log_event("INFO", "llm", f"Anthropic test OK (model: {model})")
            return {"ok": True, "message": f"Connected to Anthropic! Model '{model}' responded."}

        # OpenAI / OpenRouter / llama.cpp / LM Studio / Custom
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        try:
            data = _http_json(f"{base_url}/models", headers=headers, timeout=10)
            count = len(data.get("data") or [])
            log_event("INFO", "llm", f"OpenAI-compatible test OK ({count} models at {_strip_query(base_url)})")
            return {"ok": True, "message": f"Connected! Endpoint reachable ({count} models listed)."}
        except ProviderError as exc:
            # Some OpenAI-compatible servers disable /models; fall back to a 1-token chat ping
            if model and (str(exc).startswith("HTTP 404") or str(exc).startswith("HTTP 405")):
                _http_json(
                    f"{base_url}/chat/completions",
                    payload={
                        "model": model,
                        "messages": [{"role": "user", "content": "ping"}],
                        "max_tokens": 1,
                    },
                    headers=headers,
                    timeout=15,
                )
                return {"ok": True, "message": f"Connected! Model '{model}' responded."}
            raise
    except ProviderError as exc:
        log_event("WARN", "llm", f"Connection test failed for {ptype}: {exc}")
        return {"ok": False, "message": str(exc)}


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
    api_key = (provider_cfg.get("api_key") or "").strip()
    model = (provider_cfg.get("model") or "").strip()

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
            serialized_tcs = []
            for tc in m["tool_calls"]:
                entry: dict[str, Any] = {
                    "id": tc["id"],
                    "type": "function",
                    "function": {
                        "name": tc["name"],
                        "arguments": json.dumps(tc["arguments"]),
                    },
                }
                # Preserve provider extensions (e.g., Gemini thought_signature via OpenAI compat / OpenRouter)
                if tc.get("extra_content"):
                    entry["extra_content"] = tc["extra_content"]
                serialized_tcs.append(entry)
            oai_msgs.append(
                {
                    "role": "assistant",
                    "content": m.get("content") or None,
                    "tool_calls": serialized_tcs,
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
        item: dict[str, Any] = {
            "id": tc.get("id") or str(uuid.uuid4())[:8],
            "name": fn.get("name", ""),
            "arguments": _parse_args(fn.get("arguments")),
        }
        if tc.get("extra_content"):
            item["extra_content"] = copy.deepcopy(tc["extra_content"])
        tool_calls.append(item)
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
    anth_msgs: list[dict[str, Any]] = []
    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m.get("content") or "")
        elif role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": m.get("tool_call_id", "call_0"),
                "content": m.get("content") or "",
            }
            # Group consecutive tool results into a single user turn as Anthropic requires
            if (
                anth_msgs
                and anth_msgs[-1]["role"] == "user"
                and isinstance(anth_msgs[-1]["content"], list)
                and anth_msgs[-1]["content"]
                and anth_msgs[-1]["content"][0].get("type") == "tool_result"
            ):
                anth_msgs[-1]["content"].append(block)
            else:
                anth_msgs.append({"role": "user", "content": [block]})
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
    contents: list[dict[str, Any]] = []

    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m.get("content") or "")
        elif role == "tool":
            fn_resp: dict[str, Any] = {
                "name": m.get("name", "tool"),
                "response": {"result": m.get("content") or ""},
            }
            if m.get("raw_tool_call_id"):
                fn_resp["id"] = m["raw_tool_call_id"]
            fr_part = {"functionResponse": fn_resp}
            # Group parallel tool results into ONE user turn, matching Gemini's strict contract
            if (
                contents
                and contents[-1]["role"] == "user"
                and contents[-1]["parts"]
                and "functionResponse" in contents[-1]["parts"][0]
            ):
                contents[-1]["parts"].append(fr_part)
            else:
                contents.append({"role": "user", "parts": [fr_part]})
        elif role == "assistant" and m.get("gemini_parts"):
            # Preserve exact model parts verbatim (includes thoughtSignature, thought flags, functionCall ids)
            contents.append({"role": "model", "parts": copy.deepcopy(m["gemini_parts"])})
        elif role == "assistant" and m.get("tool_calls"):
            parts: list[dict[str, Any]] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for idx, tc in enumerate(m["tool_calls"]):
                fc: dict[str, Any] = {"name": tc["name"], "args": tc["arguments"]}
                if tc.get("raw_id"):
                    fc["id"] = tc["raw_id"]
                part: dict[str, Any] = {"functionCall": fc}
                sig = tc.get("thought_signature")
                if sig:
                    part["thoughtSignature"] = sig
                elif idx == 0:
                    # Fallback only when replaying synthetic/cross-model tool calls lacking a Gemini signature
                    part["thoughtSignature"] = "skip_thought_signature_validator"
                parts.append(part)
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

    safe_model = urllib.parse.quote(model.removeprefix("models/"), safe="")
    url = f"{base_url}/models/{safe_model}:generateContent"
    headers = {"x-goog-api-key": api_key} if api_key else {}
    res = _http_json(url, payload=payload, headers=headers, timeout=120)
    cand = (res.get("candidates") or [{}])[0]
    raw_parts = (cand.get("content") or {}).get("parts") or []

    text_parts = []
    tool_calls = []
    for p in raw_parts:
        # Skip internal thinking summary parts from visible assistant text while still keeping them in raw_parts
        if "text" in p and not p.get("thought"):
            text_parts.append(p["text"])
        elif "functionCall" in p:
            fc = p["functionCall"]
            raw_id = fc.get("id")
            sig = p.get("thoughtSignature") or p.get("thought_signature")
            tc_entry: dict[str, Any] = {
                "id": raw_id or str(uuid.uuid4())[:8],
                "name": fc.get("name", ""),
                "arguments": _parse_args(fc.get("args")),
            }
            if raw_id:
                tc_entry["raw_id"] = raw_id
            if sig:
                tc_entry["thought_signature"] = sig
            tool_calls.append(tc_entry)

    return {
        "content": "\n".join(text_parts).strip(),
        "tool_calls": tool_calls,
        "gemini_parts": copy.deepcopy(raw_parts) if raw_parts else None,
    }
