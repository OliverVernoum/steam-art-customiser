"""SteamGridDB API v2 client: rate limited, retrying, disk cached, strict about what it accepts."""
import hashlib
import json
import math
import os
import random
import re
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import httpx

from steamart.artnames import Art

BASE = "https://www.steamgriddb.com/api/v2"
ENDPOINT = {Art.CAPSULE: "grids", Art.WIDE: "grids", Art.HERO: "heroes", Art.LOGO: "logos", Art.ICON: "icons"}
_PAGE = {Art.CAPSULE: "grid", Art.WIDE: "grid", Art.HERO: "hero", Art.LOGO: "logo", Art.ICON: "icon"}
DEFAULT_DIMENSIONS = {Art.CAPSULE: ("600x900", "342x482", "660x930"), Art.WIDE: ("920x430", "460x215")}

GRID_STYLES = ("alternate", "blurred", "white_logo", "material", "no_logo")
GRID_DIMENSIONS = ("460x215", "920x430", "600x900", "342x482", "660x930", "512x512", "1024x1024")
HERO_STYLES = ("alternate", "blurred", "material")
HERO_DIMENSIONS = ("1920x620", "3840x1240", "1600x650")
LOGO_STYLES = ("official", "white", "black", "custom")
ICON_STYLES = ("official", "custom")
MIMES = ("image/png", "image/jpeg", "image/webp")
TYPES = ("static", "animated")

MAX_JSON = 5_000_000
MAX_IMAGE = 10_000_000
MAX_VIDEO = 8_000_000  # animated previews are ~2 MB WebM clips
PAGE_SIZE = 50
CACHE_MAX_AGE = 7 * 86400  # older cache files are ignored and overwritten on the next write
_MAX_TEXT = 200
_TOKEN = re.compile(r"^[a-z0-9_/.\-]+$")
_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8", b"\x00\x00\x01\x00")


class SGDBError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class InvalidKeyError(SGDBError):
    pass


class OfflineError(SGDBError):
    pass


def asset_page(art: Art, asset_id: int) -> str:
    return f"https://www.steamgriddb.com/{_PAGE[art]}/{asset_id}"


def top(assets):
    # SGDB doesn't document its sort order, so pick the best score ourselves.
    return max(assets, key=lambda a: a.get("score") or 0, default=None)


def is_sgdb_url(url):
    if not isinstance(url, str):
        return False
    p = urllib.parse.urlsplit(url)
    return p.scheme == "https" and bool(p.hostname) and p.hostname.endswith(".steamgriddb.com")


def is_video(url):
    """True for a thumbnail that is a video: SteamGridDB previews animated art as .webm, which no image decoder reads."""
    return isinstance(url, str) and urllib.parse.urlsplit(url).path.lower().endswith((".webm", ".mp4"))


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v, cap=_MAX_TEXT):
    # Remote text ends up in rich-text labels, so only ever hand on plain, bounded strings.
    if isinstance(v, list):
        v = ", ".join(x for x in v if isinstance(x, str))
    return v[:cap] if isinstance(v, str) else ""


def _clean_asset(a):
    if not (isinstance(a, dict) and _int(a.get("id")) and a["id"] > 0 and is_sgdb_url(a.get("url"))
            and is_sgdb_url(a.get("thumb"))):
        return None
    score = a.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
        return None
    author = a.get("author")
    out = {"id": a["id"], "url": a["url"], "thumb": a["thumb"], "score": score,
           "style": _text(a.get("style")), "mime": _text(a.get("mime")), "notes": _text(a.get("notes")),
           "author": {"name": _text(author.get("name") if isinstance(author, dict) else "", 100)}}
    for k in ("width", "height"):
        if _int(a.get(k)):
            out[k] = a[k]
    return out


def _clean_game(g):
    if not (isinstance(g, dict) and _int(g.get("id")) and g["id"] > 0 and isinstance(g.get("name"), str)):
        return None
    out = {"id": g["id"], "name": g["name"][:300]}
    ts = g.get("release_date")
    if _int(ts) and 0 < ts < 4102444800:
        out["release_date"] = ts
    if isinstance(g.get("types"), list):
        out["types"] = [t[:_MAX_TEXT] for t in g["types"] if isinstance(t, str)]
    return out


def _is_webp(b):
    return b[:4] == b"RIFF" and b[8:12] == b"WEBP"


def _is_video(b):
    return b[:4] == b"\x1a\x45\xdf\xa3" or b[4:8] == b"ftyp"  # WebM (EBML) or MP4


class Client:
    def __init__(self, api_key, cache_dir: Path, *, transport=None, min_interval=0.5, ttl=86400, max_retries=4,
                 max_thumb_downloads=6):
        self._key = api_key
        self._dir = Path(cache_dir)
        self._min_interval = min_interval
        self._ttl = ttl
        self._max_retries = max_retries
        self._http = httpx.Client(transport=transport, timeout=15, follow_redirects=False)
        self._lock = threading.Lock()
        # Thumbnails come from the CDN, not the API: skip API pacing but cap parallel downloads to stay polite.
        self._thumb_slots = threading.BoundedSemaphore(max_thumb_downloads)
        self._next_ok = 0.0
        self._sleep = time.sleep
        self._now = time.time

    def __repr__(self):
        return "Client(...)"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._http.close()

    # --- low level ---
    def _wait_turn(self):
        with self._lock:
            now = self._now()
            if now < self._next_ok:
                self._sleep(self._next_ok - now)
                now = self._next_ok
            self._next_ok = now + self._min_interval

    def _send(self, url, params=None, *, stream_cap=None, headers=None, paced=True, want_type=None):
        """GET with retries (and API spacing unless paced=False). Returns (response, body bytes).

        want_type: a Content-Type prefix; any other type is refused before the body is downloaded."""
        for attempt in range(self._max_retries + 1):
            if paced:
                self._wait_turn()
            delay = min(2 ** attempt, 60) + random.random()
            try:
                with self._http.stream("GET", url, params=params, headers=headers) as r:
                    body = b""
                    ctype = r.headers.get("Content-Type", "")
                    if want_type and r.status_code < 400 and not ctype.startswith(want_type):
                        raise SGDBError("unexpected content type", r.status_code)
                    if r.status_code < 400 or r.status_code in (401, 403, 404):
                        cap = stream_cap or MAX_JSON
                        for chunk in r.iter_bytes():
                            body += chunk
                            if len(body) > cap:
                                raise SGDBError("response too large", r.status_code)
                    status = r.status_code
                    retry_after = r.headers.get("Retry-After")
                    resp = r
            except httpx.TransportError:
                if attempt == self._max_retries:
                    raise OfflineError("could not reach SteamGridDB") from None
                self._sleep(delay)
                continue
            if status in (401, 403):
                raise InvalidKeyError("SteamGridDB rejected the API key", status)
            if status == 429 or status >= 500:
                if attempt == self._max_retries:
                    raise SGDBError(f"SteamGridDB error {status}", status)
                try:
                    wait = float(retry_after)  # an HTTP-date or junk raises and keeps the backoff delay
                    if math.isfinite(wait):
                        delay = min(max(wait, 0), 60)
                except (TypeError, ValueError):
                    pass
                self._sleep(delay)
                continue
            if status >= 400:
                raise SGDBError(f"SteamGridDB error {status}", status)
            return resp, body

    def _cache_path(self, sub, *parts):
        return self._dir / sub / hashlib.sha256("|".join(parts).encode()).hexdigest()

    def _read(self, cp):
        """Bytes of a fresh cache file, else None."""
        try:
            if time.time() - cp.stat().st_mtime > CACHE_MAX_AGE:
                return None
            return cp.read_bytes()
        except OSError:
            return None

    @staticmethod
    def _write(cp, data: bytes):
        """Atomic best-effort cache write; never raises and never follows a symlink."""
        tmp = None
        try:
            if cp.is_symlink():
                return
            cp.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=cp.parent)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, cp)
        except OSError:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _get(self, path, query=None):
        query = {k: v for k, v in (query or {}).items() if v not in (None, "")}
        cp = self._cache_path("api", path, *(f"{k}={v}" for k, v in sorted(query.items())))
        cp = cp.with_suffix(".json")
        raw = self._read(cp)
        if raw is not None:
            try:
                cached = json.loads(raw)
                if self._now() - cached["time"] < self._ttl:
                    return cached["data"]
            except (ValueError, KeyError, TypeError):
                pass  # corrupt cache: refetch
        _, body = self._send(BASE + path, query, headers={"Authorization": f"Bearer {self._key}"})
        try:
            doc = json.loads(body)
        except ValueError:
            raise SGDBError("SteamGridDB sent invalid JSON") from None
        if not isinstance(doc, dict) or doc.get("success") is not True:
            raise SGDBError("SteamGridDB reported failure")
        data = doc.get("data")
        self._write(cp, json.dumps({"time": self._now(), "data": data}).encode())
        return data

    # --- API ---
    def search(self, term):
        data = self._get("/search/autocomplete/" + urllib.parse.quote(term, safe=""))
        if not isinstance(data, list):
            raise SGDBError("unexpected data from SteamGridDB")
        return [g for g in map(_clean_game, data) if g]

    def game_by_steam_appid(self, appid):
        return self._get(f"/games/steam/{self._pos(appid)}")

    @staticmethod
    def _pos(n):
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
            raise ValueError(f"expected a positive int, got {n!r}")
        return n

    def assets(self, art, **kw):
        return self.assets_page(art, **kw)[0]

    def assets_page(self, art, *, steam_appid=None, game_id=None, styles=(), dimensions=(), mimes=(), types=(),
               nsfw="false", humor="any", epilepsy="any", page=0) -> tuple[list[dict], int]:
        """(valid assets, raw count): compare the raw count with PAGE_SIZE to know if more pages exist."""
        if (steam_appid is None) == (game_id is None):
            raise ValueError("give exactly one of steam_appid or game_id")
        kind, ident = ("steam", steam_appid) if steam_appid is not None else ("game", game_id)
        for name, v in (("nsfw", nsfw), ("humor", humor), ("epilepsy", epilepsy)):
            if v not in ("true", "false", "any"):
                raise ValueError(f"{name} must be true, false or any")
        if not isinstance(page, int) or page < 0:
            raise ValueError("page must be >= 0")
        dimensions = tuple(dimensions) or DEFAULT_DIMENSIONS.get(art, ())
        query = {"nsfw": nsfw, "humor": humor, "epilepsy": epilepsy, "page": page}
        for name, vals in (("styles", styles), ("dimensions", dimensions), ("mimes", mimes), ("types", types)):
            for v in vals:
                if not isinstance(v, str) or not _TOKEN.match(v):
                    raise ValueError(f"bad {name} value: {v!r}")
            query[name] = ",".join(vals)
        data = self._get(f"/{ENDPOINT[art]}/{kind}/{self._pos(ident)}", query)
        if not isinstance(data, list):
            raise SGDBError("unexpected data from SteamGridDB")
        return [a for a in map(_clean_asset, data) if a], len(data)

    def thumbnail(self, url) -> bytes:
        if not is_sgdb_url(url):
            raise SGDBError("refusing to fetch image from that host")
        if is_video(url):  # don't download megabytes of video only to reject them
            raise SGDBError("animated preview is a video")
        cp = self._cache_path("thumbs", url)
        cached = self._read(cp)
        if cached is not None and len(cached) <= MAX_IMAGE and (cached.startswith(_MAGIC) or _is_webp(cached)):
            return cached
        with self._thumb_slots:
            _, body = self._send(url, stream_cap=MAX_IMAGE, paced=False, want_type="image/")
        if not (body.startswith(_MAGIC) or _is_webp(body)):
            raise SGDBError("unrecognised image data")
        self._write(cp, body)
        return body

    def preview_video(self, url) -> Path:
        """Animated art's video preview, downloaded to the disk cache. Play the returned file, never the URL."""
        if not (is_sgdb_url(url) and is_video(url)):
            raise SGDBError("refusing to fetch that video")
        cp = self._cache_path("videos", url)
        cached = self._read(cp)
        if cached is not None and len(cached) <= MAX_VIDEO and _is_video(cached):
            return cp
        with self._thumb_slots:
            _, body = self._send(url, stream_cap=MAX_VIDEO, paced=False, want_type="video/")
        if not _is_video(body):
            raise SGDBError("unrecognised video data")
        self._write(cp, body)
        if self._read(cp) != body:  # the cache write is best effort, but the player needs this file
            raise SGDBError("could not save the video preview")
        return cp
