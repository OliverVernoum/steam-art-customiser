# Changelog

Each `## vX.Y.Z` section becomes that version's GitHub release notes. Pushing a version bump in `pyproject.toml`
to main publishes the release automatically (see `.github/workflows/release.yml`), so write the section first.

## v1.1.0

**Now downloadable, no Python needed.** Pick your file under Assets:

- **Windows:** `SteamArtCustomiser-1.1.0-Windows-Setup.exe` (installer, no admin needed) or the `-portable.zip`
- **macOS (Apple silicon):** `SteamArtCustomiser-1.1.0-macOS-arm64.zip` (right-click → Open the first time)
- **Linux / Steam Deck:** `SteamArtCustomiser-1.1.0-Linux-x86_64.tar.gz` (unpack, run `./install.sh`)

Step-by-step install and first-run help is in the README under "Download and install".

## v1.0.0

First release: library grid with search and missing-art filter, per-game art browser, one-click apply with backups
and revert, bulk apply, animated art (WebP saved as `.png`), presets, art packs, optional owned games via the Steam
Web API, Steam Deck keyboard navigation and a no-root install script. API keys stay in the OS keychain.
