#!/usr/bin/env bash
# Mini IA locale : llama.cpp + modèle GGUF quantifié
set -euo pipefail

DIR="${MINI_IA_DIR:-$HOME/mini-ia}"
SRC="$(cd "$(dirname "$0")" && pwd)"
LLAMA_COMMIT="${LLAMA_COMMIT:-9bee005}"
MODEL_URL="${MODEL_URL:-https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/resolve/main/Qwen3.5-0.8B-Q4_K_M.gguf}"

[ "$(id -u)" -ne 0 ] || { echo "Lancez ce script sans sudo : ./install.sh"; exit 1; }
[ "$(getconf LONG_BIT)" = 64 ] || { echo "Il faut Raspberry Pi OS 64 bits."; exit 1; }

echo "== 1/4 Paquets"
sudo apt-get update
sudo apt-get install -y git cmake build-essential curl python3

mkdir -p "$DIR/models" "$DIR/web"
if [ "$SRC" != "$DIR" ]; then
  cp "$SRC/web/index.html" "$DIR/web/"
  cp "$SRC/chat.py" "$DIR/"
fi

echo "== 2/4 Modèle (environ 0,5 Go)"
MODEL="$DIR/models/model.gguf"
if [ ! -f "$MODEL" ]; then
  curl -fL --retry 3 -C - -o "$MODEL.part" "$MODEL_URL"
  [ "$(head -c 4 "$MODEL.part")" = GGUF ] || { echo "Fichier téléchargé invalide."; exit 1; }
  mv "$MODEL.part" "$MODEL"
fi

echo "== 3/4 Compilation de llama.cpp (longue sur un Pi 4)"
if [ ! -d "$DIR/llama.cpp/.git" ]; then
  git clone --filter=blob:none https://github.com/ggml-org/llama.cpp "$DIR/llama.cpp"
fi
git -C "$DIR/llama.cpp" checkout -q "$LLAMA_COMMIT"
cmake -S "$DIR/llama.cpp" -B "$DIR/llama.cpp/build" -DCMAKE_BUILD_TYPE=Release \
  -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_TESTS=OFF \
  -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_OPENSSL=OFF
cmake --build "$DIR/llama.cpp/build" --target llama-server -j 2 ||
  cmake --build "$DIR/llama.cpp/build" --target llama-server -j 1

echo "== 4/4 Service local au démarrage"
if [ ! -f "$DIR/config.env" ]; then
  cat > "$DIR/config.env" <<CONF
# Accès limité au Raspberry Pi : aucune authentification réseau n'est configurée.
HOST=127.0.0.1
PORT=8080
CTX=2048
THREADS=4
CONF
fi
sudo tee /etc/systemd/system/mini-ia.service >/dev/null <<UNIT
[Unit]
Description=Mini IA locale
After=network.target

[Service]
User=$(id -un)
EnvironmentFile=$DIR/config.env
ExecStart=$DIR/llama.cpp/build/bin/llama-server -m $DIR/models/model.gguf --path $DIR/web --host \${HOST} --port \${PORT} -c \${CTX} -t \${THREADS} --parallel 1 --cache-ram 0 --reasoning off
Restart=on-failure
RestartSec=5
MemoryMax=1500M

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable mini-ia
sudo systemctl restart mini-ia

# Lanceur sur le bureau et dans le menu des applications.
DESKTOP_DIR="$HOME/Desktop"
[ -d "$HOME/Bureau" ] && DESKTOP_DIR="$HOME/Bureau"
mkdir -p "$DESKTOP_DIR" "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/mini-ia.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Mini IA locale
Comment=Assistant IA exécuté sur ce Raspberry Pi
Exec=xdg-open http://127.0.0.1:8080
Icon=utilities-terminal
Terminal=false
Categories=Utility;Education;
DESKTOP
cp "$HOME/.local/share/applications/mini-ia.desktop" "$DESKTOP_DIR/Mini-IA-locale.desktop"
chmod +x "$DESKTOP_DIR/Mini-IA-locale.desktop"

echo
echo "Installation terminée. Ouvrez http://127.0.0.1:8080 sur le Raspberry Pi."
