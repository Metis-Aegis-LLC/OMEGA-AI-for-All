#!/bin/sh
# Omega Lab inside Flatpak: settings and data live in the app's own folders.
export PYTHONPATH=/app/share/omega-lab
export OMEGA_CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/omega-lab/config.yaml"
export OMEGA_DATA="${XDG_DATA_HOME:-$HOME/.local/share}/omega-lab"
mkdir -p "$(dirname "$OMEGA_CONFIG")" "$OMEGA_DATA"
exec python3 -m omega.launch "$@"
