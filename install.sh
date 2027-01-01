#!/usr/bin/env bash
set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/esteduo77/raspberry-store/main"
APP_DIR="$HOME/Raspberry-Store"
mkdir -p "$APP_DIR"

echo "Vérification du composant de fenêtre des applications..."
if ! python3 -c "import webview" >/dev/null 2>&1; then
  echo "Installation de python3-webview (moteur de fenêtre intégré)..."
  sudo apt update
  sudo apt install -y python3-webview
fi

echo "Téléchargement de Raspberry Store..."
if command -v curl >/dev/null 2>&1; then
  curl -fL --retry 3 "$REPO_RAW/main.py" -o "$APP_DIR/main.py.tmp"
elif command -v wget >/dev/null 2>&1; then
  wget -O "$APP_DIR/main.py.tmp" "$REPO_RAW/main.py"
else
  echo "Erreur : installe curl ou wget, puis relance cette commande."
  exit 1
fi

mv "$APP_DIR/main.py.tmp" "$APP_DIR/main.py"
chmod +x "$APP_DIR/main.py"

# Module de diagnostic ARM, historique et maintenance des applications.
if command -v curl >/dev/null 2>&1; then
  curl -fL --retry 3 "$REPO_RAW/catalog_intelligence.py" -o "$APP_DIR/catalog_intelligence.py.tmp"
else
  wget -O "$APP_DIR/catalog_intelligence.py.tmp" "$REPO_RAW/catalog_intelligence.py"
fi
mv "$APP_DIR/catalog_intelligence.py.tmp" "$APP_DIR/catalog_intelligence.py"

# Installateur Windows via Wine (module chargé uniquement pour les fichiers EXE/MSI).
if command -v curl >/dev/null 2>&1; then
  curl -fL --retry 3 "$REPO_RAW/windows_apps.py" -o "$APP_DIR/windows_apps.py.tmp"
else
  wget -O "$APP_DIR/windows_apps.py.tmp" "$REPO_RAW/windows_apps.py"
fi
mv "$APP_DIR/windows_apps.py.tmp" "$APP_DIR/windows_apps.py"

echo "Installation de l'icône Raspberry Store..."
if command -v curl >/dev/null 2>&1; then
  curl -fL --retry 3 "$REPO_RAW/assets/raspberry-store-icon.svg" -o "$APP_DIR/raspberry-store-icon.svg"
else
  wget -O "$APP_DIR/raspberry-store-icon.svg" "$REPO_RAW/assets/raspberry-store-icon.svg"
fi

DESKTOP_DIR="$HOME/Desktop"
if [ ! -d "$DESKTOP_DIR" ]; then
  DESKTOP_DIR="$HOME/Bureau"
fi
mkdir -p "$DESKTOP_DIR"

cat > "$DESKTOP_DIR/Raspberry Store.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Raspberry Store
Comment=Installer et gérer des applications
Exec=python3 "$APP_DIR/main.py"
Icon=$APP_DIR/raspberry-store-icon.svg
Terminal=false
Categories=Utility;
EOF
chmod +x "$DESKTOP_DIR/Raspberry Store.desktop"

echo
echo "Raspberry Store est installé !"
echo "Tu peux le lancer depuis l'icône sur le bureau."
echo "Ou avec : python3 \"$APP_DIR/main.py\""
