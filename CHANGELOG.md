# Changelog

Each `## vX.Y.Z` section becomes that version's GitHub release notes. Pushing a version bump in `pyproject.toml`
to main publishes the release automatically (see `.github/workflows/release.yml`), so write the section first.

## v1.4.0

**See art in place before you apply it, fill blank games in one go, and the Icon and Logo tabs work again.** The app offers this update itself.

- New **See it in Steam** button in the art browser: shows the selected art on a mock Steam library page, beside the
  game's other art, before you apply it.
- New coverage badges: a cover marked **2/4** has only two of its four library images (capsule, wide, hero, logo).
  Hover to see what's missing. Complete and uninstalled games show no badge.
- New **Fill missing art** toolbar button: finds items with no custom art and none from Steam (non-Steam games
  included) and picks SteamGridDB's top-rated image for each. Nothing is written until you press **Apply**.
- Bulk apply has a matching **Only items with no art at all** checkbox.
- Fixed: the **Icon** and **Logo** tabs failed with "error 400", because the app asked for JPEGs, which SteamGridDB
  doesn't offer for those two.
- Fixed: logos in older Steam caches weren't recognised as Steam's own art.

## v1.3.1

**Animated art now moves in the results grid too.** The app offers this update itself.

- Animated artwork plays right in the result tiles, not only in the preview pane.
- Only tiles you can see download their preview (about 2 MB each, once, then cached), and at most 6 play at a time;
  the others show a still frame, so the browser stays smooth.
- New **Animate tiles** checkbox (top right of the art browser, on by default, remembered) turns it off, for
  slow or limited internet.

**Fixes from testing on a real Windows 11 PC**
- **Steam's own art was missing for many games** (for example Cyberpunk 2077, Apex Legends, Destiny 2), showing
  "No art". Newer Steam clients name their cached art `library_capsule` / `library_header`; the app now finds both
  the old and new names.
- **Animated previews could sit on "Loading…" forever** on PCs where Qt's video player loads but can't play. The app
  now detects that and says "Animated — preview unavailable", and gives up on any preview that shows no frame
  within 15 seconds.
- The test suite now runs cleanly on Windows without admin rights or Developer Mode (symlink tests are skipped there).

## v1.3.0

**See animated art before you apply it.** If you have 1.2.x, the app offers this update itself
(or use **More → Check for updates…**).

- **Animated previews:** select an animated item (tiles marked **▶ Animated**) and its preview plays in the preview
  pane, muted and looping. Only the one you select is downloaded (cached, at most 8 MB, from SteamGridDB only).
  If your system can't play it, the pane says "Animated — preview unavailable".
- **Fixed: update prompt not appearing.** The app now checks for updates every time it starts. Before, it
  checked at most once a day, so a release made since your last check could stay hidden for up to 24 hours.
- If the automatic update check can't reach GitHub, the status bar now says so instead of failing silently.
- Each release is now installed and self-tested on a real Windows machine before it's published.

Note: transparent animated logos show on a black background in the preview (the Steam library itself is not affected).

## v1.2.1

**Animated art no longer loads forever.** If you have 1.2.0, the app offers this update itself.

- **Fixed:** animated logos (and other animated art) sat on "Loading…" forever. SteamGridDB's previews for
  animated art are short videos, which the app downloaded (about 2 MB each) and then couldn't show. The browser now
  marks them "Animated — no preview" instantly and skips the download: in a 50-image test, from 17 seconds and
  105 MB to instant.
- Previews are now decoded and shrunk in the background, so the art browser stays smooth while they load
  (about 15× less work on screen for animated images).
- Previews that can't be shown now say "No preview" instead of "Loading…".

## v1.2.0

**A friendlier, faster, better-looking app.** Download the file for your computer under Assets. On Windows, run the
`Setup.exe` again to update; future updates can be installed from inside the app.

**Easier to use**
- New **Settings** window for both API keys: **Get a free key** opens the right page, paste, **Save**, and the app
  checks the key straight away. The optional Steam Web API key lives in the same window.
- A **welcome screen** on first run walks you through the three steps.
- **Update checks:** the app tells you when a new version is out. On Windows, **Update now** downloads the installer,
  verifies its SHA-256 checksum and runs it. Turn the check off with `STEAMART_NO_UPDATE_CHECK=1`.
- **Steam not found?** A **Locate Steam folder…** button, remembered for next time.
- Tidier toolbar: rarer actions (art packs, Revert all, Refresh owned games, Check for updates) are under **More**.
- Search reacts as you type (without lagging), "No games match" when nothing does, and a game count in the status bar.

**Looks nicer**
- Dark theme with an accent colour, rounded controls and an app icon (also used by the Windows installer).
  Prefer your system's look? Set `STEAMART_THEME=system`.
- New game tiles: rounded covers, hover highlight, a **Custom** badge, and a "No art" card with the game's name
  instead of a blank square.
- Art browser: big **Apply to Steam** button, clearer image details, "Loading…" placeholders.
- Bulk apply and art packs show progress like "12 of 40 — Portal 2" and a clear summary at the end.

**Runs smoother**
- Library art now loads in the background, so scrolling a big library no longer stutters: in a 2,000-game test,
  scrolling to new games went from about 110 ms to about 25 ms per repaint, and the window appears about 45% sooner.
- The first time you open a game, a notice explains that previews are being downloaded (they're cached after that).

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
