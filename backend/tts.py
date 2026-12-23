"""Offline and cloud Text-to-Speech (TTS) engines for LocalDesk AI."""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_TTS_CONFIG: dict[str, Any] = {
    "engine": "browser",  # "browser" | "piper_http" | "piper_cli" | "openai_compat" | "gemini"
    "auto_speak": False,
    "voice": "",
    "speed": 1.0,
    "base_url": "http://127.0.0.1:5000",
    "model": "en_US-lessac-medium",
    "api_key": "",
}


class TTSError(Exception):
    """Raised when speech synthesis fails or the TTS backend is unreachable."""


def strip_markdown_for_speech(text: str) -> str:
    """Clean Markdown formatting so TTS reads natural spoken text."""
    s = str(text or "")
    # Replace fenced code blocks with a brief placeholder
    s = re.sub(r"```[\s\S]*?```", " Code block omitted. ", s)
    # Unwrap links: [label](url) -> label
    s = re.sub(r"\[([^\]]+)\]\((?:https?:\/\/|mailto:)[^)]+\)", r"\1", s)
    # Remove raw URLs
    s = re.sub(r"https?://\S+", " link ", s)
    # Remove inline code backticks, bold/italic markers, headings, blockquote prefixes
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"\*([^*\n]+)\*", r"\1", s)
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", s)
    s = re.sub(r"(?m)^\s*>\s?", "", s)
    s = re.sub(r"(?m)^\s*[-*]\s+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:4000]


def _find_piper_cmd() -> list[str] | None:
    """Locate Piper CLI binary or Python module (including .tts-venv if created by setup script)."""
    direct = shutil.which("piper")
    if direct:
        return [direct]

    root = Path(__file__).resolve().parent.parent
    candidates = [
        root / ".tts-venv" / "bin" / "piper",
        root / ".tts-venv" / "Scripts" / "piper.exe",
        root / ".tts-venv" / "bin" / "python",
        root / ".tts-venv" / "Scripts" / "python.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            if "python" in cand.name.lower():
                return [str(cand), "-m", "piper"]
            return [str(cand)]

    try:
        proc = subprocess.run(
            [sys.executable, "-c", "import piper"],
            capture_output=True,
            timeout=3,
        )
        if proc.returncode == 0:
            return [sys.executable, "-m", "piper"]
    except Exception:
        pass
    return None


def _http_get_json(url: str, timeout: float = 1.5) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}


def detect_local_tts(piper_url: str = "http://127.0.0.1:5000", kokoro_url: str = "http://127.0.0.1:8880/v1") -> dict[str, Any]:
    """Probe local offline TTS engines without blocking."""
    piper_cli = _find_piper_cmd()
    piper_http_ok = False
    piper_voices: list[str] = []
    try:
        data = _http_get_json(piper_url.rstrip("/") + "/voices", timeout=1.5)
        piper_http_ok = True
        if isinstance(data, dict):
            piper_voices = sorted(str(k) for k in data.keys())[:50]
        elif isinstance(data, list):
            piper_voices = [str(v) for v in data[:50]]
    except Exception:
        pass

    kokoro_ok = False
    kokoro_voices: list[str] = []
    try:
        data = _http_get_json(kokoro_url.rstrip("/") + "/audio/voices", timeout=1.5)
        kokoro_ok = True
        raw_v = data.get("voices") if isinstance(data, dict) else data
        if isinstance(raw_v, list):
            kokoro_voices = [str(v) for v in raw_v[:60]]
    except Exception:
        pass

    return {
        "piper_cli": {"installed": bool(piper_cli)},
        "piper_http": {"online": piper_http_ok, "base_url": piper_url, "voices": piper_voices},
        "kokoro_http": {"online": kokoro_ok, "base_url": kokoro_url, "voices": kokoro_voices},
        "gemini_voices": ["Kore", "Puck", "Aoede", "Charon", "Fenrir", "Leda", "Zephyr", "Orus"],
        "openai_voices": ["alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer"],
    }


def _http_post_bytes(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: int = 45,
) -> tuple[bytes, str]:
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    parsed_check = urllib.parse.urlparse(url)
    if parsed_check.scheme not in ("http", "https") or not parsed_check.hostname:
        raise TTSError(f"Unsupported TTS URL scheme or host: {url}")
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "audio/wav").split(";")[0].strip()
            return resp.read(), ctype
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        from backend.logs import log_event

        log_event("ERROR", "tts", f"TTS HTTP {exc.code} from {parsed_check.netloc}{parsed_check.path}", err_body[:500])
        raise TTSError(f"HTTP {exc.code}: {err_body[:500]}") from exc
    except urllib.error.URLError as exc:
        msg = str(exc.reason)
        if "10061" in msg or "Connection refused" in msg or "actively refused" in msg:
            port_part = f":{parsed_check.port}" if parsed_check.port else ""
            err_msg = (
                f"TTS server not running at {parsed_check.hostname}{port_part}. "
                "Start your local TTS server (e.g. `./setup-tts.sh --start` for Piper on port 5000) or switch TTS engine in Settings."
            )
        else:
            err_msg = f"TTS connection failed ({url}): {msg}"
        from backend.logs import log_event

        log_event("ERROR", "tts", err_msg)
        raise TTSError(err_msg) from exc
    except Exception as exc:
        from backend.logs import log_event

        log_event("ERROR", "tts", f"TTS request failed: {exc}")
        raise TTSError(f"TTS request failed: {exc}") from exc


def synthesize_speech(
    tts_cfg: dict[str, Any],
    app_cfg: dict[str, Any],
    text: str,
    voice_override: str | None = None,
    speed_override: float | None = None,
) -> tuple[bytes, str]:
    """Synthesize spoken audio using the selected engine. Returns (audio_bytes, mime_type)."""
    clean_text = strip_markdown_for_speech(text)
    if not clean_text:
        raise TTSError("No speakable text provided.")

    engine = str(tts_cfg.get("engine") or "browser")
    voice = (voice_override if voice_override is not None else tts_cfg.get("voice") or "").strip()
    try:
        speed = float(speed_override if speed_override is not None else tts_cfg.get("speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    speed = max(0.5, min(2.0, speed))
    base_url = str(tts_cfg.get("base_url") or "").rstrip("/")
    model = str(tts_cfg.get("model") or "").strip()
    api_key = str(tts_cfg.get("api_key") or "").strip()

    if engine == "piper_http":
        url = (base_url or "http://127.0.0.1:5000")
        payload: dict[str, Any] = {
            "text": clean_text,
            # Piper length_scale: >1 is slower, <1 is faster
            "length_scale": round(1.0 / speed, 3),
        }
        if voice:
            payload["voice"] = voice
        audio, ctype = _http_post_bytes(url, payload, timeout=45)
        if not audio:
            raise TTSError("TTS server returned empty audio.")
        return audio, (ctype if ctype.startswith("audio/") else "audio/wav")

    if engine == "piper_cli":
        cmd_prefix = _find_piper_cmd()
        if not cmd_prefix:
            raise TTSError(
                "Piper CLI is not installed yet. Run `./setup-tts.sh` (Linux) or `.\\setup-tts-windows.bat` (Windows), "
                "or run `pip install piper-tts`."
            )
        voice_model = model or voice or "en_US-lessac-medium"
        root = Path(__file__).resolve().parent.parent
        voices_dir = root / "voices"
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav_path = Path(tf.name)
        try:
            cmd = [*cmd_prefix, "-m", voice_model, "-f", str(wav_path), "--length-scale", f"{1.0 / speed:.3f}"]
            if voices_dir.is_dir() and not Path(voice_model).exists():
                cmd.extend(["--data-dir", str(voices_dir)])
            proc = subprocess.run(
                cmd,
                input=clean_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
            )
            if proc.returncode != 0 or not wav_path.is_file() or wav_path.stat().st_size == 0:
                err = (proc.stderr or proc.stdout or "").strip()[:500]
                raise TTSError(f"Piper failed: {err or 'No audio generated.'}")
            return wav_path.read_bytes(), "audio/wav"
        finally:
            try:
                wav_path.unlink(missing_ok=True)
            except OSError:
                pass

    if engine == "openai_compat":
        eff_base = base_url or "http://127.0.0.1:8880/v1"
        parsed_host = (urllib.parse.urlparse(eff_base).hostname or "").lower()
        is_openai_host = parsed_host == "api.openai.com"
        if not api_key and is_openai_host:
            api_key = str((app_cfg.get("providers") or {}).get("openai", {}).get("api_key") or "").strip()
        if is_openai_host and not api_key:
            raise TTSError("API key missing for OpenAI TTS. Add your key in Settings -> Voice/TTS or OpenAI provider.")
        is_local_kokoro = parsed_host in ("127.0.0.1", "localhost", "::1") and urllib.parse.urlparse(eff_base).port == 8880
        payload = {
            "model": model or ("kokoro" if is_local_kokoro else "tts-1"),
            "input": clean_text,
            "voice": voice or ("af_heart" if is_local_kokoro else "alloy"),
            "response_format": "wav",
            "speed": speed,
        }
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        url = eff_base if eff_base.endswith("/audio/speech") else f"{eff_base}/audio/speech"
        audio, ctype = _http_post_bytes(url, payload, headers=headers, timeout=45)
        if not audio:
            raise TTSError("TTS server returned empty audio.")
        return audio, (ctype if ctype.startswith("audio/") else "audio/wav")

    if engine == "gemini":
        eff_base = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        parsed_host = (urllib.parse.urlparse(eff_base).hostname or "").lower()
        is_google_host = parsed_host == "generativelanguage.googleapis.com"
        if not api_key and is_google_host:
            api_key = str((app_cfg.get("providers") or {}).get("gemini", {}).get("api_key") or "").strip()
        if not api_key and is_google_host:
            raise TTSError(
                "Gemini API key missing. Add your Gemini API key in Settings -> Model Providers or Voice / TTS."
            )
        eff_model = (model or "gemini-3.8-flash-lite-tts").removeprefix("models/")
        eff_voice = voice or "Kore"
        payload = {
            "model": eff_model,
            "input": [
                {
                    "type": "user_input",
                    "content": [
                        {
                            "type": "text",
                            "text": clean_text,
                            "annotations": [{"type": "speech_metadata", "style": "clear, natural, and helpful"}],
                        }
                    ],
                }
            ],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": eff_voice}]},
        }
        headers = {"x-goog-api-key": api_key} if api_key else {}
        raw_bytes, _ = _http_post_bytes(
            f"{eff_base}/interactions",
            payload,
            headers=headers,
            timeout=60,
        )
        try:
            data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise TTSError("Invalid JSON returned by Gemini TTS API.") from exc
        if not isinstance(data, dict):
            raise TTSError("Unexpected JSON structure returned by Gemini TTS API.")

        audio_b64 = None
        mime = "audio/wav"
        for step in data.get("steps") or []:
            if not isinstance(step, dict) or step.get("type") != "model_output":
                continue
            for item in step.get("content") or []:
                if isinstance(item, dict) and item.get("type") == "audio" and item.get("data"):
                    audio_b64 = item["data"]
                    mime = item.get("mime_type") or "audio/wav"
        if not audio_b64:
            raise TTSError("Gemini TTS returned no audio data.")
        try:
            decoded_audio = base64.b64decode(audio_b64)
        except Exception as exc:
            raise TTSError("Gemini TTS returned invalid base64 audio.") from exc
        if not decoded_audio:
            raise TTSError("Gemini TTS returned empty audio.")
        return decoded_audio, mime

    raise TTSError(f"TTS engine '{engine}' runs in the browser or is unsupported on the server.")
