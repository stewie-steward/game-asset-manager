#!/usr/bin/env bash
# Install Game Asset Manager as a systemd *user* service (starts at boot when linger is enabled).
# usage: deploy/install-user-service.sh [port] [data_dir]
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${1:-8850}"
DATA="${2:-$HOME/.local/share/game-asset-manager}"
if [ ! -x "$HERE/.venv/bin/python" ]; then
  python3 -m venv "$HERE/.venv"
  "$HERE/.venv/bin/pip" install -q -r "$HERE/requirements.txt" gunicorn
fi
mkdir -p "$DATA" "$HOME/.config/systemd/user"
# optional: a token file makes all writes (also ratings) require it: ~/.config/game-asset-manager/env containing GAM_TOKEN=...
cat > "$HOME/.config/systemd/user/game-asset-manager.service" <<EOF
[Unit]
Description=Game Asset Manager
After=network.target

[Service]
WorkingDirectory=$HERE
Environment=GAM_DATA=$DATA
EnvironmentFile=-%h/.config/game-asset-manager/env
ExecStart=$HERE/.venv/bin/gunicorn -w 2 --threads 4 -b 0.0.0.0:$PORT --timeout 300 "gam.app:create_app()"
Restart=on-failure

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now game-asset-manager.service
loginctl enable-linger "$USER" 2>/dev/null || true
echo "running on http://0.0.0.0:$PORT (data in $DATA)"
