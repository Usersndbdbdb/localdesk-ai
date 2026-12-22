# LocalDesk AI

An ultra-lightweight (~25 MB RAM, zero external Python dependencies) AI assistant for **Linux & Windows Desktop** that supports:
- **Offline Local LLMs** via **Ollama** or **LM Studio / llama.cpp** (ideal for 12 GB RAM PCs)
- **Cloud API Keys**: **OpenAI**, **Anthropic (Claude)**, **Google Gemini** (with full `thoughtSignature` tool-calling support), **OpenRouter**, or any **Custom OpenAI-Compatible** endpoint
- **Chat + Real Desktop Work**: Reads/writes files, lists/searches directories, checks system specs (Linux `/proc/meminfo` & Windows `GlobalMemoryStatusEx`), and runs shell commands (`bash` on Linux/macOS, PowerShell on Windows) — with **Ask Before Running (Safe)** approval prompts or **Auto-Run** mode.
- **Polished Web UI**: Clear Chat / Clear All dialogs, chat search, API key saved badge with Show/Test/Remove controls (keys stay saved locally in `config.json`), copy buttons for replies & code blocks, Stop button, gzip/ETag caching, and responsive light/dark design.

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
