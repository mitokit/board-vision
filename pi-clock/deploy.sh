#!/usr/bin/env bash
# Run on your LAPTOP, from the folder with chess_clock.py:
#   bash deploy.sh                      # uses pi@chessclock.local
#   bash deploy.sh david@chessclock.local
# Pushes the latest script and restarts the clock. clock_config.json is NOT
# sent, so time controls set from your phone aren't overwritten.
set -euo pipefail

HOST="${1:-pi@chessclock.local}"

ssh "$HOST" 'mkdir -p ~/chessclock'
[ -f squeeze-clock.html ] || cp ../clock/squeeze-clock.html .   # in the repo the page lives in clock/
rsync -av chess_clock.py button_test.py setup.sh squeeze-clock.html "$HOST":chessclock/
ssh "$HOST" 'sudo systemctl restart chess-clock 2>/dev/null || echo "Service not installed yet: run  cd ~/chessclock && bash setup.sh"'
