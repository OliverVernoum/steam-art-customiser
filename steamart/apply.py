"""Download artwork from SteamGridDB and put it in Steam's grid folder, backing up first."""
import os
import tempfile
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import httpx

from steamart import artnames
from steamart.artnames import Art
from steamart.backup import BackupStore

MAX_IMAGE_BYTES = 48 * 1024 * 1024  # SteamGridDB's own upload limit for grids/heroes (animated art is big)


class UnsupportedImage(Exception):
    pass


class SteamRunningError(Exception):
    pass


def sniff(data: bytes) -> str:
    """Extension from the image's magic bytes; never trust the URL or the server.

    PNG covers animated PNG too. WebP (SteamGridDB's animated format) is saved as .png: Steam reads the
    content but only looks for .png/.jpg names, which is what SteamGridDB, Steam ROM Manager and SGDBoop do.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        riff_size = int.from_bytes(data[4:8], "little")  # bytes after the 8-byte RIFF header
        if data[12:16] in (b"VP8 ", b"VP8L", b"VP8X") and 12 <= riff_size <= len(data) - 8:
            return ".png"
        raise UnsupportedImage("damaged or truncated WebP image")
    raise UnsupportedImage("not a PNG, JPEG or WebP image")


def download(url: str, client: httpx.Client) -> bytes:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host.endswith(".steamgriddb.com"):
        raise ValueError("Refusing to download: not a SteamGridDB https URL")  # never echo the URL into the UI
    data = bytearray()
    with client.stream("GET", url, follow_redirects=False) as response:
        response.raise_for_status()
        if not response.headers.get("content-type", "").lower().startswith("image/"):
            raise UnsupportedImage("the server did not send an image")
        for chunk in response.iter_bytes():
            data += chunk
            if len(data) > MAX_IMAGE_BYTES:
                raise UnsupportedImage(f"image is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
    sniff(data)
    return bytes(data)


def _refuse_links(grid: Path, appid: int, art: Art) -> None:
    """Stop before anything changes if a file of this slot is a link (it could point at another
    game's art or a private file, and backing up, replacing or deleting it would touch that)."""
    names = [artnames.filename(appid, art, ext) for ext in artnames.EXTS]
    if art is Art.LOGO:
        names.append(f"{appid}.json")  # backed up with the logo
    for name in names:
        if (grid / name).is_symlink():
            raise ValueError(f"{name} in the grid folder is a link, not a file. Remove it and try again.")


def apply_image(grid: Path, appid: int, art: Art, data: bytes, store: BackupStore,
                steam_running: Callable[[], bool] = lambda: False, force: bool = False) -> Path:
    """Back up the slot, write the new art, remove the slot's other extensions, record it.

    Callers should check steam_running before downloading too, so the user isn't asked after a wait.
    """
    if steam_running() and not force:
        raise SteamRunningError("Steam is running and may not pick up the new art")
    ext = sniff(data)
    grid.mkdir(parents=True, exist_ok=True)
    # filename() only makes names like "440p.png", so target is always directly inside grid.
    target = grid / artnames.filename(appid, art, ext)
    # One apply or revert at a time, or two would each save a manifest missing the other's change.
    with store.lock:
        _refuse_links(grid, appid, art)
        store.backup_slot(grid, appid, art)
        fd, tmp = tempfile.mkstemp(dir=grid, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, target)  # replaces the name itself, never follows a link
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        # Other extensions for this slot were backed up; remove them so Steam can't show a stale one.
        for old in artnames.existing(grid, appid, art):
            if old.name != target.name:
                old.unlink()
        store.record_written(appid, art, target.name)
    return target
