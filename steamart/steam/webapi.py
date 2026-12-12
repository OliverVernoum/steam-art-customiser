"""Optional Steam Web API call: list owned games so uninstalled ones show up too.

The user's own key travels in the URL query, so it must never reach an error message or a log.
"""
import json
import logging
import os
import tempfile
import time
from pathlib import Path

import httpx

from .library import Game
from .paths import STEAMID64_BASE

# httpx logs full request URLs at INFO, which would put the key in the logs.
logging.getLogger("httpx").setLevel(logging.WARNING)

URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
MAX_BYTES = 10_000_000
PRIVATE = ("Your Steam profile's game details are private, so Steam won't list owned games. "
           "Set Game details to Public in Steam privacy settings, or just use installed games.")


class WebAPIError(Exception):
    pass


class InvalidWebKeyError(WebAPIError):
    pass


class WebAPIOffline(WebAPIError):
    pass


class PrivateProfileError(WebAPIError):
    pass


def owned_games(api_key: str, steamid64: int, http: httpx.Client) -> list[Game]:
    if not isinstance(steamid64, int) or steamid64 <= STEAMID64_BASE:
        raise ValueError("bad steamid64")
    params = {"key": api_key, "steamid": steamid64, "include_appinfo": 1,
              "include_played_free_games": 1, "format": "json"}
    try:
        with http.stream("GET", URL, params=params, follow_redirects=False) as r:
            status = r.status_code
            body = b""
            if status < 400:
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise WebAPIError("Steam Web API response too large") from None
    except httpx.HTTPError:  # message may contain the URL, so drop it
        raise WebAPIOffline("Can't reach the Steam Web API.") from None
    if status in (401, 403):
        raise InvalidWebKeyError("Steam rejected the Web API key.") from None
    if status >= 400:
        raise WebAPIError(f"Steam Web API error {status}") from None
    try:
        response = httpx.Response(200, content=body).json()["response"]
        if not isinstance(response, dict):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        raise WebAPIError("Steam Web API sent an unexpected reply.") from None
    if not response:
        raise PrivateProfileError(PRIVATE)
    games = []
    for g in response.get("games") or []:
        if not isinstance(g, dict):
            continue
        appid, name = g.get("appid"), g.get("name")
        if (isinstance(appid, int) and not isinstance(appid, bool) and 0 < appid <= 0xFFFFFFFF
                and isinstance(name, str) and name):
            games.append(Game(appid, name[:300], installed=False))
    return games


def _read_cache(path: Path):
    """Return (time, games) from the cache file, or None if missing or not trustworthy."""
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        t, raw = data["time"], data["games"]
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not isinstance(raw, list):
            return None
        games = []
        for g in raw:  # same checks as owned_games: one bad entry makes the whole file suspect
            appid, name = g["appid"], g["name"]
            if (not isinstance(appid, int) or isinstance(appid, bool) or not 0 < appid <= 0xFFFFFFFF
                    or not isinstance(name, str) or len(name) > 300):
                return None
            games.append(Game(appid, name, installed=False))
        return t, games
    except (OSError, ValueError, KeyError, TypeError):  # TypeError: entry/data not a dict
        return None


def owned_games_cached(api_key: str, steamid64: int, http: httpx.Client, cache_dir: Path, *,
                       ttl: float = 6 * 3600, force: bool = False, now=time.time) -> list[Game]:
    """owned_games() with a disk cache. The API key is never written to disk."""
    if not isinstance(steamid64, int) or steamid64 <= STEAMID64_BASE:
        raise ValueError("bad steamid64")  # also keeps the file name safe
    path = Path(cache_dir) / f"{steamid64}.json"
    cached = _read_cache(path)
    if cached and not force and now() - cached[0] < ttl:
        return cached[1]
    try:
        games = owned_games(api_key, steamid64, http)
    except WebAPIOffline:
        if cached:  # stale list beats an empty library when the network is down
            return cached[1]
        raise  # other errors (bad key, private profile) must not be hidden by old data
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"time": now(), "games": [{"appid": g.appid, "name": g.name} for g in games]}, f)
        os.replace(tmp, path)  # readers never see a half-written file
    except OSError:  # disk full / read-only: the games are still good, we just can't cache them
        if tmp:
            Path(tmp).unlink(missing_ok=True)
    return games
