# LocalDesk AI

An ultra-lightweight (~25 MB RAM, zero external Python dependencies) AI assistant for **Linux & Windows Desktop** that supports:
- **Offline Local LLMs** via **Ollama** or **LM Studio / llama.cpp** (ideal for 12 GB RAM PCs)
- **Cloud API Keys**: **OpenAI**, **Anthropic (Claude)**, **Google Gemini** (with full `thoughtSignature` tool-calling support), **OpenRouter**, or any **Custom OpenAI-Compatible** endpoint
- **Chat + Real Desktop Work**: Launches desktop software, files, folders, and websites non-blockingly (`open_app` — supports Windows aliases, Registry App Paths, Start Menu `.lnk` shortcuts, Store/UWP apps, plus Linux `PATH`/`.desktop`), reads/writes files, lists/searches directories, checks system specs (Linux `/proc/meminfo` & Windows `GlobalMemoryStatusEx`), and runs shell commands (`bash` on Linux/macOS, PowerShell on Windows) — with **Ask Before Running (Safe)** approval prompts or **Auto-Run** mode.
- **Persistent Tasks & Configurable Tool Steps**: SQLite-backed `tasks` table (`manage_task` / `list_tasks` tools) survives app restarts and chat deletion, tracking status, plan, completed/pending steps, errors, retries, and required approvals. View/filter/clear tasks from the top-bar **Tasks** panel, and adjust **Max Tool Steps per Turn (1–50)** in **Settings → Advanced**.
- **Polished Web UI & Dedicated `/settings` Page**: Clear Chat / Clear All dialogs, chat search, full-page `/settings` for API keys, providers, TTS, STT, advanced options & **Logs Viewer** (`/settings#logs` with level/source/search filters, auto-refresh, copy/download `.log`, clear & automatic secret redaction), copy buttons for replies & code blocks, Stop button, gzip/ETag caching, and responsive light/dark design.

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

## Recommended Offline Models for a 12 GB RAM PC

Install [Ollama](https://ollama.com):
- **Fastest & Lightest (~2.0 GB RAM)**: `ollama pull qwen2.5:3b` or `ollama pull llama3.2:3b`
- **Best for Coding & Doing Work (~4.7 GB RAM)**: `ollama pull qwen2.5-coder:7b`

Open **Settings & API Keys** to switch providers, paste API keys (saved locally in `~/.local/share/localdesk-ai/config.json` with `0600` permissions on Linux/macOS), click **Show** to inspect a saved key, or click **Test Connection**.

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
