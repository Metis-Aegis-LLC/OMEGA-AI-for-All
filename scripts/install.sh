#!/usr/bin/env bash
# Sets up OMEGA in a virtualenv and as a systemd user service. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

[ -f config.yaml ] || { cp config.example.yaml config.yaml; echo "Created config.yaml: fill it in."; }

mkdir -p ~/.config/systemd/user
sed "s#%h/OMEGA-AI-for-All#$(pwd)#g" scripts/omega.service > ~/.config/systemd/user/omega.service
systemctl --user daemon-reload
echo "Installed. Start it when you want it: systemctl --user start omega   (or in a terminal: .venv/bin/python -m omega.server)"
echo "It never starts at boot and never restarts itself; don't enable it."
echo "Check with: .venv/bin/python -m pytest -q && curl -s http://127.0.0.1:8765/api/health"
