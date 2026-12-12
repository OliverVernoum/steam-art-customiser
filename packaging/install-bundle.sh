#!/usr/bin/env bash
# Installs the prebuilt Linux/Steam Deck download for this user only (no root, no Python needed).
# Run it from the unpacked folder: ./install.sh   Safe to re-run (updates in place).
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
dest="$data/steamart/app"
apps="$data/applications"

[ -x "$src/SteamArtCustomiser" ] || { echo "Run this from the unpacked SteamArtCustomiser folder." >&2; exit 1; }
if [ "$src" != "$dest" ]; then
    rm -rf "$dest.new"
    mkdir -p "$dest.new"
    cp -a "$src/." "$dest.new/"
    rm -rf "$dest"
    mv "$dest.new" "$dest"
fi

mkdir -p "$apps"
cat > "$apps/steamart.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Steam Art Customiser
Comment=Apply SteamGridDB artwork to your Steam library
Exec="$dest/SteamArtCustomiser"
Terminal=false
Categories=Game;Utility;
EOF
chmod 644 "$apps/steamart.desktop"
echo "Installed. Open 'Steam Art Customiser' from your app menu."
echo "To uninstall: rm -rf \"$dest\" \"$apps/steamart.desktop\""
