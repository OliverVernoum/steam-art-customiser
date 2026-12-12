#!/usr/bin/env bash
# Per-user install (no root; fine for SteamOS's read-only root fs). Safe to re-run.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
venv="$data/steamart/venv"
apps="$data/applications"

[ -f "$repo/pyproject.toml" ] || { echo "pyproject.toml not found in $repo" >&2; exit 1; }
[ -x "$venv/bin/python" ] || python3 -m venv "$venv"
"$venv/bin/python" -m pip install --upgrade "$repo"

mkdir -p "$apps"
# Reuse the template, swapping in the absolute Exec path.
while IFS= read -r line; do
    case "$line" in Exec=*) printf 'Exec=%s\n' "\"$venv/bin/steamart\"" ;; *) printf '%s\n' "$line" ;; esac
done < "$repo/packaging/steamart.desktop" > "$apps/steamart.desktop"
chmod 644 "$apps/steamart.desktop"
echo "Installed. Launch 'Steam Art Customiser' from the menu, or run: $venv/bin/steamart"
