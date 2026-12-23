# LocalDesk AI

An ultra-lightweight (~25 MB RAM, zero external Python dependencies) AI assistant for **Linux & Windows Desktop** that supports:
- **Offline Local LLMs** via **Ollama** or **LM Studio / llama.cpp** (ideal for 12 GB RAM PCs)
- **Cloud API Keys**: **OpenAI**, **Anthropic (Claude)**, **Google Gemini** (with full `thoughtSignature` tool-calling support), **OpenRouter**, or any **Custom OpenAI-Compatible** endpoint
- **Chat + Real Desktop Work**: Launches desktop software, files, folders, and websites non-blockingly (`open_app` — supports Windows aliases, Registry App Paths, Start Menu `.lnk` shortcuts, Store/UWP apps, plus Linux `PATH`/`.desktop`), reads/writes files inside allowed directories, lists/searches directories, checks system specs (Linux `/proc/meminfo` & Windows `GlobalMemoryStatusEx`), and runs shell commands (`bash` on Linux/macOS, PowerShell on Windows) — with **mandatory approval on every shell command** (`safe` / `restricted` / `privileged` risk badges) and **Ask** or **Auto-Run** mode for non-shell tools.
- **Persistent Tasks & Configurable Tool Steps**: SQLite-backed `tasks` table (`manage_task` / `list_tasks` tools) survives app restarts and chat deletion, tracking status, plan, completed/pending steps, errors, retries, and required approvals. View/filter/clear tasks from the top-bar **Tasks** panel, and adjust **Max Tool Steps per Turn (1–50)** in **Settings → Advanced**.
- **Polished Web UI, Auth & Dedicated `/settings` Page**: Password-protected `/login` (first-run setup or sign-in), Clear Chat / Clear All dialogs, chat search, full-page `/settings` for API keys (replace-only masked storage + re-auth), providers, TTS, STT, advanced options, **Security** (`/settings#security`), **Password & Session** (`/settings#account`) & **Logs Viewer** (`/settings#logs` with level/source/search filters, auto-refresh, copy/download `.log`, clear & automatic secret redaction), copy buttons for replies & code blocks, Stop button, gzip/ETag caching, and responsive light/dark design.

## Quick Start

### Linux
```bash
git clone https://github.com/Usersndbdbdb/localdesk-ai.git
cd localdesk-ai
./install.sh
localdesk-ai --open
```

### Windows
Double-click `start-windows.bat`, or run in PowerShell / CMD:
```powershell
git clone https://github.com/Usersndbdbdb/localdesk-ai.git
cd localdesk-ai
python localdesk.py --open
```

## Security & Authentication

- **Auth required on `/api/*` (independent of `Origin`)**: Only `/login`, `/style.css`, `/api/health` (minimal `{"status":"ok"}`), and `/api/auth/*` bootstrap routes are unauthenticated. Full host/RAM specs require authentication via `GET /api/system`.
  - **Browser login**: On first launch, visit `/login` to create an admin password (min 8 chars, stored in `auth.json` as salted PBKDF2-HMAC-SHA256 with `0600` permissions).
  - **Headless setup**: Run `python3 localdesk.py --setup-password` to prompt securely via `getpass` before starting.
  - **API token**: Set `LOCALDESK_API_TOKEN` in the environment and send `Authorization: Bearer <token>`.
- **Remote access (`--allow-remote`)**: LocalDesk refuses to bind to any non-loopback `--host` (e.g. `0.0.0.0`) unless authentication is configured **and** `--allow-remote` is passed. Always put remote instances behind a **TLS reverse proxy** (Caddy/nginx) and configure `trusted_hosts` and `trusted_origins` in **Settings → Security**. Unexpected `Host` headers and mismatched `Origin` headers are rejected with `403`.
- **Replace-only API keys & re-authentication**: `/api/config/reveal` has been removed and there is no **Show** reveal button for saved keys. Keys in `~/.local/share/localdesk-ai/config.json` (`0600` on Linux/macOS) are masked only — paste a new key to replace or click **Remove**. Replacing/clearing keys or modifying security settings requires `current_password` re-authentication (skipped only when signed in with `LOCALDESK_API_TOKEN`).
- **Allowed-path policy & symlink safety**: File tools (`list_dir`, `read_file`, `write_file`, `search_files`, `read_screen` image target, and local `open_app` paths) default strictly to `workspace_dir`. Add extra roots under **Settings → Security → Allowed Directories**. Traversal (`..`), symlinks escaping allowed roots (plus POSIX `O_NOFOLLOW`), and sensitive files (`config.json`, `auth.json`, `localdesk.log*`, `history.db*`, `.ssh`, `.gnupg`, `.aws`, `.env`, `/etc/shadow`, `/etc/sudoers`, Windows `SAM`/`SYSTEM`) are blocked.
- **Mandatory shell approval & risk tiers**: Every `run_shell` call requires explicit approval in the UI — even when execution mode is `auto`. Approval cards display a color-coded risk badge and reason:
  - **`safe`**: strictly read-only inspection without pipes to shells, redirection, or command substitution.
  - **`restricted`**: file mutations, scripts (`python`/`node`/PowerShell), git pushes/resets, or downloads.
  - **`privileged`**: `sudo`/elevation, destructive wipes, package installs, firewall/registry edits, or piped remote scripts — **blocked unless explicitly enabled** in **Settings → Security → Allow Privileged Shell Commands**.
  - Secret env vars (`LOCALDESK_API_TOKEN`, `*_API_KEY`, `*_SECRET`, `*_TOKEN`, `*_PASSWORD`, `OPENAI_*`, `ANTHROPIC_*`, `GEMINI_*`, `GOOGLE_API_KEY`) are scrubbed from shell subprocesses.
- **Restricted service account**:
  - **Linux**: Use the hardened [`deploy/localdesk-ai.service`](deploy/localdesk-ai.service) systemd template running as non-root user `localdesk` (`NoNewPrivileges=true`, `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp=true`, `MemoryMax=512M`, `CPUQuota=100%`, `ReadWritePaths=/var/lib/localdesk-ai`, `EnvironmentFile=-/etc/localdesk-ai.env`).
  - **Windows**: Run LocalDesk AI under a **standard (non-Administrator) Windows account** rather than an elevated prompt, with `%LOCALAPPDATA%\localdesk-ai` accessible only to that account.

## 12 GB RAM / Intel i3 Optimization Guide

- **Recommended offline Ollama models**:
  - **Fastest & Lightest (~2.0 GB RAM)**: `ollama pull qwen2.5:3b` or `ollama pull llama3.2:3b`
  - **Best for Coding & Tool Work (~4.7 GB RAM)**: `ollama pull qwen2.5-coder:7b`
  - Tune CPU threads for dual/quad-core Intel i3 CPUs with `OLLAMA_NUM_THREADS=4` (or `2` on 2-core chips) to avoid thrashing UI responsiveness.
- **Offline Whisper STT**: Use `tiny.en` (~75 MB) or `base.en` (~145 MB) with CPU `int8` quantization (`--compute-type int8`).
- **Built-in server defaults** (adjustable in **Settings → Security → Concurrency & Rate Limits**):
  - `max_workers=12`, `max_queue_size=24` (returns `503` + `Retry-After` when saturated instead of exhausting RAM)
  - `max_chat_global=2`, `max_active_per_client=4`, `max_heavy_media_global=1` (serializes CPU-heavy OCR/STT/TTS jobs)
  - Rate limits: `rate_limit_rpm=120`, `auth_rate_limit_rpm=10`, `chat_rate_limit_rpm=20` (returns `429` + `Retry-After`)
  - SQLite tuned with `WAL`, `synchronous=NORMAL`, `busy_timeout=5000`, `cache_size=-8000` (~8 MB cap); in-memory sessions (stored as SHA-256 digests) are capped at 64; `read_file` streams up to 2 MB / 12,000 chars and `run_shell` caps output at 6,000 chars.

Open **Settings & API Keys** to switch providers, paste masked API keys, or click **Test Connection**.

## Voice / Text-to-Speech (TTS) Setup

LocalDesk AI supports **5 TTS modes** (enable **Voice** in the top bar for auto-speak, or click **Speak** on any reply):

1. **Browser Built-in (Default — 0 MB, Instant Offline)**
   - Works immediately with zero installation on Linux & Windows.
2. **Piper TTS (Recommended Offline Neural — ~60 MB voice, ~100–300 MB RAM, fast CPU)**
   - Supports 40+ languages including English & Hindi.
   - **Linux:**
     ```bash
     ./setup-tts.sh                     # installs Piper in .tts-venv + en_US-lessac-medium
     ./setup-tts.sh hi_IN-pratham-medium # optional: download a Hindi voice
     ./setup-tts.sh --start             # starts Piper HTTP server on http://127.0.0.1:5000
     ```
   - **Windows:**
     ```cmd
     setup-tts-windows.bat
     setup-tts-windows.bat --start
     ```
   - Then open **Settings → Voice / Text-to-Speech (TTS)**, choose **Piper HTTP Server (Recommended Offline)**, and click **Test Voice**. (Or pick **Piper CLI** if you prefer not to keep the server running.)
3. **Kokoro-82M / OpenAI-Compatible TTS (`http://127.0.0.1:8880/v1`)**
   - Works with a local **Kokoro-FastAPI** server (~300 MB, Apache 2.0, natural 24 kHz voices) or OpenAI's `/v1/audio/speech` endpoint.
4. **Google Gemini 3.8 TTS (`gemini-3.8-flash-lite-tts` / `gemini-3.8-flash-tts`)**
   - Select **Google Gemini 3.8 TTS** in Settings; it automatically reuses your saved Gemini API key.
5. **Indus Pocket TTS (`Indus-Labs/indus-pocket-tts` — Local CPU, Hinglish/Hindi/English)**
   - If you already have `indus-pocket-tts` downloaded, start the included wrapper using the Python environment that has `torch` and `pocket-tts`:
     ```powershell
     python indus_tts_server.py --model-dir "C:\path\to\indus-pocket-tts" --digits en
     ```
   - Then in **Settings → Voice / Text-to-Speech (TTS)**, choose **Piper HTTP Server** (`http://127.0.0.1:5000`), click **Detect Local TTS**, and click **Test Voice**.

## Screen Reading (Offline OCR)

LocalDesk AI can read text directly from your screen, active window, or saved screenshot image using **zero extra Python packages**:
- **Windows (Zero Download):** Uses built-in **`Windows.Media.Ocr.OcrEngine`** + GDI capture via Windows PowerShell 5.1 (DPI-aware; optional Tesseract CLI fallback).
- **Linux / macOS:** Uses **`scrot`** / **`grim`** / **`maim`** / **`gnome-screenshot`** / **`screencapture`** + **`tesseract`**. On Ubuntu/Debian: `sudo apt install tesseract-ocr scrot` (or `grim` on Wayland).
- **Two ways to use it:**
  - Ask Shuma in chat (e.g. *"Read my screen and explain this error"* — runs the approval-gated `read_screen` tool).
  - Click the **Scan Screen** icon button next to the mic (or press `Alt+S`) to extract screen text directly into your message box.
- Check readiness anytime in **Settings → Advanced → Check Screen OCR**.

## Voice Input / Speech-to-Text (STT) Setup

Click the **microphone button** next to the message box (or press `Alt+M`) to talk to LocalDesk AI / Shuma. LocalDesk AI encodes microphone audio to **16 kHz mono WAV** directly in the browser (no `ffmpeg` required on Windows or Linux) and includes **hands-free smart turn detection**:
- **Auto-stop on pause:** Live Web Audio volume/VAD detects when you stop speaking (default `1.5s`, adjustable `0.6s–4.0s` in **Settings → Voice Input**).
- **Smart continuation ("Wait to record more"):** If a paused clip sounds unfinished (e.g. ends with `"and"`, `"because"`, `"um"`, `"..."`, `","`, or `"hey shuma"`), it shows **Sounds unfinished — keep speaking…** and re-opens the mic for a short grace window (`~3.5s`, up to 2 rounds) before auto-sending — with **Send Now** and **Cancel** buttons right above the input bar.

Supported STT modes:

1. **Browser Built-in (Default — 0 MB, Chrome/Edge/Brave)**
   - Works instantly with zero install. On Firefox/Linux (where Web Speech API isn't built in), use **Whisper HTTP Server** or **Gemini 3.5 Transcribe**.
2. **Whisper HTTP Server — `faster-whisper` (Recommended Offline — ~145 MB `base.en`, CPU int8 + Silero VAD)**
   - Runs on `http://127.0.0.1:5001` (separate from TTS on port `5000`).
   - **Linux:**
     ```bash
     ./setup-stt.sh                # installs faster-whisper in .stt-venv + base.en (~145 MB)
     ./setup-stt.sh small          # optional: multilingual/Hindi model (~460 MB)
     ./setup-stt.sh --start        # starts Whisper STT server on http://127.0.0.1:5001
     ```
   - **Windows PowerShell:**
     ```powershell
     .\setup-stt-windows.bat
     .\setup-stt-windows.bat --start
     ```
   - Open **Settings → Voice Input / Speech-to-Text (STT)**, choose **Whisper HTTP Server (Offline — faster-whisper, port 5001)**, and click **Test STT**.
3. **`whisper.cpp` / OpenAI-Compatible STT (`/v1/audio/transcriptions`)**
   - Works with a local `whisper.cpp` server, Groq (`whisper-large-v3-turbo`), or OpenAI (`gpt-4o-mini-transcribe` / `whisper-1`, reuses your saved OpenAI key for `api.openai.com`).
4. **Google Gemini 3.5 Transcribe (`gemini-3.5-transcribe`)**
   - Select **Google Gemini 3.5 Transcribe** in Settings; it automatically reuses your saved Gemini API key.
