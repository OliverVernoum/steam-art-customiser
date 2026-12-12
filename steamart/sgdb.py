"""SteamGridDB API v2 client: rate limited, retrying, disk cached, strict about what it accepts."""
import hashlib
import json
import random
import re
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


def _is_sgdb_url(url, host_ok=lambda h: h == "steamgriddb.com" or h.endswith(".steamgriddb.com")):
    if not isinstance(url, str):
        return False
    p = urllib.parse.urlsplit(url)
    return p.scheme == "https" and bool(p.hostname) and host_ok(p.hostname)


def _is_webp(b):
    return b[:4] == b"RIFF" and b[8:12] == b"WEBP"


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

    def clear_cache(self):
        for sub in ("api", "thumbs"):
            for f in (self._dir / sub).glob("*"):
                f.unlink(missing_ok=True)

    # --- low level ---
    def _wait_turn(self):
        with self._lock:
            now = self._now()
            if now < self._next_ok:
                self._sleep(self._next_ok - now)
                now = self._next_ok
            self._next_ok = now + self._min_interval

    def _send(self, url, params=None, *, stream_cap=None, headers=None, paced=True):
        """GET with retries (and API spacing unless paced=False). Returns (response, body bytes)."""
        for attempt in range(self._max_retries + 1):
            if paced:
                self._wait_turn()
            delay = min(2 ** attempt, 60) + random.random()
            try:
                with self._http.stream("GET", url, params=params, headers=headers) as r:
                    body = b""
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
                    delay = min(float(retry_after), 60)
                except (TypeError, ValueError):
                    pass
                self._sleep(delay)
                continue
            if status >= 400:
                raise SGDBError(f"SteamGridDB error {status}", status)
            return resp, body

    def _cache_path(self, sub, *parts):
        return self._dir / sub / hashlib.sha256("|".join(parts).encode()).hexdigest()

    def _get(self, path, query=None):
        query = {k: v for k, v in (query or {}).items() if v not in (None, "")}
        cp = self._cache_path("api", path, *(f"{k}={v}" for k, v in sorted(query.items())))
        cp = cp.with_suffix(".json")
        try:
            cached = json.loads(cp.read_text())
            if self._now() - cached["time"] < self._ttl:
                return cached["data"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        _, body = self._send(BASE + path, query, headers={"Authorization": f"Bearer {self._key}"})
        try:
            doc = json.loads(body)
        except ValueError:
            raise SGDBError("SteamGridDB sent invalid JSON") from None
        if not isinstance(doc, dict) or doc.get("success") is not True:
            raise SGDBError("SteamGridDB reported failure")
        data = doc.get("data")
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps({"time": self._now(), "data": data}))
        return data

    # --- API ---
    def search(self, term):
        return self._get("/search/autocomplete/" + urllib.parse.quote(term, safe=""))

    def game_by_steam_appid(self, appid):
        return self._get(f"/games/steam/{self._pos(appid)}")

    @staticmethod
    def _pos(n):
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
            raise ValueError(f"expected a positive int, got {n!r}")
        return n

    def assets(self, art, *, steam_appid=None, game_id=None, styles=(), dimensions=(), mimes=(), types=(),
               nsfw="false", humor="any", epilepsy="any", page=0):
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
        return [a for a in data if isinstance(a, dict) and isinstance(a.get("id"), int)
                and not isinstance(a["id"], bool) and _is_sgdb_url(a.get("url")) and _is_sgdb_url(a.get("thumb"))]

    def thumbnail(self, url) -> bytes:
        if not _is_sgdb_url(url, lambda h: h.endswith(".steamgriddb.com")):
            raise SGDBError("refusing to fetch image from that host")
        cp = self._cache_path("thumbs", url)
        try:
            return cp.read_bytes()
        except OSError:
            pass
        with self._thumb_slots:
            resp, body = self._send(url, stream_cap=MAX_IMAGE, paced=False)
        if not resp.headers.get("Content-Type", "").startswith("image/"):
            raise SGDBError("not an image")
        if not (body.startswith(_MAGIC) or _is_webp(body)):
            raise SGDBError("unrecognised image data")
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_bytes(body)
        return body
