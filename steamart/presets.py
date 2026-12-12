"""Presets: named, saved sets of art filters (e.g. "All vertical, material style").

presets.json is user-editable, so load() treats it as untrusted and silently skips anything invalid.
Only user presets are ever written; the built-ins live in this file.
"""
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from steamart import sgdb
from steamart.artnames import Art

MAX_FILE = 1_000_000
MAX_PRESETS = 200  # a hand-edited file can't make the combo boxes huge
MAX_NAME = 60
KINDS = ("static", "animated", "both")
ALL_ARTS = (Art.CAPSULE, Art.WIDE, Art.HERO, Art.LOGO)
# What each art type may be filtered by; anything else in a file is rejected.
VALID_STYLES = {Art.CAPSULE: sgdb.GRID_STYLES, Art.WIDE: sgdb.GRID_STYLES, Art.HERO: sgdb.HERO_STYLES,
                Art.LOGO: sgdb.LOGO_STYLES, Art.ICON: sgdb.ICON_STYLES}
VALID_DIMENSIONS = {Art.CAPSULE: sgdb.GRID_DIMENSIONS, Art.WIDE: sgdb.GRID_DIMENSIONS,
                    Art.HERO: sgdb.HERO_DIMENSIONS}


@dataclass
class Preset:
    name: str
    arts: tuple = ALL_ARTS  # which art types the bulk tool fills
    styles: dict = field(default_factory=dict)  # Art -> style
    dimensions: dict = field(default_factory=dict)  # Art -> "600x900"
    types: str = "static"
    nsfw: bool = False
    humor: bool = True
    installed_only: bool = True
    builtin: bool = False


BUILTIN = [
    Preset("Default", builtin=True),
    Preset("Clean (no logo grids)", styles={Art.CAPSULE: "no_logo", Art.WIDE: "no_logo", Art.LOGO: "official"},
           builtin=True),
    Preset("Material", styles={Art.CAPSULE: "material", Art.WIDE: "material", Art.HERO: "material"}, builtin=True),
    Preset("Blurred heroes", styles={Art.HERO: "blurred"}, builtin=True),
    Preset("Vertical capsules only", arts=(Art.CAPSULE,), dimensions={Art.CAPSULE: "600x900"}, builtin=True),
]


def filters_for(preset: Preset, art: Art) -> dict:
    """Keyword arguments for client.assets() / the per-Art dict bulk.plan() expects. Missing key = any."""
    out = {"nsfw": "any" if preset.nsfw else "false", "humor": "any" if preset.humor else "false"}
    if art in preset.styles:
        out["styles"] = (preset.styles[art],)
    if art in preset.dimensions:
        out["dimensions"] = (preset.dimensions[art],)
    out["types"] = sgdb.TYPES if preset.types == "both" else (preset.types,)
    return out


def default_path() -> Path:
    from PySide6.QtCore import QStandardPaths  # lazy: importing this module must not need Qt set up

    return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)) / "presets.json"


def _art_map(raw, valid) -> dict:
    """{"CAPSULE": "material"} -> {Art.CAPSULE: "material"}; raises on any value not in `valid`."""
    if not isinstance(raw, dict):
        raise ValueError("not a dict")
    out = {}
    for key, value in raw.items():
        art = Art[key]  # KeyError for an unknown art name
        if value not in valid.get(art, ()):
            raise ValueError(f"bad value {value!r} for {key}")
        out[art] = value
    return out


def _parse(raw) -> Preset:
    name = raw["name"]
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME:
        raise ValueError("bad name")
    arts = tuple(Art[a] for a in raw["arts"])
    flags = [raw[k] for k in ("nsfw", "humor", "installed_only")]
    if not arts or len(set(arts)) != len(arts) or not all(type(f) is bool for f in flags):
        raise ValueError("bad arts or flags")
    if raw["types"] not in KINDS:
        raise ValueError("bad types")
    return Preset(name.strip(), arts, _art_map(raw["styles"], VALID_STYLES),
                  _art_map(raw["dimensions"], VALID_DIMENSIONS), raw["types"], *flags)


def _load_user(path) -> list[Preset]:
    path = Path(path)
    try:
        if path.is_symlink():
            return []
        with open(path, "rb") as f:
            data = f.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            return []
        doc = json.loads(data)
        if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("presets"), list):
            return []
    except (OSError, ValueError, RecursionError):  # missing, unreadable, or not JSON
        return []
    reserved = {p.name for p in BUILTIN}
    taken = set(reserved)
    out = []
    for raw in doc["presets"][:MAX_PRESETS]:
        try:
            p = _parse(raw)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue  # one bad preset must not hide the others
        if p.name in reserved:
            p.name = f"{p.name[:MAX_NAME - 9]} (custom)"  # never shadow a built-in
        if p.name not in taken:  # also drops duplicate user names
            taken.add(p.name)
            out.append(p)
    return out


def load(path) -> list[Preset]:
    """Built-ins first, then the user's presets. Never raises."""
    return [*BUILTIN, *_load_user(path)]


def save(path, presets) -> None:
    """Write the user presets in `presets` (built-ins are skipped). Raises OSError if it can't."""
    path = Path(path)
    if path.is_symlink():
        raise OSError("refusing to write through a symbolic link")
    mine = [p for p in presets if not p.builtin]
    doc = {"version": 1, "presets": [
        {"name": p.name, "arts": [a.name for a in p.arts], "styles": {a.name: s for a, s in p.styles.items()},
         "dimensions": {a.name: d for a, d in p.dimensions.items()}, "types": p.types, "nsfw": p.nsfw,
         "humor": p.humor, "installed_only": p.installed_only} for p in mine]}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")  # same folder, so os.replace is atomic
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def delete(path, name) -> None:
    save(path, [p for p in _load_user(path) if p.name != name])
