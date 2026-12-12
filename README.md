# steamart - Steam Art Customiser

A small PySide6 desktop app that reads your local Steam library (installed games and non-Steam shortcuts), lets you browse [SteamGridDB](https://www.steamgriddb.com/) artwork, and applies it with one click into Steam's custom-art folder.

## What it does

- Reads installed games (`libraryfolders.vdf` + `appmanifest_*.acf`) and non-Steam shortcuts (`shortcuts.vdf`).
- Browses SteamGridDB art (capsules, wide capsules, heroes, logos, icons).
- One-click apply into `userdata/<id>/config/grid/`, plus bulk apply.
- Backs up whatever it replaces and can revert.
- **Writes only inside `config/grid/` and its own backup folder.** `shortcuts.vdf` and `localconfig.vdf` are read-only to this app.

## Setup and run

Windows:

```
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e .[test]
python -m steamart
```

macOS / Linux:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[test]"
python -m steamart
```

Run tests: `pytest`.
If Steam is in an unusual place, set `STEAMART_STEAM_PATH` to the Steam folder.

## SteamGridDB API key

1. Log in at steamgriddb.com.
2. Open Preferences: https://www.steamgriddb.com/profile/preferences
3. Go to the API section and generate a key.
4. Paste it into the app.

The key is stored in the OS keychain (Windows Credential Manager, macOS Keychain, or Secret Service on Linux). It is never written to files or logs. On Linux without a Secret Service the app will not save it (you would need to paste it each run).

## Grid filenames

| File | Meaning |
|---|---|
| `{appid}p.png` | Portrait capsule, 600x900 |
| `{appid}.png` | Wide capsule, 920x430 (or 460x215) |
| `{appid}_hero.png` | Hero banner |
| `{appid}_logo.png` | Logo |
| `{appid}_icon.png` | Icon |
| `{appid}.json` | Logo position. Written by Steam; we back it up but never generate it |

Source: Steam ROM Manager `artwork-types/available-artwork-types.ts`.

## Non-Steam app ids

- Short id (used in grid filenames): `crc32(exe + appname) | 0x80000000`
- Long id (used by `steam://rungameid/`): `(short << 32) | 0x02000000`
- `shortcuts.vdf` stores the appid as a signed 32-bit integer.
- Modern Steam stores the appid in `shortcuts.vdf`; we prefer that value over the formula.

## Steam must restart

Steam reads custom art at startup, so close Steam before applying, or restart it afterwards, for new art to show. The app's restart button closes Steam (via `steam/process.py`) and relaunches it for you.

## Module guide

- `steam/vdf.py` - parser for Valve's text and binary VDF formats. Needed because Steam stores libraries, shortcuts and settings in VDF. It treats files as untrusted: size, depth and length limits.
- `steam/paths.py` - finds the Steam install (registry, default folders, `STEAMART_STEAM_PATH`) and lists user accounts under `userdata/`.
- `steam/library.py` - lists installed games from library folders and app manifests.
- `steam/shortcuts.py` - reads non-Steam shortcuts and works out their appids.
- `steam/process.py` - detects whether Steam is running and closes/restarts it.
- `artnames.py` - single place that maps (appid, art type) to grid filenames, and finds existing art.
- `sgdb.py` - SteamGridDB API client: search, list art, download with safety checks.
- `apply.py` - copies art into `config/grid/` (single and bulk), with path checks.
- `backup.py` - saves replaced files to the app's backup folder and restores them.
- `secrets.py` - API key storage through the OS keychain via `keyring`.
- `ui/` - PySide6 windows and widgets. Keeps no logic beyond display and wiring.

## Security notes

- **Path traversal:** every write target is resolved and checked to be inside `config/grid/` (or the backup folder); filenames are built from integer ids, never from remote strings.
- **Host allowlist:** downloads only from SteamGridDB hosts over HTTPS; redirects to other hosts are refused.
- **Size caps:** downloads and VDF reads have maximum sizes so a hostile server or file cannot exhaust memory or disk.
- **Magic-byte checks:** downloaded files must really be PNG/JPEG/etc. by their first bytes, not just by extension or Content-Type.
- **Untrusted VDF:** VDF files are user-editable and can be malformed; the parser limits depth and size and raises `VDFError` instead of crashing.
- **API key:** lives in the OS keychain only; no secrets in the repo, files or logs.

## Known uncertainties

- Steam may ignore custom icons for Steam (non-shortcut) games.
- The `librarycache` layout has changed between Steam versions.
- SteamGridDB result sort order is undocumented.
- SteamGridDB rate limits are undocumented.
- Animated art is not supported yet.
- Windows and macOS are not tested in CI.

## Attribution

Artwork comes from [SteamGridDB](https://www.steamgriddb.com/) and belongs to its authors. Link back to each asset's SteamGridDB page and respect the site's terms of use. This project is not affiliated with Valve or SteamGridDB.
