#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$HOME/Raspberry-Store"
mkdir -p "$APP_DIR"
cp "$(dirname "$0")/main.py" "$APP_DIR/main.py"
chmod +x "$APP_DIR/main.py"

DESKTOP_DIR="$HOME/Desktop"
if [ ! -d "$DESKTOP_DIR" ]; then
  DESKTOP_DIR="$HOME/Bureau"
fi
mkdir -p "$DESKTOP_DIR"

cat > "$DESKTOP_DIR/Raspberry Store.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Raspberry Store
Comment=Installer et gérer des applications web
Exec=python3 "$APP_DIR/main.py"
Icon=applications-other
Terminal=false
Categories=Utility;
EOF
chmod +x "$DESKTOP_DIR/Raspberry Store.desktop"

echo "Raspberry Store est installé."
echo "Lance-le depuis le bureau ou avec : python3 \"$APP_DIR/main.py\""
