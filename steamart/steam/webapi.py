"""Optional Steam Web API call: list owned games so uninstalled ones show up too.

The user's own key travels in the URL query, so it must never reach an error message or a log.
"""
import logging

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
