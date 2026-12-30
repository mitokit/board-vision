#!/usr/bin/env bash
# Run ON the Pi, from the folder containing chess_clock.py:   bash setup.sh
# Installs dependencies, enables the GPIO3 shutdown button, and installs a
# systemd service so the clock starts at boot and restarts if it ever crashes.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"

sudo apt update
sudo apt install -y python3-pygame python3-gpiozero python3-lgpio

# Shutdown/wake button on GPIO3 (physical pin 5), handled by the OS
CFG=/boot/firmware/config.txt
[ -f "$CFG" ] || CFG=/boot/config.txt
grep -q '^dtoverlay=gpio-shutdown' "$CFG" || echo 'dtoverlay=gpio-shutdown' | sudo tee -a "$CFG" >/dev/null

sudo tee /etc/systemd/system/chess-clock.service >/dev/null <<EOF
[Unit]
Description=Four-board chess clock
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$DIR
Environment=SDL_VIDEODRIVER=kmsdrm
Environment=SDL_AUDIODRIVER=dummy
ExecStart=/usr/bin/python3 $DIR/chess_clock.py
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable chess-clock
sudo systemctl restart chess-clock
echo
echo "Done. Watch it with:  journalctl -u chess-clock -f"
echo "Web control:          http://$(hostname).local:8080"
echo "(Reboot once so the shutdown-button overlay takes effect.)"
