"""Read non-Steam shortcuts from shortcuts.vdf (read-only, never written)."""
import zlib
from pathlib import Path

from steamart.steam.library import MAX_NAME, Game
from steamart.steam.vdf import VDFError, load_binary


def shortcut_id(exe: str, appname: str) -> int:
    """Short 32-bit id used for grid filenames (CRC-32 of exe+appname, high bit set)."""
    return zlib.crc32((exe + appname).encode("utf-8")) | 0x80000000


def long_id(short: int) -> int:
    """64-bit id for steam://rungameid and Big Picture."""
    return (short << 32) | 0x02000000


def to_signed(short: int) -> int:
    return short - 0x100000000


def to_unsigned(v: int) -> int:
    return v & 0xFFFFFFFF


def read_shortcuts(account_path: Path) -> list[Game]:
    try:
        data = load_binary(Path(account_path) / "config" / "shortcuts.vdf")
    except (OSError, VDFError):
        return []
    games = []
    entries = data.get("shortcuts", {})
    if not isinstance(entries, dict):
        return []
    for entry in entries.values():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("appname", ""))
        exe = str(entry.get("exe", ""))
        stored = entry.get("appid")
        appid = to_unsigned(stored) if isinstance(stored, int) else shortcut_id(exe, name)
        if appid == 0:
            continue
        games.append(Game(appid=appid, name=name[:MAX_NAME],  # id above uses the full name, as Steam does
                           kind="shortcut", installed=True))
    return games
