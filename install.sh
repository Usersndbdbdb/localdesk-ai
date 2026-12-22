#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$HOME/.local/share/applications"

mkdir -p "$BIN_DIR" "$DESKTOP_DIR"

cat > "$BIN_DIR/localdesk-ai" <<EOF
#!/usr/bin/env bash
exec python3 "$APP_DIR/localdesk.py" "\$@"
EOF
chmod +x "$BIN_DIR/localdesk-ai"
chmod +x "$APP_DIR/localdesk.py"

cat > "$DESKTOP_DIR/localdesk-ai.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LocalDesk AI
Comment=Offline & API-Key AI Assistant for Linux Desktop
Exec=$BIN_DIR/localdesk-ai --open
Terminal=false
Categories=Utility;Development;
EOF

echo "Installed LocalDesk AI!"
echo "  Command: $BIN_DIR/localdesk-ai --open"
echo "  Desktop launcher: $DESKTOP_DIR/localdesk-ai.desktop"
echo "Make sure $BIN_DIR is in your PATH."
