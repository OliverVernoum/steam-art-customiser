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


# --- owned_games_cached ---

class Net:
    """Mock Steam: counts requests; set .fail to an exception or .status to change behaviour."""
    def __init__(self, games=({"appid": 10, "name": "A"},)):
        self.games, self.count, self.fail, self.status = list(games), 0, None, 200
        self.http = client(self.handle)

    def handle(self, req):
        self.count += 1
        if self.fail:
            raise self.fail
        return httpx.Response(self.status, json={"response": {"games": self.games}})


def cached(net, tmp_path, t, **kw):
    return webapi.owned_games_cached(KEY, ID, net.http, tmp_path / "c", now=lambda: t, **kw)


def test_cache_fetch_then_hit_then_expire_then_force(tmp_path):
    net = Net()
    assert [g.appid for g in cached(net, tmp_path, 1000)] == [10]
    assert net.count == 1 and (tmp_path / "c" / f"{ID}.json").exists()
    assert cached(net, tmp_path, 1000 + 100)[0].name == "A" and net.count == 1
    cached(net, tmp_path, 1000 + 6 * 3600 + 1)
    assert net.count == 2
    cached(net, tmp_path, 1000 + 6 * 3600 + 2, force=True)
    assert net.count == 3


def test_cache_never_stores_key(tmp_path):
    cached(Net(), tmp_path, 1)
    assert KEY.encode() not in (tmp_path / "c" / f"{ID}.json").read_bytes()
    assert [p.name for p in (tmp_path / "c").iterdir()] == [f"{ID}.json"]  # no temp leftovers


def test_offline_uses_stale_cache_or_raises(tmp_path):
    net = Net()
    with pytest.raises(webapi.WebAPIOffline):
        net.fail = httpx.ConnectError("x")
        cached(net, tmp_path, 1)
    net.fail = None
    cached(net, tmp_path, 1)
    net.fail = httpx.ConnectError("x")
    assert [g.appid for g in cached(net, tmp_path, 10**9)] == [10]


def test_invalid_key_not_hidden_by_cache(tmp_path):
    net = Net()
    cached(net, tmp_path, 1)
    net.status = 403
    with pytest.raises(webapi.InvalidWebKeyError):
        cached(net, tmp_path, 10**9)


@pytest.mark.parametrize("junk", [
    b"not json", b"[]", b'{"time": "x", "games": []}', b'{"time": 1e12, "games": 5}',
    b'{"time": 1e12, "games": [{"appid": 0, "name": "x"}]}',
    b'{"time": 1e12, "games": [{"appid": 1, "name": "' + b"N" * 301 + b'"}]}',
    b'{"time": 1e12, "games": ["junk"]}',
    b" " * (webapi.MAX_BYTES + 1),
])
def test_junk_cache_is_ignored(tmp_path, junk):
    d = tmp_path / "c"
    d.mkdir()
    (d / f"{ID}.json").write_bytes(junk)
    net = Net()
    assert [g.appid for g in cached(net, tmp_path, 5)] == [10] and net.count == 1


def test_cached_bad_steamid(tmp_path):
    with pytest.raises(ValueError):
        webapi.owned_games_cached(KEY, 5, Net().http, tmp_path)


def test_cache_write_failure_still_returns_games(tmp_path, monkeypatch):
    def full_disk(*a, **k):
        raise OSError("No space left on device")
    monkeypatch.setattr(webapi.os, "replace", full_disk)
    assert [g.appid for g in cached(Net(), tmp_path, 1)] == [10]
    assert list((tmp_path / "c").iterdir()) == []  # temp file cleaned up
