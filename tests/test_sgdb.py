import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from steamart.artnames import Art
from steamart import sgdb

KEY = "SECRETKEY123"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
GOOD = {"id": 5, "score": 3, "url": "https://cdn2.steamgriddb.com/a.png", "thumb": "https://cdn2.steamgriddb.com/t.png"}


def make(handler, tmp_path, **kw):
    c = sgdb.Client(KEY, tmp_path, transport=httpx.MockTransport(handler), min_interval=0, **kw)
    c.sleeps = []
    c._sleep = c.sleeps.append
    return c


def ok(data):
    return httpx.Response(200, json={"success": True, "data": data})


def test_auth_query_defaults(tmp_path):
    seen = []

    def h(req):
        seen.append(req)
        return ok([])
    make(h, tmp_path).assets(Art.CAPSULE, steam_appid=10)
    r = seen[0]
    assert r.headers["Authorization"] == f"Bearer {KEY}"
    assert r.url.path == "/api/v2/grids/steam/10"
    assert r.url.params["dimensions"] == "600x900,342x482,660x930"
    assert r.url.params["nsfw"] == "false"


def test_validation(tmp_path):
    c = make(lambda r: ok([]), tmp_path)
    with pytest.raises(ValueError):
        c.assets(Art.HERO)
    with pytest.raises(ValueError):
        c.assets(Art.HERO, steam_appid=1, game_id=2)
    with pytest.raises(ValueError):
        c.assets(Art.HERO, steam_appid=0)
    with pytest.raises(ValueError):
        c.assets(Art.HERO, steam_appid=1, nsfw="yes")
    with pytest.raises(ValueError):
        c.assets(Art.HERO, steam_appid=1, styles=("Bad Style",))


def test_invalid_key_and_no_leak(tmp_path):
    c = make(lambda r: httpx.Response(401), tmp_path)
    with pytest.raises(sgdb.InvalidKeyError) as e:
        c.search("x")
    assert e.value.status == 401
    assert KEY not in str(e.value) and KEY not in repr(c)


def test_retry_after_then_ok(tmp_path):
    n = []

    def h(req):
        n.append(1)
        return httpx.Response(429, headers={"Retry-After": "7"}) if len(n) == 1 else ok([])
    c = make(h, tmp_path)
    assert c.search("x") == []
    assert 7.0 in c.sleeps


def test_500_exhausted(tmp_path):
    n = []

    def h(req):
        n.append(1)
        return httpx.Response(500)
    c = make(h, tmp_path, max_retries=2)
    with pytest.raises(sgdb.SGDBError) as e:
        c.search("x")
    assert e.value.status == 500 and len(n) == 3


def test_offline(tmp_path):
    def h(req):
        raise httpx.ConnectError("down")
    with pytest.raises(sgdb.OfflineError) as e:
        make(h, tmp_path, max_retries=1).search("x")
    assert KEY not in str(e.value)


def test_cache_and_expiry(tmp_path):
    n = []

    def h(req):
        n.append(1)
        return ok([])
    c = make(h, tmp_path, ttl=100)
    t = [1000.0]
    c._now = lambda: t[0]
    c.search("a"); c.search("a")
    assert len(n) == 1
    t[0] += 101
    c.search("a")
    assert len(n) == 2
    c.clear_cache()
    c.search("a")
    assert len(n) == 3


@pytest.mark.parametrize("resp", [
    httpx.Response(200, content=b"not json"),
    httpx.Response(200, json={"success": False, "errors": ["x"]}),
    httpx.Response(200, json=[1]),
])
def test_bad_response_not_cached(tmp_path, resp):
    c = make(lambda r: resp, tmp_path)
    with pytest.raises(sgdb.SGDBError):
        c.search("x")
    assert not list((tmp_path / "api").glob("*")) if (tmp_path / "api").exists() else True


def test_foreign_host_filtered(tmp_path):
    bad = dict(GOOD, id=6, url="https://evil.example/a.png")
    http = dict(GOOD, id=7, thumb="http://cdn2.steamgriddb.com/t.png")
    noid = {"url": GOOD["url"], "thumb": GOOD["thumb"]}
    c = make(lambda r: ok([GOOD, bad, http, noid]), tmp_path)
    got = c.assets(Art.LOGO, game_id=3)
    assert [a["id"] for a in got] == [5]
    assert sgdb.top([GOOD, dict(GOOD, id=9, score=10)])["id"] == 9


def test_thumbnail(tmp_path):
    def h(req):
        return httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"})
    c = make(h, tmp_path)
    assert c.thumbnail(GOOD["thumb"]) == PNG
    for url in ("https://evil.example/t.png", "http://cdn2.steamgriddb.com/t.png", "https://steamgriddb.com/t.png"):
        with pytest.raises(sgdb.SGDBError):
            c.thumbnail(url)


@pytest.mark.parametrize("content,ctype", [
    (PNG, "text/html"),
    (b"<html>not an image</html>", "image/png"),
    (PNG + b"0" * sgdb.MAX_IMAGE, "image/png"),
])
def test_thumbnail_rejects(tmp_path, content, ctype):
    c = make(lambda r: httpx.Response(200, content=content, headers={"Content-Type": ctype}), tmp_path)
    with pytest.raises(sgdb.SGDBError):
        c.thumbnail(GOOD["thumb"])


def test_asset_page():
    assert sgdb.asset_page(Art.HERO, 4) == "https://www.steamgriddb.com/hero/4"


def png_handler(req):
    return httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"})


def test_thumbnails_skip_api_pacing(tmp_path):
    c = make(png_handler, tmp_path)
    c._min_interval = 0.5
    c._now = lambda: 100.0  # frozen clock: any paced call after the first must sleep
    for i in range(5):
        c.thumbnail(f"https://cdn2.steamgriddb.com/t{i}.png")
    assert c.sleeps == []


def test_api_calls_still_paced(tmp_path):
    c = make(lambda r: ok([]), tmp_path)
    c._min_interval = 0.5
    c._now = lambda: 100.0
    c.search("a")
    c.search("b")
    assert c.sleeps == [0.5]


def test_thumbnail_concurrency_capped(tmp_path):
    lock = threading.Lock()
    state = {"now": 0, "max": 0}

    def h(req):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.01)  # real delay so overlapping requests actually overlap
        with lock:
            state["now"] -= 1
        return png_handler(req)
    c = make(h, tmp_path, max_thumb_downloads=3)
    with ThreadPoolExecutor(12) as ex:
        list(ex.map(lambda i: c.thumbnail(f"https://cdn2.steamgriddb.com/t{i}.png"), range(12)))
    assert 1 < state["max"] <= 3


def test_thumbnail_cache_hit_skips_network(tmp_path):
    calls = []
    c = make(lambda r: calls.append(1) or png_handler(r), tmp_path)
    url = GOOD["thumb"]
    c.thumbnail(url)
    for _ in range(6):  # all slots held: a cache hit must not need one
        c._thumb_slots.acquire()
    assert c.thumbnail(url) == PNG and len(calls) == 1
