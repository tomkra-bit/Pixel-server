#!/data/data/com.termux/files/usr/bin/bash
# Install print-mcp inside Termux on the Pixel. Idempotent.
# Usage: print-mcp/termux-install.sh [printer-ip]
set -euo pipefail
cd "$(dirname "$0")"
pkg update -y
pkg install -y python python-pillow ghostscript
python -m venv --system-site-packages .venv   # reuse Termux's prebuilt Pillow
.venv/bin/pip install -r requirements.txt
mkdir -p ~/print-data ~/.termux/boot
if [ ! -f ~/.print-mcp.env ]; then
  umask 077
  printf 'export MCP_AUTH_TOKEN=%s\nexport PRINTER_URI=%s\nexport MAX_PAGES=30\n' \
    "$(python -c 'import secrets;print(secrets.token_urlsafe(32))')" \
    "${1:+ipp://$1/ipp/print}" > ~/.print-mcp.env
fi
# Autostart on boot (needs the Termux:Boot app opened once).
cat > ~/.termux/boot/20-print-mcp <<BOOT
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
. ~/.print-mcp.env
cd $PWD
while true; do .venv/bin/python server.py >> ~/print-data/server.log 2>&1; sleep 10; done
BOOT
chmod +x ~/.termux/boot/20-print-mcp
echo "Done. Check PRINTER_URI in ~/.print-mcp.env, then test: (. ~/.print-mcp.env && .venv/bin/python server.py --check)"
