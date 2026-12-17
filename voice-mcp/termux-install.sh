#!/data/data/com.termux/files/usr/bin/bash
# Install voice-mcp inside Termux on the Pixel. Idempotent; safe to run again.
# Builds whisper.cpp, downloads ivrit.ai's Hebrew model (about 1.6 GB, over Wi-Fi), sets up autostart.
# Usage: voice-mcp/termux-install.sh
set -euo pipefail
cd "$(dirname "$0")"
HERE=$PWD
WHISPER_TAG=v1.9.6
MODEL_URL=https://huggingface.co/ivrit-ai/whisper-large-v3-turbo-ggml/resolve/main/ggml-model.bin
MODEL=~/voice-data/models/ggml-ivrit-large-v3-turbo.bin

pkg update -y
pkg install -y python ffmpeg git cmake clang make curl

# 1. whisper.cpp (one static binary, no OpenMP: stable on Termux)
if [ ! -x ~/whisper.cpp/build/bin/whisper-cli ]; then
  [ -d ~/whisper.cpp ] || git clone --depth 1 --branch "$WHISPER_TAG" https://github.com/ggml-org/whisper.cpp ~/whisper.cpp
  cmake -S ~/whisper.cpp -B ~/whisper.cpp/build -DGGML_NO_OPENMP=ON -DBUILD_SHARED_LIBS=OFF \
        -DWHISPER_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
  cmake --build ~/whisper.cpp/build -j4 --target whisper-cli
fi

# 2. The Hebrew model (resumes if the download was cut)
mkdir -p ~/voice-data/models
if [ ! -f "$MODEL" ]; then
  curl -L --fail -C - -o "$MODEL.part" "$MODEL_URL"
  size=$(stat -c %s "$MODEL.part")
  if [ "$size" -lt 1500000000 ]; then echo "Model download looks incomplete ($size bytes). Run again to resume."; exit 1; fi
  mv "$MODEL.part" "$MODEL"
fi

# 3. Python side
python -m venv .venv
.venv/bin/pip install -r requirements.txt

# 4. Settings (token is made here and never leaves the phone)
if [ ! -f ~/.voice-mcp.env ]; then
  umask 077
  cat > ~/.voice-mcp.env <<ENV
export MCP_AUTH_TOKEN=$(python -c 'import secrets;print(secrets.token_urlsafe(32))')
# The WhatsApp MCP on this phone: its local address and its token (fill in).
export WA_MCP_URL=
export WA_MCP_TOKEN=
# Leave empty to watch Tom's own "message yourself" chat.
export VOICE_CHAT_JIDS=
export POLL_SECONDS=120
export WHISPER_THREADS=4
# Optional push when a transcript is ready (ntfy topic URL + token). Quiet 20:00-07:00.
export NTFY_URL=
export NTFY_TOKEN=
export QUIET_HOURS=20-7
ENV
fi

# 5. Autostart on boot (needs the Termux:Boot app opened once)
mkdir -p ~/.termux/boot
cat > ~/.termux/boot/30-voice-mcp <<BOOT
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
. ~/.voice-mcp.env
cd $HERE
while true; do .venv/bin/python server.py >> ~/voice-data/server.log 2>&1; sleep 10; done
BOOT
chmod +x ~/.termux/boot/30-voice-mcp
echo "Done. Fill WA_MCP_URL/WA_MCP_TOKEN in ~/.voice-mcp.env, then test:"
echo "  (. ~/.voice-mcp.env && .venv/bin/python server.py --check)"
