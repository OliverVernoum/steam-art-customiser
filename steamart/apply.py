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

MAX_IMAGE_BYTES = 20 * 1024 * 1024


class UnsupportedImage(Exception):
    pass


class SteamRunningError(Exception):
    pass


def sniff(data: bytes) -> str:
    """Extension from the image's magic bytes; never trust the URL or the server."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        # Steam reads png/jpg. SRM saves webp under a .png name and it often works,
        # but we refuse it to be safe.
        raise UnsupportedImage("WEBP images are not supported, pick a PNG or JPEG")
    raise UnsupportedImage("not a PNG or JPEG image")


def download(url: str, client: httpx.Client) -> bytes:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host.endswith(".steamgriddb.com"):
        raise ValueError(f"refusing to download from {url!r}")
    data = bytearray()
    with client.stream("GET", url, follow_redirects=False) as response:
        response.raise_for_status()
        if not response.headers.get("content-type", "").lower().startswith("image/"):
            raise UnsupportedImage("the server did not send an image")
        for chunk in response.iter_bytes():
            data += chunk
            if len(data) > MAX_IMAGE_BYTES:
                raise UnsupportedImage("image is larger than 20 MB")
    sniff(data)
    return bytes(data)


def _in_grid(grid: Path, name: str) -> Path:
    path = (grid / name).resolve()
    if not path.is_relative_to(grid.resolve()):
        raise ValueError(f"{name!r} is outside the grid folder")
    return path


def apply_image(grid: Path, appid: int, art: Art, data: bytes, store: BackupStore,
                steam_running: Callable[[], bool] = lambda: False, force: bool = False) -> Path:
    if steam_running() and not force:
        raise SteamRunningError("Steam is running and may not pick up the new art")
    ext = sniff(data)
    grid.mkdir(parents=True, exist_ok=True)
    target = _in_grid(grid, artnames.filename(appid, art, ext))
    store.backup_slot(grid, appid, art)
    fd, tmp = tempfile.mkstemp(dir=grid, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    # Other extensions for this slot were backed up; remove them so Steam can't show a stale one.
    for old in artnames.existing(grid, appid, art):
        if old.name != target.name:
            _in_grid(grid, old.name).unlink()
    store.record_written(appid, art, target.name)
    return target
