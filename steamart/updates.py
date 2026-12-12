"""Check GitHub for a newer release and, on an installed Windows copy, fetch its Setup.exe.

Everything from the network is untrusted: the reply is size-capped and validated, download links must point at this
repo's own release files on github.com, redirects may only go to GitHub's file hosts, and the file must match the
size and sha256 digest that GitHub's API reports for it.
"""
import hashlib
import json
import os
import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from steamart import __version__

REPO = "OliverVernoum/steam-art-customiser"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE_PREFIX = f"https://github.com/{REPO}/releases/"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
REDIRECT_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
MAX_REPLY = 1024 * 1024
MAX_FILE = 300 * 1024 * 1024
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "steamart-update-check"}
VERSION = re.compile(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
SAFE_ASSET = re.compile(r"[A-Za-z0-9._-]{1,100}")


class UpdateError(Exception):
    """Fixed, key-free messages only: shown to the user as-is."""


@dataclass(frozen=True)
class Update:
    version: str
    page: str  # release page, for notes and manual download
    asset_name: str | None = None  # this platform's file, if the release has one
    asset_url: str | None = None
    asset_size: int = 0
    sha256: str | None = None


def parse_version(text) -> tuple[int, int, int] | None:
    m = VERSION.fullmatch(text) if isinstance(text, str) else None
    return tuple(int(g) for g in m.groups()) if m else None


def asset_suffix(system: str | None = None, machine: str | None = None) -> str | None:
    """Which release file fits this computer."""
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    if system == "Windows":
        return "-Windows-Setup.exe"
    if system == "Darwin" and machine == "arm64":
        return "-macOS-arm64.zip"
    if system == "Linux" and machine in ("x86_64", "amd64"):
        return "-Linux-x86_64.tar.gz"
    return None


def installed_windows_copy() -> bool:
    """True for a copy the Setup.exe installed (it leaves an uninstaller next to the app), so Setup can update it."""
    return sys.platform == "win32" and getattr(sys, "frozen", False) and \
        (Path(sys.executable).parent / "unins000.exe").is_file()


def _read_capped(response: httpx.Response, cap: int) -> bytes:
    data = bytearray()
    for chunk in response.iter_bytes():
        data += chunk
        if len(data) > cap:
            raise UpdateError("The update server sent too much data.")
    return bytes(data)


def check(http: httpx.Client, current: str = __version__, suffix: str | None = None) -> Update | None:
    """The latest release if it is newer than `current`, else None."""
    try:
        with http.stream("GET", LATEST, headers=HEADERS, follow_redirects=False, timeout=15) as r:
            if r.status_code == 404:
                return None  # no releases yet
            if r.status_code != 200:
                raise UpdateError("GitHub didn't answer the update check.")
            data = json.loads(_read_capped(r, MAX_REPLY))
    except (httpx.HTTPError, ValueError) as exc:
        raise UpdateError("Couldn't check for updates (no connection to GitHub?).") from exc
    if not isinstance(data, dict):
        raise UpdateError("Unexpected reply from GitHub.")
    tag, page = data.get("tag_name"), data.get("html_url")
    latest, mine = parse_version(tag), parse_version(current)
    if latest is None or not isinstance(page, str) or not page.startswith(PAGE_PREFIX):
        raise UpdateError("Unexpected reply from GitHub.")
    if mine is not None and latest <= mine:
        return None
    version = ".".join(map(str, latest))
    suffix = asset_suffix() if suffix is None else suffix
    for a in data.get("assets") if isinstance(data.get("assets"), list) else []:
        if not isinstance(a, dict):
            continue
        name, url, size, digest = a.get("name"), a.get("browser_download_url"), a.get("size"), a.get("digest")
        if not (isinstance(name, str) and SAFE_ASSET.fullmatch(name) and suffix and name.endswith(suffix)):
            continue
        if not (isinstance(url, str) and url.startswith(DOWNLOAD_PREFIX)):
            continue
        if not (isinstance(size, int) and 0 < size <= MAX_FILE):
            continue
        sha = digest[7:].lower() if isinstance(digest, str) and digest.startswith("sha256:") else None
        if sha is not None and not re.fullmatch(r"[0-9a-f]{64}", sha):
            sha = None
        return Update(version, page, name, url, size, sha)
    return Update(version, page)


def download(update: Update, http: httpx.Client, dest_dir: Path, progress=lambda done, total: None) -> Path:
    """Fetch this platform's file into dest_dir and verify it. Refuses files GitHub gave no sha256 digest for."""
    if not update.asset_url or not update.asset_name:
        raise UpdateError("This release has no download for your computer.")
    if not update.sha256:
        raise UpdateError("This release has no checksum, so it can't be verified. Download it from the release page.")
    url = update.asset_url
    for _ in range(5):  # GitHub sends release files through a redirect to its file host
        try:
            with http.stream("GET", url, headers={"User-Agent": HEADERS["User-Agent"]},
                             follow_redirects=False, timeout=60) as r:
                if r.is_redirect:
                    url = r.headers.get("location", "")
                    parts = urlsplit(url)
                    if parts.scheme != "https" or parts.hostname not in REDIRECT_HOSTS:
                        raise UpdateError("The download was redirected somewhere unexpected.")
                    continue
                if r.status_code != 200:
                    raise UpdateError("The download failed.")
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / update.asset_name  # the name passed SAFE_ASSET, so no path tricks
                tmp = dest.with_name(dest.name + ".part")
                h, done = hashlib.sha256(), 0
                try:
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_bytes():
                            done += len(chunk)
                            if done > update.asset_size:
                                raise UpdateError("The download is bigger than expected.")
                            h.update(chunk)
                            f.write(chunk)
                            progress(done, update.asset_size)
                except BaseException:
                    tmp.unlink(missing_ok=True)  # never leave half a file behind
                    raise
                break
        except httpx.HTTPError as exc:
            raise UpdateError("The download failed (connection lost?).") from exc
    else:
        raise UpdateError("Too many redirects.")
    if done != update.asset_size or h.hexdigest() != update.sha256:
        tmp.unlink(missing_ok=True)
        raise UpdateError("The download didn't match its checksum, so it was deleted.")
    os.replace(tmp, dest)
    return dest
