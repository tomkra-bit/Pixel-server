#!/data/data/com.termux/files/usr/bin/bash
# Install gemini-web-mcp inside Termux on the Pixel. Idempotent.
set -euo pipefail
cd "$(dirname "$0")"
pkg update -y
pkg install -y python python-pillow clang make libffi openssl
python -m venv --system-site-packages .venv   # reuse Termux's prebuilt Pillow
# curl_cffi's Android support ships as a pre-release (per its PyPI page): try that first.
.venv/bin/pip install --upgrade --pre curl_cffi
.venv/bin/pip install -r requirements.txt
mkdir -p ~/gemini-data ~/.termux/boot
# Autostart on boot (needs the Termux:Boot app opened once).
cat > ~/.termux/boot/10-gemini-web-mcp <<BOOT
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
. ~/.gemini-mcp.env
cd $PWD
while true; do .venv/bin/python server.py >> ~/gemini-data/server.log 2>&1; sleep 10; done
BOOT
chmod +x ~/.termux/boot/10-gemini-web-mcp
[ -f ~/.gemini-mcp.env ] || { umask 077; printf 'export MCP_AUTH_TOKEN=%s\nexport PUBLIC_URL=\n' "$(python -c 'import secrets;print(secrets.token_urlsafe(32))')" > ~/.gemini-mcp.env; }
echo "Done. Put cookies in ~/gemini-data/cookies.json, set PUBLIC_URL in ~/.gemini-mcp.env, then reboot or run the boot script."
