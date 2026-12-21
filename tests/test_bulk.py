"""Bulk apply end to end: plan (dry run) -> run -> revert, with a fake SteamGridDB."""
import httpx
import pytest

from steamart import apply, bulk, sgdb
from steamart.artnames import Art
from steamart.backup import BackupStore
from steamart.steam.library import Game
from tests.fakesteam import PNG_1X1

CDN = "https://cdn2.steamgriddb.com"


def fake_sgdb(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.startswith("/api/v2/search/autocomplete/"):
        return httpx.Response(200, json={"success": True, "data": [{"id": 77, "name": "My Emu Game"}]})
    if path.startswith("/api/v2/grids/"):
        assets = [{"id": 1, "score": 2, "url": f"{CDN}/grid/low.png", "thumb": f"{CDN}/thumb/low.png"},
                  {"id": 2, "score": 9, "url": f"{CDN}/grid/best.png", "thumb": f"{CDN}/thumb/best.png"}]
        return httpx.Response(200, json={"success": True, "data": assets})
    if request.url.host == "cdn2.steamgriddb.com":
        return httpx.Response(200, content=PNG_1X1, headers={"Content-Type": "image/png"})
    return httpx.Response(404, json={"success": False, "errors": ["Game not found."]})


@pytest.fixture
def setup(tmp_path):
    transport = httpx.MockTransport(fake_sgdb)
    client = sgdb.Client("test-key", tmp_path / "cache", transport=transport, min_interval=0)
    http = httpx.Client(transport=transport)
    grid = tmp_path / "grid"
    grid.mkdir()
    (grid / "620p.jpg").write_bytes(b"\xff\xd8\xff old art")  # existing custom art must be left alone
    return client, http, grid, BackupStore(tmp_path / "backups")


def test_plan_run_revert(setup):
    client, http, grid, store = setup
    games = [Game(620, "Portal 2"), Game(400, "Portal"), Game(3001019365, "My Emu Game", kind="shortcut")]

    jobs = bulk.missing(games, grid, [Art.CAPSULE])
    assert [j.game.appid for j in jobs] == [400, 3001019365]  # Portal 2 already has art

    seen = []
    bulk.plan(jobs, client, progress=lambda d, t: seen.append((d, t)))
    assert seen[-1] == (2, 2)
    assert all(j.asset["id"] == 2 for j in jobs)  # top score wins
    assert not (grid / "400p.png").exists()  # dry run wrote nothing

    bulk.run(jobs, http, grid, store)
    assert all(j.done and not j.error for j in jobs)
    assert (grid / "400p.png").read_bytes() == PNG_1X1
    assert (grid / "3001019365p.png").is_file()
    assert (grid / "620p.jpg").is_file()

    store.revert_all(grid)
    assert not (grid / "400p.png").exists() and (grid / "620p.jpg").is_file()


def test_cancel_and_steam_running(setup):
    client, http, grid, store = setup
    jobs = bulk.plan(bulk.missing([Game(400, "Portal")], grid, [Art.CAPSULE]), client, cancelled=lambda: True)
    assert jobs[0].asset is None  # cancelled before any request

    bulk.plan(jobs, client)
    with pytest.raises(apply.SteamRunningError):
        bulk.run(jobs, http, grid, store, steam_running=lambda: True)
    assert not (grid / "400p.png").exists()


def test_invalid_key_stops_plan(tmp_path):
    transport = httpx.MockTransport(lambda r: httpx.Response(401, json={"success": False, "errors": ["bad key"]}))
    client = sgdb.Client("bad", tmp_path, transport=transport, min_interval=0)
    with pytest.raises(sgdb.InvalidKeyError):
        bulk.plan([bulk.Job(Game(400, "Portal"), Art.CAPSULE)], client)


def test_steam_running_checked_before_any_download(setup):
    client, http, grid, store = setup
    downloads = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: downloads.append(r) or fake_sgdb(r)))
    jobs = bulk.plan(bulk.missing([Game(400, "Portal"), Game(401, "X")], grid, [Art.CAPSULE]), client)
    with pytest.raises(apply.SteamRunningError):
        bulk.run(jobs, http, grid, store, steam_running=lambda: True)
    assert downloads == []
    bulk.run(jobs, http, grid, store, steam_running=lambda: False)  # the user said "apply anyway"
    assert len(downloads) == 2 and all(j.done for j in jobs)


def test_plan_survives_malformed_entries():
    class Client:
        def assets(self, art, steam_appid, **kw):
            if steam_appid == 1:
                return [{"id": 1, "score": "high"}, {"id": 2, "score": 3}]  # mixed types: top() raises TypeError
            return [{"id": 3, "score": 1}]

        def search(self, name):
            return [{"name": "no id"}]  # KeyError

    jobs = [bulk.Job(Game(1, "A"), Art.CAPSULE), bulk.Job(Game(9, "S", kind="shortcut"), Art.CAPSULE),
            bulk.Job(Game(2, "B"), Art.CAPSULE)]
    bulk.plan(jobs, Client())
    assert jobs[0].error and jobs[1].error and jobs[2].asset == {"id": 3, "score": 1}


def test_plan_asks_for_webp_only_when_animated(setup):
    client, *_ = setup
    seen = []
    real = client.assets
    client.assets = lambda art, **kw: seen.append((art, kw["types"], kw["mimes"])) or real(art, **kw)
    jobs = [bulk.Job(Game(620, "Portal 2"), Art.CAPSULE), bulk.Job(Game(620, "Portal 2"), Art.ICON)]
    bulk.plan(jobs, client)  # no filters: static, PNG/JPEG as before
    animated = {"types": ("animated",)}
    bulk.plan(jobs, client, {Art.CAPSULE: animated, Art.ICON: animated})
    assert seen == [(Art.CAPSULE, ("static",), ("image/png", "image/jpeg")), (Art.ICON, ("static",), ("image/png",)),
                    (Art.CAPSULE, ("animated",), ("image/png", "image/jpeg", "image/webp")),
                    (Art.ICON, ("animated",), ("image/png",))]  # SteamGridDB icons are never WebP


def test_missing_with_steam_path_skips_steam_art(tmp_path):
    steam = tmp_path / "steam"
    (steam / "appcache" / "librarycache").mkdir(parents=True)
    (steam / "appcache" / "librarycache" / "620_library_600x900.jpg").write_bytes(b"x")
    grid = tmp_path / "grid"
    grid.mkdir()
    games = [Game(620, "Portal 2"), Game(3001019365, "Emu", kind="shortcut")]
    assert [j.game.appid for j in bulk.missing(games, grid, [Art.CAPSULE])] == [620, 3001019365]
    assert [j.game.appid for j in bulk.missing(games, grid, [Art.CAPSULE], steam)] == [3001019365]
