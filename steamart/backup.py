"""Backups of the user's own grid art, so every change the app makes can be undone.

Layout: <root>/manifest.json, <root>/<appid>/<original files>, <root>/<appid>/extra/<hand-added files>.
manifest = {"<appid>": {"<ART NAME>": {"originals": [names], "written": [names], "extra": [names]}}}
"""
import json
import os
import re
import shutil
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from steamart import artnames
from steamart.artnames import Art

# The manifest lives on disk, so it is untrusted: only plain grid file names are accepted.
SAFE_NAME = re.compile(r"[0-9]{1,10}(p|_hero|_logo|_icon)?\.(png|jpg|jpeg|tga|ico|webp)|[0-9]{1,10}\.json")
MAX_MANIFEST_BYTES = 20 * 1024 * 1024  # thousands of games fit in ~2 MB; anything bigger is not ours
LISTS = {"originals", "written", "extra"}


class BackupError(OSError):
    """The backup records can't be trusted. An OSError, so existing `except OSError` paths show it."""


def safe_path(folder: Path, appid: int, name: str) -> Path | None:
    """folder/name if name is a grid file name of this game and not a link, else None."""
    if not isinstance(name, str) or not SAFE_NAME.fullmatch(name):
        return None  # SAFE_NAME has no '/' or '..', so folder/name can't leave folder
    if re.match(r"[0-9]+", name)[0] != str(appid):
        return None  # never touch another game's files
    path = folder / name
    # A link could point at another game's art or a private file; we never read or write through one.
    return None if path.is_symlink() else path


def _copy(src: Path, dst: Path) -> None:
    """Copy via a temp file and a rename, so a link planted at dst is replaced, not written through."""
    fd, tmp = tempfile.mkstemp(dir=dst.parent, suffix=".tmp")
    os.close(fd)
    try:
        shutil.copy2(src, tmp, follow_symlinks=False)
        os.replace(tmp, dst)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _valid(data) -> bool:
    """True if data has exactly the manifest's shape (see the module docstring)."""
    if not isinstance(data, dict):
        return False
    for appid, slots in data.items():
        if not (appid.isascii() and appid.isdigit() and isinstance(slots, dict)):
            return False
        for art_name, slot in slots.items():
            if art_name not in Art.__members__ or not isinstance(slot, dict) or not set(slot) <= LISTS:
                return False
            for names in slot.values():
                if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                    return False
    return True


class BackupStore:
    def __init__(self, root: Path):
        self.root = root
        self.manifest_path = root / "manifest.json"
        # Held for every read-change-save of the manifest; apply_image holds it for its whole job.
        # Reentrant so apply_image can hold it while calling backup_slot and record_written.
        self.lock = threading.RLock()
        self._cache = None  # (file stamp, records) from the last load or save

    def _stamp(self):
        try:
            st = self.manifest_path.stat()
        except FileNotFoundError:
            return None
        return st.st_mtime_ns, st.st_size, st.st_ino

    def _load(self) -> dict:
        try:
            too_big = self.manifest_path.stat().st_size > MAX_MANIFEST_BYTES
            data = None if too_big else json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (ValueError, RecursionError):  # empty, cut short, not UTF-8 or not JSON
            data = None
        if not _valid(data):
            # Never carry on with {}: the next save would wipe the records of every backup.
            raise BackupError(f"Backup records are damaged: {self.manifest_path}. Nothing was changed.")
        return data

    def _records(self) -> dict:
        """The manifest, re-read only if the file changed since we last read or wrote it."""
        stamp = self._stamp()
        if self._cache is None or self._cache[0] != stamp:
            self._cache = (stamp, self._load())
        return self._cache[1]

    def _save(self, data: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(data, separators=(",", ":")))  # dumps is ~5x faster than dump(f)
                f.flush()
                os.fsync(f.fileno())  # on disk before the rename, so a power cut can't leave an empty file
            os.replace(tmp, self.manifest_path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        self._cache = (self._stamp(), data)

    @contextmanager
    def _editing(self):
        """Lock, hand out the records, and save them if the block finishes."""
        with self.lock:
            data = self._records()
            try:
                yield data
            except BaseException:
                self._cache = None  # the block may have half-changed data; re-read the file next time
                raise
            self._save(data)

    def backup_slot(self, grid: Path, appid: int, art: Art) -> None:
        """Copy the user's original files for this slot, the first time only."""
        with self._editing() as data:
            slots = data.setdefault(str(appid), {})
            folder = self.root / str(appid)
            if art.name in slots:  # keep the true original; just save hand-added files apply_image would delete
                slot = slots[art.name]
                extra = [f for f in artnames.existing(grid, appid, art) if f.name not in slot.get("written", [])]
                if extra:
                    (folder / "extra").mkdir(parents=True, exist_ok=True)
                    for path in extra:
                        _copy(path, folder / "extra" / path.name)
                    kept = slot.setdefault("extra", [])
                    kept += [f.name for f in extra if f.name not in kept]
                return
            folder.mkdir(parents=True, exist_ok=True)
            files = artnames.existing(grid, appid, art)
            logo_pos = grid / f"{appid}.json"  # logo position, written by Steam; we only back it up
            if art is Art.LOGO and logo_pos.is_file() and not logo_pos.is_symlink():
                files.append(logo_pos)
            for path in files:
                _copy(path, folder / path.name)
            slots[art.name] = {"originals": [p.name for p in files], "written": []}

    def record_written(self, appid: int, art: Art, filename: str) -> None:
        with self._editing() as data:
            written = data[str(appid)][art.name].setdefault("written", [])
            if filename not in written:
                written.append(filename)

    def _revert_game(self, data: dict, grid: Path, appid: int) -> list[str]:
        """Undo one game's changes on disk and drop its records from data (the caller saves)."""
        folder = self.root / str(appid)
        changed = []
        for slot in data.get(str(appid), {}).values():
            for name in slot.get("written", []):
                path = safe_path(grid, appid, name)
                if path and path.is_file():
                    path.unlink()
                    changed.append(name)
            originals = slot.get("originals", [])
            for name in originals:
                src, dst = safe_path(folder, appid, name), safe_path(grid, appid, name)
                if src and dst and src.is_file():
                    _copy(src, dst)
                    changed.append(name)
            for name in slot.get("extra", []):  # files the user added by hand; the true original wins a clash
                src, dst = safe_path(folder / "extra", appid, name), safe_path(grid, appid, name)
                if name not in originals and src and dst and src.is_file():
                    _copy(src, dst)
                    src.unlink()  # only once it is safely back in grid
                    changed.append(name)
        data.pop(str(appid), None)
        return changed

    def revert(self, grid: Path, appid: int) -> list[str]:
        """Delete what the app wrote for this game and put the originals back."""
        with self._editing() as data:
            return self._revert_game(data, grid, appid)

    def revert_all(self, grid: Path) -> list[str]:
        with self._editing() as data:  # one load and one save, however many games
            return [name for appid in sorted(data) for name in self._revert_game(data, grid, int(appid))]

    def games(self) -> list[int]:
        with self.lock:
            return sorted(int(k) for k in self._records())
