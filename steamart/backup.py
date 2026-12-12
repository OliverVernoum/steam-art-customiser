"""Backups of the user's own grid art, so every change the app makes can be undone.

Layout: <root>/manifest.json and <root>/<appid>/<original files>.
manifest = {"<appid>": {"<ART NAME>": {"originals": [names], "written": [names]}}}
"""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from steamart import artnames
from steamart.artnames import Art

# The manifest lives on disk, so it is untrusted: only plain grid file names are accepted.
SAFE_NAME = re.compile(r"[0-9]{1,10}(p|_hero|_logo|_icon)?\.(png|jpg|jpeg|tga|ico|webp)|[0-9]{1,10}\.json")


def safe_path(folder: Path, appid: int, name: str) -> Path | None:
    """folder/name if name is a grid file name of this game that stays inside folder, else None."""
    if not isinstance(name, str) or not SAFE_NAME.fullmatch(name):
        return None
    if re.match(r"[0-9]+", name)[0] != str(appid):
        return None  # never touch another game's files
    path = (folder / name).resolve()
    return path if path.is_relative_to(folder.resolve()) else None


class BackupStore:
    def __init__(self, root: Path):
        self.root = root
        self.manifest_path = root / "manifest.json"

    def _load(self) -> dict:
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.manifest_path)

    def backup_slot(self, grid: Path, appid: int, art: Art) -> None:
        """Copy the user's original files for this slot, the first time only."""
        data = self._load()
        slots = data.setdefault(str(appid), {})
        folder = self.root / str(appid)
        if art.name in slots:  # keep the true original; just save hand-added files apply_image would delete
            slot = slots[art.name] if isinstance(slots[art.name], dict) else {}
            extra = [f for f in artnames.existing(grid, appid, art) if f.name not in slot.get("written", [])]
            if extra and isinstance(slots[art.name], dict):
                (folder / "extra").mkdir(parents=True, exist_ok=True)
                for path in extra:
                    shutil.copy2(path, folder / "extra" / path.name)
                kept = slot.setdefault("extra", [])
                kept += [f.name for f in extra if f.name not in kept]
                self._save(data)
            return
        folder.mkdir(parents=True, exist_ok=True)
        files = artnames.existing(grid, appid, art)
        logo_pos = grid / f"{appid}.json"  # logo position, written by Steam; we only back it up
        if art is Art.LOGO and logo_pos.is_file():
            files.append(logo_pos)
        for path in files:
            shutil.copy2(path, folder / path.name)
        slots[art.name] = {"originals": [p.name for p in files], "written": []}
        self._save(data)

    def record_written(self, appid: int, art: Art, filename: str) -> None:
        data = self._load()
        written = data[str(appid)][art.name]["written"]
        if filename not in written:
            written.append(filename)
        self._save(data)

    def revert(self, grid: Path, appid: int) -> list[str]:
        """Delete what the app wrote for this game and put the originals back."""
        data = self._load()
        slots = data.pop(str(appid), {})
        folder = self.root / str(appid)
        changed = []
        for slot in slots.values() if isinstance(slots, dict) else []:
            if not isinstance(slot, dict):
                continue
            for name in slot.get("written", []):
                path = safe_path(grid, appid, name)
                if path and path.is_file():
                    path.unlink()
                    changed.append(name)
            for name in slot.get("originals", []):
                src, dst = safe_path(folder, appid, name), safe_path(grid, appid, name)
                if src and dst and src.is_file():
                    shutil.copy2(src, dst)
                    changed.append(name)
        self._save(data)
        return changed

    def revert_all(self, grid: Path) -> list[str]:
        return [name for appid in self.games() for name in self.revert(grid, appid)]

    def games(self) -> list[int]:
        return sorted(int(k) for k in self._load() if k.isascii() and k.isdigit())
