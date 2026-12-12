"""Build the list of games: installed Steam games (non-Steam shortcuts come in a later milestone)."""
from dataclasses import dataclass
from pathlib import Path

from . import vdf
from .paths import is_id


MAX_NAME = 300  # real names are short; a huge one only bloats the UI


@dataclass
class Game:
    appid: int  # short 32-bit id, the one used in grid/ filenames
    name: str
    kind: str = "steam"  # "steam" or "shortcut"
    installed: bool = False


def library_folders(steam: Path) -> list[Path]:
    """Every Steam library folder (the main install plus extra drives)."""
    folders = [steam]
    try:
        data = vdf.load(steam / "steamapps" / "libraryfolders.vdf").get("libraryfolders", {})
    except (OSError, vdf.VDFError):
        return folders
    for entry in data.values():
        # New format: "0" { "path" "D:\\Games" ... }. Old format: "1" "D:\\Games".
        raw = entry.get("path") if isinstance(entry, dict) else entry
        if not isinstance(raw, str) or not raw:
            continue
        if raw.startswith(("\\\\", "//")):
            continue  # UNC path: touching it on Windows can leak the user's NTLM hash to a remote host
        path = Path(raw)
        # Absolute-only also skips old-format number fields like "ContentStatsID".
        if path.is_absolute() and path.is_dir() and path.resolve() not in {f.resolve() for f in folders}:
            folders.append(path)
    return folders


def installed_games(steam: Path) -> list[Game]:
    games: dict[int, Game] = {}
    for lib in library_folders(steam):
        for acf in sorted((lib / "steamapps").glob("appmanifest_*.acf")):
            try:
                state = vdf.load(acf).get("appstate", {})
            except (OSError, vdf.VDFError):
                continue  # one broken manifest must not hide the rest of the library
            appid = state.get("appid", "") if isinstance(state, dict) else ""
            if isinstance(appid, str) and is_id(appid) and 0 < int(appid) <= 0xFFFFFFFF:
                name = state.get("name") if isinstance(state.get("name"), str) else ""
                games[int(appid)] = Game(int(appid), name[:MAX_NAME] or f"App {appid}", installed=True)
    return sorted(games.values(), key=lambda g: g.name.lower())
