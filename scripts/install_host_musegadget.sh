#!/usr/bin/env bash
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Execute com sudo: sudo bash $0"
  exit 1
fi

mkdir -p /var/lib/musegadget /etc/musegadget/commands.d
pip3 install --upgrade pip
pip3 install "musegadget @ git+https://github.com/facebookincubator/muse-gadget-sdk.git#subdirectory=linux"

MUSEGADGET_BIN="$(command -v musegadget)"
echo "Installed: $MUSEGADGET_BIN"

if [ -d /home/rak/muse-iot-gateway/host-musegadget-state ]; then
  cp -f /home/rak/muse-iot-gateway/host-musegadget-state/* /var/lib/musegadget/
  chown -R root:root /var/lib/musegadget
  chmod 700 /var/lib/musegadget
  chmod 600 /var/lib/musegadget/*
  rm -rf /home/rak/muse-iot-gateway/host-musegadget-state
fi

if [ -d /home/rak/muse-iot-gateway/host-commands.d ]; then
  cp -f /home/rak/muse-iot-gateway/host-commands.d/*.json /etc/musegadget/commands.d/
  chmod 644 /etc/musegadget/commands.d/*.json
fi

cat > /etc/systemd/system/musegadget.service <<UNIT
[Unit]
Description=Meta Muse Linux Device SDK (Host Mode)
After=network-online.target bluetooth.service docker.service
Wants=network-online.target

[Service]
Type=simple
Environment=MUSEGADGET_STATE_DIR=/var/lib/musegadget
Environment=MUSEGADGET_COMMANDS_DIR=/etc/musegadget/commands.d
Environment=MUSEGADGET_SOCKET=/run/musegadget/musegadget.sock
RuntimeDirectory=musegadget
ExecStart=${MUSEGADGET_BIN} run --run-as rak
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now musegadget.service
systemctl restart musegadget.service
sleep 4

echo "=== SERVICE STATUS ==="
systemctl is-active musegadget.service
MUSEGADGET_STATE_DIR=/var/lib/musegadget "$MUSEGADGET_BIN" info | sed -E 's/(SDK token:[[:space:]]+).*/\1<present>/'
echo "=== LOGS ==="
journalctl -u musegadget.service -n 20 --no-pager
