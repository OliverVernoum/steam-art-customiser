import json
import os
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


def test_assets_sanitised(tmp_path):
    evil = dict(GOOD, id=8, style=["a", "<b>x</b>", 5], mime=7, notes=None, author="<h1>x</h1>", width="9", height=40)
    long = dict(GOOD, id=9, author={"name": "n" * 500}, notes="z" * 999)
    junk = [dict(GOOD, id=True), dict(GOOD, id=-1), dict(GOOD, id=10, score=True), dict(GOOD, id=11, score=1e999),
            dict(GOOD, id=12, score="9"), dict(GOOD, id=13, url="https://steamgriddb.com/a.png"), "x", None]
    body = json.dumps({"success": True, "data": [GOOD, evil, long, *junk]}).encode()  # 1e999 parses to inf
    c = make(lambda r: httpx.Response(200, content=body), tmp_path)
    got = c.assets(Art.LOGO, game_id=3)
    assert [a["id"] for a in got] == [5, 8, 9]
    e = got[1]
    assert e["style"] == "a, <b>x</b>" and e["mime"] == "" and e["notes"] == "" and e["author"] == {"name": ""}
    assert "width" not in e and e["height"] == 40
    assert len(got[2]["author"]["name"]) == 100 and len(got[2]["notes"]) == 200
    assert sgdb.top(got)["id"] == 5


def test_assets_page_reports_raw_count(tmp_path):
    c = make(lambda r: ok([GOOD, {"id": "x"}]), tmp_path)
    assets, raw = c.assets_page(Art.LOGO, game_id=3)
    assert len(assets) == 1 and raw == 2 and sgdb.PAGE_SIZE == 50


def test_search_sanitised(tmp_path):
    games = [{"id": 1, "name": "A" * 400, "release_date": 1.5e9, "types": ["steam", 3]},
             {"id": 2, "name": "B", "release_date": 1500000000, "types": ["steam", 3]},
             {"id": 3, "name": "C", "release_date": 9e12}, {"id": 4, "name": 5}, {"id": 0, "name": "Z"}, "x"]
    got = make(lambda r: ok(games), tmp_path).search("a")
    assert [g["id"] for g in got] == [1, 2, 3]
    assert len(got[0]["name"]) == 300 and "release_date" not in got[0] and "release_date" not in got[2]
    assert got[1]["release_date"] == 1500000000 and got[1]["types"] == ["steam"]


@pytest.mark.parametrize("value,expected", [("-5", 0.0), ("nan", None), ("inf", None), ("soon", None),
                                            ("Wed, 21 Oct 2037 07:28:00 GMT", None), ("1000", 60.0), ("0", 0.0)])
def test_retry_after_safe(tmp_path, value, expected):
    n = []

    def h(req):
        n.append(1)
        return httpx.Response(429, headers={"Retry-After": value}) if len(n) == 1 else ok([])
    c = make(h, tmp_path)
    assert c.search("x") == []
    d = c.sleeps[0]
    assert (d == expected) if expected is not None else (1 <= d < 2)  # backoff 2**0 + jitter


def test_cache_write_failure_ignored(tmp_path):
    (tmp_path / "api").write_text("a file where the cache dir should be")
    (tmp_path / "thumbs").write_text("same")
    c = make(png_handler, tmp_path)
    assert c.thumbnail(GOOD["thumb"]) == PNG
    c2 = make(lambda r: ok([]), tmp_path)
    assert c2.search("a") == []


def test_cache_refuses_symlink_and_leaves_no_temp(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("keep")
    c = make(png_handler, tmp_path / "cache")
    cp = c._cache_path("thumbs", GOOD["thumb"])
    cp.parent.mkdir(parents=True)
    cp.symlink_to(victim)
    assert c.thumbnail(GOOD["thumb"]) == PNG
    assert victim.read_text() == "keep"
    assert [f.name for f in cp.parent.iterdir()] == [cp.name]


def test_bad_cache_files_refetched(tmp_path):
    calls = []
    c = make(lambda r: calls.append(1) or png_handler(r), tmp_path)
    cp = c._cache_path("thumbs", GOOD["thumb"])
    cp.parent.mkdir(parents=True)
    cp.write_bytes(b"<script>not an image</script>")
    assert c.thumbnail(GOOD["thumb"]) == PNG and len(calls) == 1
    assert cp.read_bytes() == PNG
    cp.write_bytes(PNG + b"0" * sgdb.MAX_IMAGE)
    assert c.thumbnail(GOOD["thumb"]) == PNG and len(calls) == 2

    api = make(lambda r: ok([]), tmp_path / "api_case")
    ap = api._cache_path("api", "/search/autocomplete/a").with_suffix(".json")
    ap.parent.mkdir(parents=True)
    ap.write_text("{corrupt")
    assert api.search("a") == []


def test_week_old_cache_ignored(tmp_path):
    calls = []
    c = make(lambda r: calls.append(1) or png_handler(r), tmp_path)
    c.thumbnail(GOOD["thumb"])
    cp = c._cache_path("thumbs", GOOD["thumb"])
    old = time.time() - sgdb.CACHE_MAX_AGE - 10
    os.utime(cp, (old, old))
    c.thumbnail(GOOD["thumb"])
    assert len(calls) == 2 and cp.stat().st_mtime > old


def test_animated_query_params(tmp_path):
    seen = []
    c = make(lambda r: seen.append(r.url.params) or ok([dict(GOOD, mime="image/webp")]), tmp_path)
    got = c.assets(Art.HERO, steam_appid=440, types=("animated",), mimes=("image/png", "image/webp"))
    assert seen[0]["types"] == "animated" and seen[0]["mimes"] == "image/png,image/webp"
    assert got[0]["mime"] == "image/webp"
    with pytest.raises(ValueError):
        c.assets(Art.HERO, steam_appid=440, types=("animated,static&nsfw=true",))


def test_video_thumbnail_is_never_downloaded(tmp_path):
    # SteamGridDB previews animated art as .webm: no image decoder reads it, so don't spend megabytes on it.
    calls = []
    c = make(lambda r: calls.append(1) or png_handler(r), tmp_path)
    for url in ("https://cdn2.steamgriddb.com/logo_thumb/a.webm", "https://cdn2.steamgriddb.com/thumb/b.MP4?x=1"):
        assert sgdb.is_video(url)
        with pytest.raises(sgdb.SGDBError):
            c.thumbnail(url)
    assert calls == []
    assert not sgdb.is_video(GOOD["thumb"]) and not sgdb.is_video(None)


def test_thumbnail_wrong_type_refused_before_body(tmp_path):
    read = []

    def body():
        read.append(1)
        yield b"\x1a\x45\xdf\xa3" + b"0" * 100
    c = make(lambda r: httpx.Response(200, content=body(), headers={"Content-Type": "video/webm"}), tmp_path)
    with pytest.raises(sgdb.SGDBError):
        c.thumbnail(GOOD["thumb"])
    assert read == []


WEBM = b"\x1a\x45\xdf\xa3" + b"0" * 40
VIDEO = "https://cdn2.steamgriddb.com/logo_thumb/abc.webm"


def webm_handler(req):
    return httpx.Response(200, content=WEBM, headers={"Content-Type": "video/webm"})


def test_preview_video_is_cached_on_disk(tmp_path):
    calls = []
    c = make(lambda r: calls.append(str(r.url)) or webm_handler(r), tmp_path)
    path = c.preview_video(VIDEO)
    assert path.read_bytes() == WEBM and path.is_relative_to(tmp_path) and calls == [VIDEO]
    assert c.preview_video(VIDEO) == path and len(calls) == 1
    path.write_bytes(b"<html>junk</html>")  # bad cache is refetched, not played
    assert c.preview_video(VIDEO).read_bytes() == WEBM and len(calls) == 2
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"0" * 20
    c2 = make(lambda r: httpx.Response(200, content=mp4, headers={"Content-Type": "video/mp4"}), tmp_path / "b")
    assert c2.preview_video("https://cdn2.steamgriddb.com/thumb/x.mp4").read_bytes() == mp4


def test_preview_video_refuses_other_hosts_and_non_videos(tmp_path):
    calls = []
    c = make(lambda r: calls.append(1) or webm_handler(r), tmp_path)
    for url in ("https://evil.example/a.webm", "http://cdn2.steamgriddb.com/a.webm", GOOD["thumb"], None):
        with pytest.raises(sgdb.SGDBError):
            c.preview_video(url)
    assert calls == []


@pytest.mark.parametrize("response", [
    httpx.Response(200, content=WEBM, headers={"Content-Type": "text/html"}),
    httpx.Response(200, content=PNG, headers={"Content-Type": "video/webm"}),
    httpx.Response(200, content=WEBM + b"0" * sgdb.MAX_VIDEO, headers={"Content-Type": "video/webm"}),
    httpx.Response(302, headers={"Location": "https://evil.example/a.webm"}),
    httpx.Response(404),
])
def test_preview_video_rejects_bad_responses(tmp_path, response):
    c = make(lambda r: response, tmp_path)
    with pytest.raises(sgdb.SGDBError):
        c.preview_video(VIDEO)
    assert not (tmp_path / "videos").exists() or not any((tmp_path / "videos").iterdir())
