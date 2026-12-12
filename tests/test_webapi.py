import httpx
import pytest

from steamart.steam import webapi
from steamart.steam.paths import STEAMID64_BASE

KEY = "SECRETKEY123"
ID = STEAMID64_BASE + 22202


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def reply(json=None, status=200):
    return client(lambda req: httpx.Response(status, json=json))


def test_parses_games_and_skips_junk():
    seen = []

    def handler(req):
        seen.append(req)
        games = [{"appid": 10, "name": "A"}, {"appid": "x", "name": "B"}, {"appid": 0, "name": "C"},
                 {"appid": 5}, {"appid": 6, "name": ""}, "junk", {"appid": 7, "name": "N" * 500}]
        return httpx.Response(200, json={"response": {"game_count": 7, "games": games}})

    games = webapi.owned_games(KEY, ID, client(handler))
    assert [(g.appid, g.installed) for g in games] == [(10, False), (7, False)]
    assert len(games[1].name) == 300
    assert seen[0].url.host == "api.steampowered.com" and seen[0].url.params["key"] == KEY


def test_empty_games_list_is_fine():
    assert webapi.owned_games(KEY, ID, reply({"response": {"game_count": 0, "games": []}})) == []


def failing(exc):
    def handler(req):
        raise exc
    return client(handler)


@pytest.mark.parametrize("http, error", [
    (reply({"response": {}}), webapi.PrivateProfileError),
    (reply({}, 401), webapi.InvalidWebKeyError),
    (reply({}, 403), webapi.InvalidWebKeyError),
    (reply({}, 500), webapi.WebAPIError),
    (reply(["nope"]), webapi.WebAPIError),
    (client(lambda r: httpx.Response(200, content=b"not json")), webapi.WebAPIError),
    (client(lambda r: httpx.Response(200, content=b"x" * (webapi.MAX_BYTES + 1))), webapi.WebAPIError),
    (failing(httpx.ConnectError(f"boom {KEY}")), webapi.WebAPIOffline),
])
def test_errors_never_leak_key(http, error):
    with pytest.raises(error) as e:
        webapi.owned_games(KEY, ID, http)
    assert isinstance(e.value, webapi.WebAPIError)
    assert KEY not in str(e.value) and e.value.__cause__ is None and (e.value.__context__ is None or e.value.__suppress_context__)


def test_messages():
    with pytest.raises(webapi.PrivateProfileError, match="game details are private"):
        webapi.owned_games(KEY, ID, reply({"response": {}}))
    with pytest.raises(webapi.WebAPIError, match="^Steam Web API error 500$"):
        webapi.owned_games(KEY, ID, reply({}, 500))


def test_bad_steamid():
    with pytest.raises(ValueError):
        webapi.owned_games(KEY, 5, reply({}))
