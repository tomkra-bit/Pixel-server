#!/data/data/com.termux/files/usr/bin/bash
# Install push alerts (ntfy server + watcher) inside Termux on the Pixel. Idempotent.
# Usage: notify/termux-install.sh [public-base-url]   e.g. https://<pixel>.<tailnet>.ts.net:8443
set -euo pipefail
cd "$(dirname "$0")"
HERE=$PWD
BASE_URL=${1:-}
NTFY_HOME=~/.ntfy
NTFY=$NTFY_HOME/bin/ntfy
mkdir -p "$NTFY_HOME/bin" ~/notify-data ~/.termux/boot

pkg install -y python curl tar termux-api

# 1. ntfy server binary (official linux/arm64 release; not a Termux package)
if ! "$NTFY" --help >/dev/null 2>&1; then
  VER=$(curl -fsSL https://api.github.com/repos/binwiederhier/ntfy/releases/latest \
        | python -c 'import json,sys; print(json.load(sys.stdin)["tag_name"].lstrip("v"))')
  TMP=$(mktemp -d)
  curl -fsSL -o "$TMP/ntfy.tgz" "https://github.com/binwiederhier/ntfy/releases/download/v$VER/ntfy_${VER}_linux_arm64.tar.gz"
  tar -xzf "$TMP/ntfy.tgz" -C "$TMP"
  install -m 755 "$TMP/ntfy_${VER}_linux_arm64/ntfy" "$NTFY"
  rm -r "$TMP"
fi
if ! "$NTFY" --help >/dev/null 2>&1; then
  echo "STOP: the ntfy binary does not run in Termux on this phone. Nothing else was changed."
  echo "Tell Tom; the fallback (public ntfy.sh) needs his OK first."
  exit 1
fi
echo "ntfy: $("$NTFY" --help | head -1 || true)"

# 2. server config: localhost only, everything denied unless granted
cat > "$NTFY_HOME/server.yml" <<YML
listen-http: "127.0.0.1:8767"
behind-proxy: true
cache-file: "$NTFY_HOME/cache.db"
cache-duration: "24h"
auth-file: "$NTFY_HOME/user.db"
auth-default-access: "deny-all"
enable-signup: false
${BASE_URL:+base-url: "$BASE_URL"}
YML

# 3. users, topic and token (only on first install; secrets stay in ~/.notify.env)
if [ ! -f ~/.notify.env ]; then
  umask 077
  export NTFY_AUTH_FILE="$NTFY_HOME/user.db"
  TOPIC="pixel-$(python -c 'import secrets;print(secrets.token_hex(4))')"
  APP_PW=$(python -c 'import secrets;print(secrets.token_urlsafe(18))')
  NTFY_PASSWORD="$APP_PW" "$NTFY" user add tom
  "$NTFY" access tom "$TOPIC" read-only
  NTFY_PASSWORD="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')" "$NTFY" user add pixel
  "$NTFY" access pixel "$TOPIC" write-only
  TOKEN=$("$NTFY" token add --label=watcher pixel 2>&1 | grep -o 'tk_[A-Za-z0-9]*' | head -1)
  [ -n "$TOKEN" ] || { echo "STOP: could not create the ntfy token"; exit 1; }
  cat > ~/.notify.env <<ENV
# Push alerts. Secrets: keep this file on the phone only.
export NTFY_URL=http://127.0.0.1:8767
export NTFY_TOPIC=$TOPIC
export NTFY_TOKEN=$TOKEN
# For the ntfy app on Tom's phone: user tom, this password (read it on the phone, don't paste it anywhere else)
export NTFY_APP_PASSWORD=$APP_PW
# Fill these in on the device:
export WA_MCP_URL=          # local WhatsApp MCP URL with its key, e.g. http://127.0.0.1:<port>/mcp?key=...
export VIP=                 # <natalie-jid>@s.whatsapp.net=נטלי
export KEYWORDS=דחוף,תורנות,משמרת
export QUIET=20:00-07:00
export BATTERY_MIN=20
export HEALTH_URLS=print=http://127.0.0.1:8766/mcp
export PREVIEW=1
export PRINT_MCP_DIR=$HERE/../print-mcp
ENV
fi

# 4. watcher venv
python -m venv --system-site-packages .venv
.venv/bin/pip install -q -r requirements.txt

# 5. autostart (Termux:Boot)
cat > ~/.termux/boot/30-ntfy <<BOOT
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
while true; do $NTFY serve --config $NTFY_HOME/server.yml >> ~/notify-data/ntfy.log 2>&1; sleep 10; done
BOOT
cat > ~/.termux/boot/31-notify-watcher <<BOOT
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
sleep 30
[ -f ~/.print-mcp.env ] && . ~/.print-mcp.env
. ~/.notify.env
cd $HERE
while true; do .venv/bin/python watcher.py --loop 600 >> ~/notify-data/watcher.log 2>&1; sleep 30; done
BOOT
chmod +x ~/.termux/boot/30-ntfy ~/.termux/boot/31-notify-watcher
echo "Done. Next: fill WA_MCP_URL and VIP in ~/.notify.env, start both boot scripts (or reboot), then:"
echo "  (. ~/.notify.env && cd $HERE && .venv/bin/python watcher.py --test)"
