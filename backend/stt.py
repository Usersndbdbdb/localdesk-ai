"""Offline and cloud Speech-to-Text (STT) engines for LocalDesk AI."""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

DEFAULT_STT_CONFIG: dict[str, Any] = {
    "engine": "browser",  # "browser" | "whisper_http" | "openai_compat" | "gemini"
    "language": "en",
    "auto_send": False,
    "vad_auto_stop": True,
    "silence_ms": 1500,
    "smart_continue": True,
    "base_url": "http://127.0.0.1:5001/v1",
    "model": "base.en",
    "api_key": "",
}

MAX_AUDIO_BYTES = 16 * 1024 * 1024  # 16 MB raw audio (~8+ minutes of 16 kHz mono WAV)

_INCOMPLETE_FILLER_ONLY = {
    "um",
    "uh",
    "er",
    "ah",
    "hmm",
    "hm",
    "erm",
    "uhh",
    "umm",
    "wait",
    "hold on",
    "just a second",
    "one second",
    "one moment",
    "let me think",
    "hey shuma",
    "ok shuma",
    "okay shuma",
    "shuma",
    "actually",
    "well",
    "so",
}

_INCOMPLETE_TRAILING_WORDS = {
    "and",
    "but",
    "or",
    "nor",
    "so",
    "because",
    "if",
    "unless",
    "although",
    "though",
    "while",
    "when",
    "whenever",
    "where",
    "whereas",
    "since",
    "until",
    "before",
    "after",
    "that",
    "which",
    "who",
    "whom",
    "whose",
    "whether",
    "to",
    "for",
    "of",
    "with",
    "without",
    "about",
    "into",
    "from",
    "by",
    "between",
    "through",
    "during",
    "toward",
    "towards",
    "against",
    "among",
    "around",
    "the",
    "a",
    "an",
    "my",
    "your",
    "his",
    "her",
    "our",
    "their",
    "this",
    "these",
    "those",
    "called",
    "named",
    "like",
    "such",
    "than",
    "um",
    "uh",
    "er",
    "ah",
    "hmm",
    "hm",
    "erm",
    "uhh",
    "umm",
    "in",
    "on",
    "at",
}

_INCOMPLETE_TRAILING_PHRASES = (
    "can you",
    "could you",
    "would you",
    "will you",
    "i want to",
    "i need to",
    "help me",
    "tell me",
    "show me",
    "open the",
    "check the",
    "hold on",
    "wait a",
    "just a",
    "for example",
    "such as",
    "instead of",
    "kind of",
    "sort of",
    "going to",
    "trying to",
    "want to",
    "need to",
    "have to",
)

_COMPLETE_PHRASAL_SUFFIXES = {
    "log in",
    "sign in",
    "zoom in",
    "check in",
    "turn on",
    "switch on",
    "power on",
}


def analyze_utterance_completeness(text: str) -> dict[str, Any]:
    """Fast heuristic deciding whether a paused voice transcript sounds unfinished."""
    raw = str(text or "").strip()
    if not raw:
        return {"incomplete": False, "reason": ""}

    # Explicit trailing continuation punctuation
    if raw.endswith(("...", "…", ",", ";", ":", "-", "—", "–")):
        return {"incomplete": True, "reason": "trailing_punctuation"}

    # Strip trailing period(s) for word checks (Whisper often appends '.' mid-thought)
    had_terminal_q_or_excl = raw.endswith(("?", "!"))
    normalized = re.sub(r"[.!?\s]+$", "", raw).lower()
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return {"incomplete": False, "reason": ""}

    if normalized in _INCOMPLETE_FILLER_ONLY:
        return {"incomplete": True, "reason": "filler_or_wake_phrase"}

    words = re.findall(r"[a-z0-9']+", normalized)
    if not words:
        return {"incomplete": False, "reason": ""}

    # Multi-word questions/exclamations ("Who is that?", "Stop now!") are complete
    if had_terminal_q_or_excl and len(words) >= 2:
        return {"incomplete": False, "reason": ""}

    last_two = " ".join(words[-2:]) if len(words) >= 2 else ""
    if last_two in _COMPLETE_PHRASAL_SUFFIXES:
        return {"incomplete": False, "reason": ""}

    for phrase in _INCOMPLETE_TRAILING_PHRASES:
        if normalized.endswith(phrase):
            return {"incomplete": True, "reason": f"trailing_phrase:{phrase}"}

    if words[-1] in _INCOMPLETE_TRAILING_WORDS:
        return {"incomplete": True, "reason": f"trailing_word:{words[-1]}"}

    return {"incomplete": False, "reason": ""}


class STTError(Exception):
    """Raised when speech transcription fails or the STT backend is unreachable."""


def _find_stt_venv_python() -> Path | None:
    root = Path(__file__).resolve().parent.parent
    for cand in (
        root / ".stt-venv" / "bin" / "python",
        root / ".stt-venv" / "Scripts" / "python.exe",
    ):
        if cand.is_file():
            return cand
    return None


def _http_get_json(url: str, timeout: float = 1.5) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}


def detect_local_stt(
    whisper_url: str = "http://127.0.0.1:5001/v1",
    compat_url: str = "http://127.0.0.1:8080/v1",
) -> dict[str, Any]:
    """Probe local offline STT servers without blocking."""
    venv_py = _find_stt_venv_python()

    def probe(base: str) -> dict[str, Any]:
        clean = base.rstrip("/")
        root_url = clean[:-3] if clean.endswith("/v1") else clean
        online = False
        models: list[str] = []
        for url in (f"{root_url}/health", f"{clean}/models"):
            try:
                data = _http_get_json(url, timeout=1.5)
                online = True
                if isinstance(data, dict):
                    if isinstance(data.get("model"), str) and data["model"]:
                        models.append(data["model"])
                    for item in data.get("data") or []:
                        if isinstance(item, dict) and item.get("id"):
                            models.append(str(item["id"]))
                if models:
                    break
            except Exception:
                continue
        deduped = list(dict.fromkeys(models))[:20]
        return {"online": online, "base_url": base, "models": deduped}

    return {
        "stt_venv": {"installed": bool(venv_py)},
        "whisper_http": probe(whisper_url),
        "openai_compat": probe(compat_url),
        "whisper_models": ["tiny.en", "base.en", "small.en", "tiny", "base", "small"],
        "gemini_models": ["gemini-3.5-transcribe"],
    }


def build_multipart_form(
    fields: dict[str, str],
    files: list[tuple[str, str, str, bytes]],
) -> tuple[bytes, str]:
    """Encode multipart/form-data using pure stdlib.

    files: list of (field_name, filename, content_type, data_bytes)
    """
    boundary = f"----LocalDeskBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, val in fields.items():
        safe_key = key.replace('"', "").replace("\r", "").replace("\n", "")
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{safe_key}"\r\n\r\n'
            f"{val}\r\n".encode("utf-8")
        )
    for field_name, filename, content_type, data in files:
        safe_field = field_name.replace('"', "").replace("\r", "").replace("\n", "")
        safe_file = filename.replace('"', "").replace("\r", "").replace("\n", "")
        safe_ctype = content_type.replace("\r", "").replace("\n", "") or "application/octet-stream"
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{safe_field}"; filename="{safe_file}"\r\n'
            f"Content-Type: {safe_ctype}\r\n\r\n".encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _http_post_json(
    url: str,
    body: bytes,
    content_type: str,
    headers: dict[str, str] | None = None,
    timeout: int = 90,
) -> tuple[str, str]:
    req_headers = {"Content-Type": content_type}
    if headers:
        req_headers.update(headers)
    parsed_check = urllib.parse.urlparse(url)
    if parsed_check.scheme not in ("http", "https") or not parsed_check.hostname:
        raise STTError(f"Unsupported STT URL scheme or host: {url}")
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "application/json").split(";")[0].strip()
            return resp.read().decode("utf-8", errors="replace"), ctype
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        from backend.logs import log_event

        log_event("ERROR", "stt", f"STT HTTP {exc.code} from {parsed_check.netloc}{parsed_check.path}", err_body[:500])
        raise STTError(f"HTTP {exc.code}: {err_body[:500]}") from exc
    except urllib.error.URLError as exc:
        msg = str(exc.reason)
        if "10061" in msg or "Connection refused" in msg or "actively refused" in msg:
            port_part = f":{parsed_check.port}" if parsed_check.port else ""
            err_msg = (
                f"STT server not running at {parsed_check.hostname}{port_part}. "
                "Start your local STT server (`./setup-stt.sh --start` on Linux or `.\\setup-stt-windows.bat --start` on Windows) "
                "or switch STT engine in Settings."
            )
        else:
            err_msg = f"STT connection failed ({url}): {msg}"
        from backend.logs import log_event

        log_event("ERROR", "stt", err_msg)
        raise STTError(err_msg) from exc
    except Exception as exc:
        from backend.logs import log_event

        log_event("ERROR", "stt", f"STT request failed: {exc}")
        raise STTError(f"STT request failed: {exc}") from exc


def _normalize_mime_type(mime_type: str) -> str:
    base = str(mime_type or "audio/wav").split(";")[0].strip().lower()
    if base in ("audio/x-wav", "audio/wave"):
        return "audio/wav"
    if base == "audio/x-m4a":
        return "audio/m4a"
    return base or "audio/wav"


def _extension_for_mime(mime_type: str) -> str:
    mapping = {
        "audio/wav": ".wav",
        "audio/webm": ".webm",
        "audio/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/mp3": ".mp3",
        "audio/mp4": ".mp4",
        "audio/m4a": ".m4a",
        "audio/flac": ".flac",
        "audio/aac": ".aac",
        "audio/opus": ".opus",
    }
    return mapping.get(mime_type, ".wav")


def transcribe_audio(
    stt_cfg: dict[str, Any],
    app_cfg: dict[str, Any],
    audio_bytes: bytes,
    mime_type: str = "audio/wav",
    filename: str | None = None,
    language_override: str | None = None,
) -> dict[str, Any]:
    """Transcribe audio bytes via the configured STT engine. Returns {'text': ..., 'language': ...}."""
    if not audio_bytes:
        raise STTError("Recorded audio was empty. Try speaking a bit louder or longer.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise STTError("Audio clip exceeds the 16 MB limit. Please send a shorter recording.")

    engine = str(stt_cfg.get("engine") or "browser")
    clean_mime = _normalize_mime_type(mime_type)
    raw_fname = (filename or f"recording{_extension_for_mime(clean_mime)}").replace("\\", "/")
    safe_name = Path(raw_fname).name
    if "." not in safe_name:
        safe_name += _extension_for_mime(clean_mime)

    lang_raw = (language_override if language_override is not None else str(stt_cfg.get("language") or "")).strip()
    lang = "" if lang_raw.lower() in ("", "auto", "detect") else lang_raw
    base_url = str(stt_cfg.get("base_url") or "").rstrip("/")
    model = str(stt_cfg.get("model") or "").strip()
    api_key = str(stt_cfg.get("api_key") or "").strip()

    if engine in ("whisper_http", "openai_compat"):
        default_base = "http://127.0.0.1:5001/v1" if engine == "whisper_http" else "https://api.openai.com/v1"
        eff_base = (base_url or default_base).rstrip("/")
        parsed_host = (urllib.parse.urlparse(eff_base).hostname or "").lower()
        is_openai_host = parsed_host == "api.openai.com"
        if not api_key and is_openai_host:
            api_key = str((app_cfg.get("providers") or {}).get("openai", {}).get("api_key") or "").strip()
        if is_openai_host and not api_key:
            raise STTError("API key missing for OpenAI STT. Add your key in Settings -> Speech-to-Text or OpenAI provider.")

        eff_model = model or ("base.en" if engine == "whisper_http" else "gpt-4o-mini-transcribe")
        fields: dict[str, str] = {"model": eff_model, "response_format": "json"}
        if lang:
            # OpenAI/Whisper expect ISO-639-1 like "en" or "hi" rather than "en-IN"
            fields["language"] = lang.split("-")[0].lower()

        body, ctype = build_multipart_form(
            fields=fields,
            files=[("file", safe_name, clean_mime, audio_bytes)],
        )
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        url = f"{eff_base}/audio/transcriptions" if not eff_base.endswith("/audio/transcriptions") else eff_base
        raw_text, resp_ctype = _http_post_json(url, body, content_type=ctype, headers=headers, timeout=90)
        if "json" in resp_ctype:
            try:
                data = json.loads(raw_text)
                if not isinstance(data, dict):
                    raise STTError("Unexpected JSON structure returned by STT server.")
                text = str(data.get("text") or "").strip()
                comp = analyze_utterance_completeness(text)
                return {
                    "text": text,
                    "language": str(data.get("language") or lang),
                    "incomplete": comp["incomplete"],
                    "incomplete_reason": comp["reason"],
                }
            except json.JSONDecodeError as exc:
                raise STTError("Invalid JSON returned by STT server.") from exc
        text = raw_text.strip()
        comp = analyze_utterance_completeness(text)
        return {
            "text": text,
            "language": lang,
            "incomplete": comp["incomplete"],
            "incomplete_reason": comp["reason"],
        }

    if engine == "gemini":
        eff_base = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        parsed_host = (urllib.parse.urlparse(eff_base).hostname or "").lower()
        is_google_host = parsed_host == "generativelanguage.googleapis.com"
        if not api_key and is_google_host:
            api_key = str((app_cfg.get("providers") or {}).get("gemini", {}).get("api_key") or "").strip()
        if not api_key and is_google_host:
            raise STTError(
                "Gemini API key missing. Add your Gemini API key in Settings -> Model Providers or Speech-to-Text."
            )
        eff_model = (model or "gemini-3.5-transcribe").removeprefix("models/")
        b64_audio = base64.b64encode(audio_bytes).decode("ascii")
        payload = {
            "model": eff_model,
            "input": [
                {
                    "type": "audio",
                    "data": b64_audio,
                    "mime_type": clean_mime,
                }
            ],
        }
        headers = {"x-goog-api-key": api_key} if api_key else {}
        raw_text, _ = _http_post_json(
            f"{eff_base}/interactions",
            json.dumps(payload).encode("utf-8"),
            content_type="application/json",
            headers=headers,
            timeout=90,
        )
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise STTError("Invalid JSON returned by Gemini Transcribe API.") from exc
        if not isinstance(data, dict):
            raise STTError("Unexpected JSON structure returned by Gemini Transcribe API.")
        if data.get("status") == "failed":
            raise STTError(f"Gemini Transcribe failed: {data.get('error') or 'status failed'}")

        if isinstance(data.get("output_text"), str) and data["output_text"].strip():
            text = data["output_text"].strip()
            comp = analyze_utterance_completeness(text)
            return {
                "text": text,
                "language": lang,
                "incomplete": comp["incomplete"],
                "incomplete_reason": comp["reason"],
            }

        parts: list[str] = []
        for step in data.get("steps") or []:
            if not isinstance(step, dict) or step.get("type") != "model_output":
                continue
            for item in step.get("content") or []:
                if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                    parts.append(str(item["text"]))
        text = " ".join(parts).strip()
        comp = analyze_utterance_completeness(text)
        return {
            "text": text,
            "language": lang,
            "incomplete": comp["incomplete"],
            "incomplete_reason": comp["reason"],
        }

    raise STTError(f"STT engine '{engine}' runs in the browser or is unsupported on the server.")


def _http_get_json_with_headers(url: str, headers: dict[str, str] | None = None, timeout: float = 3.0) -> Any:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise STTError(f"Unsupported URL scheme or host: {url}")
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}


def test_stt_connection(stt_cfg: dict[str, Any], app_cfg: dict[str, Any]) -> dict[str, Any]:
    """Check whether the selected STT engine is reachable and configured."""
    engine = str(stt_cfg.get("engine") or "browser")
    base_url = str(stt_cfg.get("base_url") or "").rstrip("/")
    api_key = str(stt_cfg.get("api_key") or "").strip()

    if engine == "browser":
        return {"ok": True, "message": "Browser Web Speech API needs no server (works in Chrome/Edge)."}

    if engine == "gemini":
        eff_base = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        parsed_host = (urllib.parse.urlparse(eff_base).hostname or "").lower()
        is_google_host = parsed_host == "generativelanguage.googleapis.com"
        if not api_key and is_google_host:
            api_key = str((app_cfg.get("providers") or {}).get("gemini", {}).get("api_key") or "").strip()
        if not api_key and is_google_host:
            return {"ok": False, "message": "Gemini API key missing. Add one in Settings -> Model Providers or STT."}
        try:
            headers = {"x-goog-api-key": api_key} if api_key else {}
            _http_get_json_with_headers(f"{eff_base}/models", headers=headers, timeout=5.0)
            return {"ok": True, "message": f"Gemini Transcribe endpoint reachable at {eff_base}."}
        except Exception as exc:
            return {"ok": False, "message": f"Cannot reach Gemini STT endpoint ({eff_base}): {exc}"}

    if engine in ("whisper_http", "openai_compat"):
        default_base = "http://127.0.0.1:5001/v1" if engine == "whisper_http" else "https://api.openai.com/v1"
        eff_base = (base_url or default_base).rstrip("/")
        parsed_host = (urllib.parse.urlparse(eff_base).hostname or "").lower()
        is_openai_host = parsed_host == "api.openai.com"
        if is_openai_host and not api_key:
            api_key = str((app_cfg.get("providers") or {}).get("openai", {}).get("api_key") or "").strip()
        if is_openai_host and not api_key:
            return {"ok": False, "message": "OpenAI API key missing. Add one in Settings -> Model Providers or STT."}

        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        root_url = eff_base[:-3] if eff_base.endswith("/v1") else eff_base
        probes = [f"{eff_base}/models"] if is_openai_host else [f"{root_url}/health", f"{eff_base}/models"]
        last_err = ""
        for probe_url in probes:
            try:
                data = _http_get_json_with_headers(probe_url, headers=headers, timeout=3.0)
                model = data.get("model") if isinstance(data, dict) else ""
                suffix = f" (model: {model})" if model else ""
                return {"ok": True, "message": f"STT server online at {eff_base}{suffix}."}
            except Exception as exc:
                last_err = str(exc)
                continue
        detail = f" ({last_err})" if last_err and is_openai_host else ""
        return {
            "ok": False,
            "message": (
                f"Cannot reach STT server at {eff_base}{detail}. "
                "Start it with `./setup-stt.sh --start` (Linux) or `.\\setup-stt-windows.bat --start` (Windows)."
            ),
        }

    return {"ok": False, "message": f"Unknown STT engine: {engine}"}
