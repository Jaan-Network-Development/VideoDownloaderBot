#!/usr/bin/env bash
# Run on the VPS as root (Debian/Ubuntu):  sudo bash deploy/install.sh
set -euo pipefail
APP=/opt/videobot
DATA=/var/lib/videobot/upload_downloads

apt-get update
apt-get install -y python3 python3-venv rsync

id videobot &>/dev/null || useradd --system --create-home --shell /usr/sbin/nologin videobot
mkdir -p "$APP" "$DATA"
rsync -a --exclude .venv --exclude downloads --exclude __pycache__ --exclude .git ./ "$APP"/

python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
# Chromium + its system libraries, installed to a shared path
export PLAYWRIGHT_BROWSERS_PATH=/opt/videobot/browsers
"$APP/.venv/bin/playwright" install --with-deps chromium

chown -R videobot:videobot "$APP" /var/lib/videobot
chmod 2775 "$DATA"
grep -q PLAYWRIGHT_BROWSERS_PATH /etc/videobot.env 2>/dev/null || \
  echo 'PLAYWRIGHT_BROWSERS_PATH=/opt/videobot/browsers' >> /etc/videobot.env

install -m 644 deploy/videobot.service /etc/systemd/system/videobot.service
systemctl daemon-reload
systemctl enable --now videobot
echo "Done. Logs: journalctl -u videobot -f"
