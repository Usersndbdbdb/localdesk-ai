#!/usr/bin/env bash
set -euo pipefail

# Installs lightweight offline faster-whisper STT into an isolated .stt-venv.
# Usage:
#   ./setup-stt.sh                # installs faster-whisper + downloads base.en (~145 MB)
#   ./setup-stt.sh small          # optional multilingual/Hindi model (~460 MB)
#   ./setup-stt.sh --start        # starts local Whisper HTTP server on http://127.0.0.1:5001
#   ./setup-stt.sh --start tiny.en

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$APP_DIR/.stt-venv"
MODELS_DIR="$APP_DIR/stt-models"
START_ONLY=false
MODEL="base.en"

for arg in "$@"; do
  if [ "$arg" = "--start" ]; then
    START_ONLY=true
  else
    MODEL="$arg"
  fi
done

if [ "$START_ONLY" = true ]; then
  if [ ! -x "$VENV_DIR/bin/python" ]; then
    echo "Whisper STT is not installed yet. Run ./setup-stt.sh first."
    exit 1
  fi
  echo "Starting Whisper STT server on http://127.0.0.1:5001 with model '$MODEL'..."
  exec "$VENV_DIR/bin/python" "$APP_DIR/whisper_stt_server.py" --host 127.0.0.1 --port 5001 --model "$MODEL" --download-root "$MODELS_DIR"
fi

mkdir -p "$MODELS_DIR"
if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "Creating isolated Python venv at $VENV_DIR ..."
  python3 -m venv "$VENV_DIR"
fi

echo "Installing lightweight faster-whisper (CPU int8, no CUDA required)..."
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install faster-whisper

echo "Pre-downloading Whisper model '$MODEL' into $MODELS_DIR ..."
"$VENV_DIR/bin/python" -c "
from faster_whisper import WhisperModel
WhisperModel('$MODEL', device='cpu', compute_type='int8', download_root='$MODELS_DIR')
print('Model ready!')
"

echo ""
echo "Offline Whisper STT is ready!"
echo "Start the local STT server with:"
echo "  ./setup-stt.sh --start $MODEL"
echo ""
echo "Then in LocalDesk AI -> Settings -> Voice Input / Speech-to-Text (STT):"
echo "  Select 'Whisper HTTP Server (Recommended Offline)' and click 'Test STT'."
