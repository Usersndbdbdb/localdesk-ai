#!/usr/bin/env bash
set -euo pipefail

# Installs lightweight offline Piper TTS into an isolated .tts-venv (no system Python conflicts).
# Usage:
#   ./setup-tts.sh                         # installs piper-tts[http] + en_US-lessac-medium (~60 MB)
#   ./setup-tts.sh hi_IN-pratham-medium    # installs a custom voice (e.g., Hindi)
#   ./setup-tts.sh --start                 # starts the local Piper HTTP server on 127.0.0.1:5000

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$APP_DIR/.tts-venv"
VOICES_DIR="$APP_DIR/voices"
START_ONLY=false
VOICE="en_US-lessac-medium"

for arg in "$@"; do
  if [ "$arg" = "--start" ]; then
    START_ONLY=true
  else
    VOICE="$arg"
  fi
done

if [ "$START_ONLY" = true ]; then
  if [ ! -x "$VENV_DIR/bin/python" ]; then
    echo "Piper is not installed yet. Run ./setup-tts.sh first."
    exit 1
  fi
  echo "Starting Piper TTS server on http://127.0.0.1:5000 with voice '$VOICE'..."
  exec "$VENV_DIR/bin/python" -m piper.http_server --host 127.0.0.1 --port 5000 --data-dir "$VOICES_DIR" -m "$VOICE"
fi

mkdir -p "$VOICES_DIR"
if [ ! -x "$VENV_DIR/bin/python" ]; then
  PY_BIN=""
  for cand in python3.12 python3.13 python3.14 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c "import sys; raise SystemExit(0 if (3,10) <= sys.version_info[:2] < (3,15) else 1)" >/dev/null 2>&1; then
        PY_BIN="$cand"
        break
      fi
    fi
  done
  if [ -z "$PY_BIN" ]; then
    echo "ERROR: piper-tts requires Python 3.10 to 3.14 (onnxruntime lacks wheels for Python 3.15)."
    exit 1
  fi
  echo "Creating isolated Python venv at $VENV_DIR using $PY_BIN ..."
  "$PY_BIN" -m venv "$VENV_DIR"
fi

echo "Installing lightweight piper-tts[http] ..."
"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/python" -m pip install "piper-tts[http]"

echo "Downloading voice '$VOICE' (~60 MB) into $VOICES_DIR ..."
"$VENV_DIR/bin/python" -m piper.download_voices --data-dir "$VOICES_DIR" "$VOICE"

echo ""
echo "Piper TTS is ready!"
echo "Start the fast local TTS server with:"
echo "  ./setup-tts.sh --start $VOICE"
echo ""
echo "Then in LocalDesk AI -> Settings -> Voice / TTS:"
echo "  Select 'Piper HTTP Server (Offline)' and click 'Test Voice'."
echo "(Or pick 'Piper CLI (Offline)' to run without a background server.)"
