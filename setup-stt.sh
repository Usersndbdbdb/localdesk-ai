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
    echo "ERROR: faster-whisper requires Python 3.10 to 3.14 (onnxruntime lacks wheels for Python 3.15)."
    exit 1
  fi
  echo "Creating isolated Python venv at $VENV_DIR using $PY_BIN ..."
  "$PY_BIN" -m venv "$VENV_DIR"
fi

echo "Installing lightweight faster-whisper (CPU int8, no CUDA required)..."
"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/python" -m pip install faster-whisper

echo "Pre-downloading Whisper model '$MODEL' into $MODELS_DIR ..."
"$VENV_DIR/bin/python" -c "
import sys
from faster_whisper import WhisperModel
WhisperModel(sys.argv[1], device='cpu', compute_type='int8', download_root=sys.argv[2])
print('Model ready!')
" "$MODEL" "$MODELS_DIR"

echo ""
echo "Offline Whisper STT is ready!"
echo "Start the local STT server with:"
echo "  ./setup-stt.sh --start $MODEL"
echo ""
echo "Then in LocalDesk AI -> Settings -> Voice Input / Speech-to-Text (STT):"
echo "  Select 'Whisper HTTP Server (Offline — faster-whisper, port 5001)' and click 'Test STT'."
