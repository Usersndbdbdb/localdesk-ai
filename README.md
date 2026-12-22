# LocalDesk AI

A ultra-lightweight (~25 MB RAM, zero external Python dependencies) AI assistant for **Linux Desktop** that supports:
- **Offline Local LLMs** via **Ollama** or **llama.cpp / LM Studio** (ideal for 12 GB RAM PCs)
- **Cloud API Keys**: **OpenAI**, **Anthropic (Claude)**, **Google Gemini**, **OpenRouter**, or any **Custom OpenAI-Compatible** endpoint
- **Chat + Real Desktop Work**: Reads/writes files, lists/searches directories, checks system specs, and runs shell commands — with an **Ask Before Running (Safe)** approval mode or **Auto-Run** mode.

## Quick Start (Linux)

```bash
cd localdesk-ai
python3 localdesk.py --open
```

Or install as a Linux desktop app & command:
```bash
./install.sh
localdesk-ai --open
```

## Recommended Offline Models for a 12 GB RAM Linux PC

Install [Ollama](https://ollama.com):
```bash
curl -fsSL https://ollama.com/install.sh | sh
```

Pick a lightweight quantized model that leaves plenty of RAM for your OS & browser:
- **Fastest & Lightest (~2.0 GB RAM)**:
  ```bash
  ollama pull qwen2.5:3b
  ```
- **Great General / Chat (~2.0 GB RAM)**:
  ```bash
  ollama pull llama3.2:3b
  ```
- **Best for Coding & Doing Work (~4.7 GB RAM, fits comfortably in 12 GB)**:
  ```bash
  ollama pull qwen2.5-coder:7b
  ```

Open **Settings & API Keys** in the LocalDesk AI sidebar to switch between **Offline Ollama** and **API Key** providers anytime. API keys are saved locally with `0600` permissions in `~/.local/share/localdesk-ai/config.json`.
