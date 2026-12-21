# steamart - Steam Art Customiser

A small desktop app (Python 3.12 + PySide6) that reads your local Steam library, lets you browse [SteamGridDB](https://www.steamgriddb.com/) artwork, and applies it into Steam's custom-art folder. Every change is backed up first, so you can undo it.

## Features

- **Library grid** of installed Steam games and non-Steam shortcuts (games you added to Steam by hand). Thumbnails show your custom art, or Steam's own cached art if you have none.
- **Search** box, a **Show** filter (All / Steam installed / Not installed / Non-Steam) and a **Missing capsule art only** filter.
- **Per-game art browser** (double-click a game): tabs for Capsule, Wide, Hero, Logo and Icon; style, size, type (static/animated) and NSFW/humor filters; paging (50 per page); thumbnail previews; author, score and size details; a "View on SteamGridDB" attribution link; **Apply** and **Revert this game**. For non-Steam shortcuts it searches SteamGridDB by name and lets you pick the match.
- **See it in Steam** (in the art browser): previews the selected art on a mock Steam library page beside the game's other art, before anything is written.
- **Coverage badge:** a cover marked e.g. **2/4** has only two of its four library images (capsule, wide, hero, logo). Hover to see which are missing. Complete games show no badge; uninstalled games are never marked.
- **Bulk apply** (toolbar button; dry run, progress bar, cancel): see [Bulk apply](#bulk-apply).
- **Owned games** that are not installed appear too (tooltip "Owned, not installed", shown under Show > Not installed) if you save a Steam Web API key in **Settings**. See [Optional: Steam Web API key](#optional-steam-web-api-key).
- **Backups and revert**: see [Backups](#backups).
- **Restart Steam** button (asks first, then closes Steam cleanly and starts it again).
- **API keys** are kept in your operating system's keychain.

## Download and install (no Python needed)

Get the file for your computer from the [latest release](https://github.com/OliverVernoum/steam-art-customiser/releases/latest), under **Assets**:

| Your computer | Download | Then |
|---|---|---|
| **Windows** | `SteamArtCustomiser-…-Windows-Setup.exe` | Run it and click through. No admin rights needed. It adds a Start menu entry and an uninstaller (Settings > Apps). If Windows SmartScreen says "Windows protected your PC", click **More info**, then **Run anyway**. That appears because the app isn't code-signed (signing certificates cost money). |
| Windows, no install | `SteamArtCustomiser-…-Windows-portable.zip` | Unzip anywhere and run `SteamArtCustomiser.exe` inside the folder. |
| **macOS** | `SteamArtCustomiser-…-macOS-arm64.zip` (Apple silicon M1 and later; Intel Macs: use [from source](#setup-and-run-from-source-for-developers)) | Unzip and drag **SteamArtCustomiser** to Applications. The first time, right-click it and choose **Open**. On newer macOS, if it's blocked, go to System Settings > Privacy & Security and click **Open Anyway**. That's because the app isn't signed by Apple. |
| **Linux / Steam Deck** | `SteamArtCustomiser-…-Linux-x86_64.tar.gz` | Unpack it (on the Deck: Desktop Mode, right-click > Extract), open the folder in a terminal and run `./install.sh`. It needs no root and adds "Steam Art Customiser" to your app menu. |

First run:
1. A welcome screen walks you through it: press **Set up API key…**, then **Get a free key**, and paste the key. You can always change keys later in **Settings**.
2. Pick a game, pick some art, press **Apply**. **Close Steam first**, or use the app's **Restart Steam** button, because Steam overwrites changes made while it is running.
3. Changed your mind? **Revert this game** or **More > Revert all** puts your old art back.

The first time you open a game, its previews are downloaded from SteamGridDB, which can take a few seconds. After that they're cached and load instantly.

**Updates.** Once a day the app asks GitHub whether a newer version exists and offers it. On Windows (installed with the Setup.exe), **Update now** downloads the new installer, checks it against the SHA-256 checksum GitHub publishes for it, runs it and closes the app. Elsewhere, **Download…** opens the release page. Use **More > Check for updates…** any time. To turn the daily check off, set the environment variable `STEAMART_NO_UPDATE_CHECK=1`. The check sends no personal data, only a normal web request to GitHub.

**Steam not found?** The app shows a **Locate Steam folder…** button. Pick your Steam folder once and it is remembered.

**Prefer your system's look?** Set `STEAMART_THEME=system` to turn off the dark theme.

The downloads are built automatically on GitHub's Windows, macOS and Linux machines when a release is published (see `.github/workflows/release.yml`). To build one yourself: install the app and `pyinstaller` in a venv, then run `python packaging/build.py`.

## Setup and run (from source, for developers)

You need Python 3.12 or newer.

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[test]"
python -m steamart
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[test]"
python -m steamart
```

**Linux notes**

- Qt needs some system libraries, for example `libegl1` and `libxkbcommon0` (Debian/Ubuntu: `sudo apt install libegl1 libxkbcommon0`). If the app will not start, the error message names the missing library.
- Saving API keys needs a Secret Service keyring running (GNOME Keyring or KWallet). Without one the app tells you the key cannot be saved securely and does not store it anywhere else.

**Run the tests**

```bash
pytest
QT_QPA_PLATFORM=offscreen pytest   # headless machine / CI, no display needed
```

(On Windows PowerShell: `$env:QT_QPA_PLATFORM="offscreen"; pytest`.)

**Steam in an unusual place?** Use **Locate Steam folder…** on the "Steam not found" screen, or set the `STEAMART_STEAM_PATH` environment variable to your Steam folder. Otherwise the app looks in the registry/default folders (Windows: registry then `C:\Program Files (x86)\Steam`; macOS: `~/Library/Application Support/Steam`; Linux: `~/.steam/steam`, `~/.local/share/Steam`, and the Flatpak folder).

## API keys

### SteamGridDB API key (required for browsing art)

1. Go to [steamgriddb.com](https://www.steamgriddb.com/) and log in.
2. Open Preferences: <https://www.steamgriddb.com/profile/preferences>
3. Open the **API** section and generate a key.
4. In the app, click **Settings** (it also opens the first time you open a game), paste the key and press **Save**. The app checks the key with SteamGridDB straight away. **Get a free key** in the same window opens the right page for you.

### Optional: Steam Web API key

Only needed to list games you own but have not installed. Open **Settings**, press **Get a key** under "Steam Web API key", paste it and press **Save** (**Remove** deletes it). Get one at <https://steamcommunity.com/dev/apikey>. Your Steam profile's **Game details** must be set to **public**, or Steam returns an empty list.

### Where keys live

Keys are stored in the OS keychain (Windows Credential Manager, macOS Keychain, or Secret Service on Linux) through the `keyring` library (`steamart/secrets.py`). They are never written to files or logs, and are never part of this repository.

## How Steam custom art works

Steam looks for custom art in a `grid` folder inside each Steam account's `userdata` folder:

| OS | Folder |
|---|---|
| Windows | `C:\Program Files (x86)\Steam\userdata\<account id>\config\grid\` |
| macOS | `~/Library/Application Support/Steam/userdata/<account id>/config/grid/` |
| Linux | `~/.steam/steam/userdata/<account id>/config/grid/` (or `~/.local/share/Steam/...`) |

`<account id>` is the number-named folder under `userdata/` (the app finds it from `loginusers.vdf`). File names (from Steam ROM Manager's `artwork-types/available-artwork-types.ts`):

| File | Meaning |
|---|---|
| `{appid}p.png` | Portrait capsule, 600x900 |
| `{appid}.png` | Wide capsule, 920x430 (or 460x215) |
| `{appid}_hero.png` | Hero banner at the top of the game page |
| `{appid}_logo.png` | Logo drawn over the hero |
| `{appid}_icon.png` | Icon |
| `{appid}.json` | Logo position. Written by Steam; the app backs it up but never generates it |

- The app only **writes** `.png` and `.jpg`. It recognises the format from the file's first bytes, not the URL.
- **WebP is saved as `.png`.** See [Animated art](#animated-art).
- **Steam must restart** to show changes. If Steam is running when you apply, the app warns and lets you apply anyway; use **Restart Steam** afterwards.

### Non-Steam shortcut ids

- Short id, used in grid file names: `crc32(exe + appname) | 0x80000000`
- Long id (for `steam://rungameid/`): `(short << 32) | 0x02000000`
- `shortcuts.vdf` stores the id as a **signed** 32-bit integer, so the app converts it back to unsigned.
- The stored appid is **preferred** over the formula (the formula is only the fallback if there is none).
- `shortcuts.vdf` is **read-only** to this app. It is never modified.

## Bulk apply

Bulk apply gives every game that is missing art SteamGridDB's top-rated asset. It works in two steps so you stay in control:

**Fill missing art...** (toolbar) opens the same window for items with no art at all: no custom art and none from Steam. It looks art up straight away; nothing is written until you press Apply.

Open it with the **Bulk apply...** toolbar button. Tick which art types to include (Icon is off by default), choose a style, static/animated, NSFW/humor, then:

1. **Preview (dry run)** (`bulk.plan`): asks SteamGridDB what it *would* apply and lists each game, art type, chosen image (score plus a "View" link to its SteamGridDB page) and status. Nothing is downloaded or written.
2. **Apply** (`bulk.run`): downloads and applies the planned art. Each change is backed up first. One failure is recorded in the table and the batch carries on. It is enabled only after a preview found something.

A progress bar shows how far along it is and **Cancel** stops after the current item. If Steam is running, you are asked whether to apply anyway. It covers every game in the grid that has no custom art for the chosen types, including owned-not-installed games. For non-Steam shortcuts it trusts SteamGridDB's first name-search result, so check those in the per-game browser.

## Animated art

Each tab of the art browser, and the bulk tool, has a **Type** filter: *Static* (the default), *Animated* or *Both*.
Presets remember it.

- Animated art on SteamGridDB is animated WebP (new uploads) or APNG (older uploads). Static art stays PNG/JPEG.
- WebP files are saved with a `.png` name (for example `440p.png`). Steam reads the image by its content but only
  looks for `.png`/`.jpg` names. SteamGridDB's own "Download as .png" button, Steam ROM Manager and SGDBoop do the
  same thing. SteamGridDB calls this "a dirty hack" for Steam, so if an animated image doesn't play, go back to static art.
- Files are checked by their content: PNG/APNG, JPEG and WebP only. GIF is refused (SteamGridDB doesn't host GIFs).
  The size limit is 48 MB, the same as SteamGridDB's upload limit.
- Thumbnails and the preview show only the first frame. The animation only plays in Steam.
- Icons never ask for WebP, because SteamGridDB doesn't accept WebP icons.
- Art packs carry animated art too (stored as `.png`, like in the grid folder).

## Presets

A preset is a saved set of filters, such as "Vertical capsules only" or "Clean (no logo grids)". Pick one from the **Preset** menu in the bulk window, or per tab in the art browser. Changing any option by hand switches to **Custom**. In the bulk window, **Save preset…** stores your current options under a name and **Delete preset** removes one of yours. The built-in presets can't be changed. Your presets live in `presets.json` in the app data folder. That file is checked like any other untrusted input, so a broken or hand-edited file is ignored rather than crashing the app.

## Art packs

**Art packs → Export art pack…** saves every custom PNG/JPEG for the current account into a `.zip` with a `manifest.json` listing each image, its game and its SHA-256 checksum. **Import art pack…** opens a preview first. It shows which images match games in *your* library, which would replace existing art, and lets you untick any. Importing backs up your current art first, just like Apply, so Revert works.

- Steam games are matched by app ID, which is the same for everyone.
- Non-Steam shortcuts are matched by **name** (ignoring case and spaces at the ends), because their IDs come from each PC's exe path. If you have two shortcuts with the same name, the app won't guess.
- Logo position files (`{appid}.json`) are not included: they describe your own layout.

A pack from someone else is treated as hostile. Nothing is extracted using the zip's own file names, so "zip slip" can't happen. Sizes, entry count, checksums and image types are all checked (see Security notes).

## Backups

Before the app changes a file it copies the original away (`steamart/backup.py`).

- **Location:** `<app data folder>/backups/<account id>/`, where the app data folder is Qt's `QStandardPaths.AppDataLocation` (for example `~/.local/share/<app name>` on Linux, `%APPDATA%\<app name>` on Windows, `~/Library/Application Support/<app name>` on macOS). The app sets its own name, so `<app name>` is `steamart/Steam Art Customiser` on Linux and Windows. On macOS it is just `Steam Art Customiser`, because Qt adds the organisation name only on Linux and Windows. The API cache lives next to it in `cache/`.
- **Layout:** `manifest.json` plus one folder per game holding the saved originals.
- **Manifest:** for each game and art type it records `originals` (files that were there before us) and `written` (files we created).
- **First-original rule:** only the first backup of a slot is kept as the "original". Applying again does not overwrite it, so reverting always returns to your true original.
- **Extra copies:** if you hand-add a file to a slot we already track, it is saved to an `extra/` folder before we delete it.
- **Revert:** per game (the **Revert this game** button) deletes the files the app wrote and restores the originals. **Revert all** in the toolbar restores every game for the current account after a confirmation. It works without an API key, because reverting only touches local files.

## Module guide

| Module | What and why |
|---|---|
| `__main__.py` | Starts Qt and shows the main window (`python -m steamart`). |
| `artnames.py` | The one place that turns (appid, art type) into a grid file name, finds existing custom art, and locates Steam's own cached art for thumbnails. Keeping it in one place means every other module builds file names the same safe way. |
| `secrets.py` | Saves, reads and deletes API keys in the OS keychain via `keyring`, and checks a key looks sane before saving. |
| `sgdb.py` | The SteamGridDB API client. API calls are paced at 0.5 s apart. Thumbnails come from the image CDN, so they skip that pacing and download at most 6 at a time instead (about 0.5 s for a page of 50 in a mock test). It retries with back-off, caches responses and thumbnails on disk, and rejects unexpected data. |
| `apply.py` | Downloads an image safely and writes it into `config/grid/`, backing up first. Detects the image type, writes atomically (temp file then rename), removes stale files of other extensions for the same slot. |
| `backup.py` | Backup store and revert, with a manifest that is validated on every read. |
| `presets.py` | Built-in and saved filter presets, and turning a preset into the filters the API client and bulk tool use. Validates the presets file. |
| `artpack.py` | Export art to a zip pack, check a pack from someone else, match its images to your games, and import them with backups. No Qt in here, so it is easy to test. |
| `bulk.py` | Bulk apply logic: `missing()` finds jobs, `plan()` is the dry run, `run()` applies them. Takes `cancelled` and `progress` callbacks so the UI can show a bar and Cancel button. |
| `steam/vdf.py` | Parsers for Valve's text VDF (libraries, accounts, app manifests) and binary VDF (`shortcuts.vdf`). Read-only, size- and depth-limited. |
| `steam/paths.py` | Finds the Steam folder per OS and lists accounts under `userdata/`. |
| `steam/library.py` | Lists installed games from library folders and `appmanifest_*.acf` files, and defines the `Game` record. |
| `steam/shortcuts.py` | Reads non-Steam shortcuts and works out their app ids. |
| `steam/process.py` | Detects whether Steam is running, and shuts it down/starts it via `steam://` URLs. |
| `steam/webapi.py` | Fetches your owned games from the Steam Web API with your own key (optional) so uninstalled games show up. Keeps the key out of errors and logs. The list is cached on disk for 6 hours (never the key itself), used again when you're offline, and refetched with **Refresh owned games**. |
| `ui/steam_preview.py` | The "See it in Steam" mock-up: draws a game's hero, logo, capsule and wide art together. |
| `ui/main_window.py` | Main window: account picker, search and filters, game grid, toolbar actions (Settings menu for API keys, Bulk apply, Revert all, Art packs, Restart Steam). Fetches owned games in the background. |
| `ui/art_browser.py` | Per-game art browser dialog. Network calls run in worker threads so the window never freezes. |
| `ui/artpack_dialog.py` | The import preview window: a table of the pack's images and their matches, with Import, progress and Cancel. |
| `ui/settings_dialog.py` | The Settings window for both API keys (get-a-key links, save and test, remove) and the first-run welcome screen. |
| `ui/theme.py` | The dark theme, the app icon and the big accent "primary" button style. |
| `updates.py` | The update check and the verified installer download (only this repo's release files, a redirect host allowlist, a size cap and a SHA-256 check). |
| `ui/bulk_dialog.py` | The bulk apply window: options, Preview, Apply, progress bar, Cancel and a results table. Work runs in a worker thread. |

## Security notes

What each defence protects against, and where it lives:

| Defence | Protects against | File |
|---|---|---|
| **Path-traversal checks**: file names are built only from integer ids and a fixed list of suffixes, so they can't contain `/` or `..` | A bad name like `../../x` writing outside `config/grid/` | `artnames.py` (`filename`), `backup.py` (`safe_path`) |
| **Symlinks refused**: a slot file that is a link is refused before any backup or write; revert never deletes or copies through a link; backups are written via temp file + replace | A link like `123p.png -> 999p.png` (or `-> ~/.ssh/id_rsa`) tricking the app into overwriting, deleting or copying another file | `apply.py` (`_refuse_links`), `backup.py`, `artnames.py` (`existing`) |
| **Plain-text rendering of untrusted strings**: Qt treats text that looks like HTML as rich text, and some widgets make links clickable. Game names, authors, scores and error messages are always shown as plain text; the only link is built from a trusted URL and an integer id | A hostile name or API reply injecting a clickable `steam://` or phishing link | `ui/art_browser.py` (`ask`, `warn`), `ui/bulk_dialog.py`, `ui/main_window.py` |
| **Strict validation of API replies**: every field from SteamGridDB is type-checked and length-capped, unknown fields dropped | A malformed or hostile reply crashing the app or smuggling text into the UI | `sgdb.py` (`assets_page`, `search`) |
| **Download host allowlist, https only, no redirects**: only `*.steamgriddb.com` | A malicious or hijacked link making the app fetch from another server | `apply.py` (`download`), `sgdb.py` (`is_sgdb_url`) |
| **Size caps**: 48 MB per applied image, 10 MB per thumbnail, 5 MB per API reply, 16 MB per VDF file | A hostile server or file filling memory or disk | `apply.py`, `sgdb.py`, `steam/vdf.py` |
| **Content-Type plus magic-byte checks** | A server labelling non-image data as an image; the real format is read from the first bytes | `apply.py` (`sniff`), `sgdb.py` (`thumbnail`) |
| **Untrusted VDF limits**: depth limit, unknown types rejected, errors raised as `VDFError` | Corrupt or crafted Steam files crashing the app | `steam/vdf.py` |
| **Untrusted backup manifest validation**: the whole manifest's shape is checked, file names must match a strict pattern and belong to the game; a damaged manifest stops the app *before* it changes anything; edits are locked and fsync'd | A tampered or half-written `manifest.json` making the app delete art without a backup | `backup.py` (`BackupError`, `SAFE_NAME`, `safe_path`) |
| **Keys in the OS keychain, insecure backends refused**: the null backend and `keyrings.alt` plaintext backends are rejected | Keys sitting in plain text files, or silently not saved | `secrets.py` |
| **UNC library paths skipped** (`\\server\share`) | On Windows, touching a remote path can send your login hash to that server | `steam/library.py` |
| **Web API key never in logs or errors**: the key travels in the URL, so `webapi.py` replaces network errors with a fixed message and turns down `httpx`'s URL logging | Leaking the key through error dialogs or log files | `steam/webapi.py` |
| **Writes only to `config/grid/` and the app's own data folder**; `shortcuts.vdf` and `localconfig.vdf` are read-only | Damaging your Steam setup | `apply.py`, `backup.py`, `steam/shortcuts.py` |
| **Hostile art packs**: nothing extracted by zip name; manifest shape, member names, sizes (header vs manifest vs bytes actually read), total size, entry count, encryption flag and duplicates all checked; each image's SHA-256 and magic bytes verified before it is applied | Zip slip, zip bombs, lying size headers, tampered or non-image files | `artpack.py` |
| **No secrets in the repo** (`.env`, `*.key` are git-ignored) | Accidentally publishing a key | `.gitignore` |

## Known limitations

This is honest about what has **not** been verified:

- **Not tested against a real Steam install, the live SteamGridDB or Steam Web APIs, Windows or macOS.** The tests use fake Steam folders and fake HTTP responses (`tests/fakesteam.py`) on Linux.
- Steam may ignore custom **icon** art for Steam (non-shortcut) games.
- Steam's `appcache/librarycache` layout has changed between versions, so thumbnails of games with no custom art may be missing (`artnames.steam_default`).
- SteamGridDB's result sort order and rate limits are undocumented. The app waits 0.5 s between requests and retries with back-off.
- Animated art (WebP saved as `.png`) follows what SteamGridDB, Steam ROM Manager and SGDBoop do; no Valve documentation confirms Steam plays it, and it was not tested on a real Steam client.
- Release-year format in the shortcut match list is unverified (the app assumes a Unix timestamp).
- Bulk apply and the owned-games list need a real SteamGridDB / Steam account to verify. Web API reply size is capped at 10 MB.
- If you replace a file the app wrote with your own file **of the same name**, the next apply in that slot deletes it, because the backup records say the app wrote that name. Keep your own art under a different extension, or back it up first.
- A backup manifest that has been hand-edited into a valid but false state can't be detected.
- Steam is checked when you press Apply; if Steam starts during the download, the image is still applied without asking again.

## Attribution

Artwork comes from [SteamGridDB](https://www.steamgriddb.com/) and belongs to its artists. The art browser links each asset back to its SteamGridDB page; please keep that link, credit the artist, and respect SteamGridDB's terms of use. This project is not affiliated with Valve or SteamGridDB.

## Licence

MIT, see [LICENSE](LICENSE). The artwork itself belongs to its SteamGridDB artists and is not covered by this licence.

## Steam Deck

**Not tested on a real Steam Deck.** The pieces below are verified only on desktop Linux (offscreen Qt at 1280x800, a no-root install script run in a temp HOME).

Easiest: use the Linux download above (`./install.sh`, no Python needed). From source instead:

1. Switch to Desktop Mode, open Konsole, and clone or copy this repo.
2. Run `packaging/install-linux.sh`. It needs no root (SteamOS's root filesystem is read-only). It creates a venv in `~/.local/share/steamart/venv`, installs the app and writes `~/.local/share/applications/steamart.desktop`. Re-running it upgrades the install.
3. To launch from Game Mode, add it in Steam: Add a Game, Add a Non-Steam Game, pick "Steam Art Customiser".
4. Enter your SteamGridDB API key in Desktop Mode. Keys are stored in the system keyring (KWallet in Desktop Mode). Game Mode has no wallet, so the app refuses to save keys there and shows an error rather than storing them insecurely.
5. Steam must be closed before art is applied, because it rewrites its files on exit. The app offers to restart Steam for you.

Steam is found at `~/.local/share/Steam` (native, also reached via the `~/.steam/steam` symlink) or `~/.var/app/com.valvesoftware.Steam/.local/share/Steam` (Flatpak). Set `STEAMART_STEAM_PATH` for anything else.

Keyboard: Ctrl+F focuses search, Enter opens the art browser for the selected game.

Known gaps: the Game Mode on-screen keyboard and controller input are untested.
