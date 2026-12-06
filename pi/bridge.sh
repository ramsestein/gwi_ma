#!/usr/bin/env bash
# BIS bridge on the Pi: runs `python -m src.bridge.cli` with the repo's venv.
#
#   ~/gwi_ma/pi/bridge.sh setup     assign the adapters, plugging them in one at a time
#   ~/gwi_ma/pi/bridge.sh start     start the bridge with that assignment
#   ~/gwi_ma/pi/bridge.sh show      the assignment and where each adapter is now
#   ~/gwi_ma/pi/bridge.sh check     is the BIS sending binary, ASCII or nothing?
#
# From the PC (-t because it asks questions):
#   ssh -t bisbridge ~/gwi_ma/pi/bridge.sh setup
# To keep it running after closing SSH, inside tmux (Ctrl+B then D to leave it running;
# the same command attaches to it again):
#   ssh -t bisbridge tmux new -A -s puente ~/gwi_ma/pi/bridge.sh start
set -euo pipefail
cd "$(dirname "$0")/.."
exec venv/bin/python -m src.bridge.cli "$@"
