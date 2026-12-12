"""Find the Steam install folder and the accounts that have used it."""
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import vdf

STEAMID64_BASE = 76561197960265728  # SteamID64 = this + account id (the "steamID3" number)


def is_id(s: str) -> bool:
    """True for a plain ASCII number. Used before putting any id into a path."""
    return bool(re.fullmatch(r"[0-9]{1,20}", s))


def _candidates(remembered=None):
    if env := os.environ.get("STEAMART_STEAM_PATH"):  # manual override for odd installs
        yield Path(env)
    if remembered:  # a folder the user picked in the app
        yield Path(remembered)
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                yield Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            pass
        yield Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"
    elif sys.platform == "darwin":
        yield Path.home() / "Library" / "Application Support" / "Steam"
    else:
        home = Path.home()
        yield home / ".steam" / "steam"
        yield home / ".local" / "share" / "Steam"
        yield home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam"  # Flatpak
        yield home / "snap" / "steam" / "common" / ".local" / "share" / "Steam"  # Snap


def looks_like_steam(path: Path) -> bool:
    return (path / "steamapps").is_dir() or (path / "userdata").is_dir()


def find_steam(remembered: Path | str | None = None) -> Path | None:
    """Return the Steam root folder, or None if Steam isn't installed.

    `remembered` (a folder the user picked) is tried after STEAMART_STEAM_PATH, before the usual places.
    """
    for path in _candidates(remembered):
        if looks_like_steam(path):
            return path.resolve()
    return None


@dataclass
class Account:
    id3: str  # folder name under userdata/
    name: str
    path: Path

    @property
    def grid_dir(self) -> Path:
        return self.path / "config" / "grid"


def list_accounts(steam: Path) -> list[Account]:
    """Accounts with a userdata folder, most recently used first."""
    names, recent = {}, set()
    try:
        users = vdf.load(steam / "config" / "loginusers.vdf").get("users", {})
    except (OSError, vdf.VDFError):
        users = {}
    for id64, info in users.items():
        if is_id(id64) and isinstance(info, dict) and int(id64) > STEAMID64_BASE:
            id3 = str(int(id64) - STEAMID64_BASE)
            names[id3] = info.get("personaname") or info.get("accountname") or id3
            if info.get("mostrecent") == "1":
                recent.add(id3)

    userdata = steam / "userdata"
    if not userdata.is_dir():
        return []
    accounts = [
        Account(d.name, names.get(d.name, f"Unknown account {d.name}"), d)
        for d in userdata.iterdir()
        if d.is_dir() and is_id(d.name) and d.name != "0"  # "0" is the anonymous/offline user
    ]
    return sorted(accounts, key=lambda a: (a.id3 not in recent, a.name.lower()))
