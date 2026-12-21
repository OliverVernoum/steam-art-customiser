"""Which filename Steam expects for each kind of artwork in userdata/<id>/config/grid/.

Checked against Steam ROM Manager (SteamGridDB's own tool), artwork-types/available-artwork-types.ts:
    tall (600x900) -> "{id}p"    long (920x430) -> "{id}"    hero -> "{id}_hero"
    logo -> "{id}_logo"          icon -> "{id}_icon"
{id} is always the short 32-bit app id, for both Steam games and non-Steam shortcuts.
"""
from enum import Enum
from pathlib import Path


class Art(Enum):
    CAPSULE = "p"  # portrait library capsule, 600x900
    WIDE = ""  # horizontal grid, 920x430 / 460x215
    HERO = "_hero"  # banner at the top of the game page, 1920x620
    LOGO = "_logo"  # logo drawn over the hero
    ICON = "_icon"


# What makes up a game's Steam library page. Icons are left out: Steam names its cached ones differently.
LIBRARY_ARTS = (Art.CAPSULE, Art.WIDE, Art.HERO, Art.LOGO)

# Every extension we may find in grid/. We only *write* .png and .jpg.
EXTS = (".png", ".jpg", ".jpeg", ".tga", ".ico", ".webp")


def filename(appid: int, art: Art, ext: str = ".png") -> str:
    if not 0 < appid <= 0xFFFFFFFF:
        raise ValueError(f"app id out of range: {appid}")
    if ext.lower() not in EXTS:
        raise ValueError(f"unsupported extension: {ext}")
    return f"{appid}{art.value}{ext}"


def existing(grid: Path, appid: int, art: Art) -> list[Path]:
    """Custom art files already in grid/ for this game and art type.

    Links are skipped: is_file() follows them, and copying or deleting one would touch another file.
    """
    return [p for ext in EXTS if (p := grid / filename(appid, art, ext)).is_file() and not p.is_symlink()]


def steam_default(steam: Path, appid: int, art: Art = Art.CAPSULE) -> Path | None:
    """Steam's own cached art, shown when there is no custom art. Display only.

    shortcut: Steam has moved this cache around (flat files in older clients, per-app
    subfolders in newer ones); if thumbnails go missing after a Steam update, check here.
    """
    # Newer clients also use library_capsule / library_header (seen mixed in one cache on Windows 11, Dec 2026).
    stems = {Art.CAPSULE: ("library_600x900", "library_capsule"), Art.WIDE: ("header", "library_header"),
             Art.HERO: ("library_hero",), Art.LOGO: ("logo",), Art.ICON: ("icon",)}[art]
    cache = steam / "appcache" / "librarycache"
    folder = cache / str(appid)
    for stem in stems:
        for ext in ("jpg", "png"):  # logos are PNG
            flat = cache / f"{appid}_{stem}.{ext}"
            if flat.is_file():
                return flat
        if folder.is_dir() and (found := next(folder.rglob(f"{stem}.*"), None)):
            return found
    return None
