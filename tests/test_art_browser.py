"""ArtBrowser dialog (offscreen) with a fake SteamGridDB."""
import base64
import json
import os
import threading
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
import pytest
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from steamart import apply, sgdb
from steamart.backup import BackupStore
from steamart.steam.library import Game
from steamart.ui import art_browser
from steamart.ui.art_browser import ArtBrowser
from tests.fakesteam import PNG_1X1

CDN = "https://cdn2.steamgriddb.com"
app = QApplication.instance() or QApplication([])


def settle(dlg=None):
    for _ in range(5):
        QThreadPool.globalInstance().waitForDone()
        if dlg:
            dlg.thumb_pool.waitForDone()
        app.processEvents()


def make(tmp_path, game, handler=None, running=False):
    seen = []
    urls = []

    def fake(request):
        seen.append(request.url.path)
        urls.append(str(request.url))
        if handler and (r := handler(request)):
            return r
        path = request.url.path
        if path.startswith("/api/v2/search/"):
            return httpx.Response(200, json={"success": True, "data": [{"id": 77, "name": "Emu", "release_date": 0}]})
        if path.startswith("/api/v2/grids/"):
            assets = [{"id": i, "score": i, "style": "alternate", "width": 600, "height": 900,
                       "author": {"name": "bob"}, "url": f"{CDN}/g/{i}.png", "thumb": f"{CDN}/t/{i}.png"}
                      for i in (1, 2)]
            return httpx.Response(200, json={"success": True, "data": assets})
        return httpx.Response(200, content=PNG_1X1, headers={"Content-Type": "image/png"})

    transport = httpx.MockTransport(fake)
    client = sgdb.Client("k", tmp_path / "cache", transport=transport, min_interval=0)
    grid = tmp_path / "grid"
    store = BackupStore(tmp_path / "backups")
    dlg = ArtBrowser(game, grid, client, httpx.Client(transport=transport), store, lambda: running,
                    presets_path=tmp_path / "presets.json")
    dlg.urls = urls
    settle(dlg)
    return dlg, grid, store, seen


def test_steam_game_loads_results(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    assert dlg.windowTitle() == "Artwork — Portal 2"
    assert dlg.results.count() == 2
    assert not dlg.results.item(0).icon().isNull()
    assert not dlg.next.isEnabled() and not dlg.prev.isEnabled()  # fewer than a full page
    dlg.results.setCurrentRow(0)
    assert "View on SteamGridDB" in dlg.link.text() and "/grid/" in dlg.link.text()


def test_shortcut_searches_then_uses_game_id(tmp_path):
    dlg, _, _, seen = make(tmp_path, Game(3001019365, "Emu", kind="shortcut"))
    assert dlg.match.count() == 1
    assert dlg.results.count() == 2
    assert any(p.startswith("/api/v2/grids/game/77") for p in seen)


def test_apply_and_revert(tmp_path, monkeypatch):
    dlg, grid, store, _ = make(tmp_path, Game(620, "Portal 2"))
    got = []
    dlg.applied.connect(lambda: got.append(1))
    dlg.results.setCurrentRow(0)
    dlg.apply_btn.click()
    settle()
    assert (grid / "620p.png").read_bytes() == PNG_1X1 and got == [1]
    assert dlg.revert_btn.isEnabled()
    monkeypatch.setattr(QMessageBox, "exec", lambda *a, **k: QMessageBox.Yes)
    dlg.revert_btn.click()
    assert not (grid / "620p.png").exists() and got == [1, 1]
    assert not dlg.revert_btn.isEnabled()


@pytest.mark.parametrize("answer", [QMessageBox.No, QMessageBox.Yes])
def test_steam_running_asks_first(tmp_path, monkeypatch, answer):
    monkeypatch.setattr(QMessageBox, "exec", lambda *a, **k: answer)
    dlg, grid, *_ = make(tmp_path, Game(620, "Portal 2"), running=True)
    dlg.results.setCurrentRow(0)
    dlg.apply_btn.click()
    settle()
    assert (grid / "620p.png").exists() == (answer == QMessageBox.Yes)


def test_invalid_key_message(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), lambda r: httpx.Response(401, json={"success": False}))
    assert dlg.status.text() == "Your SteamGridDB API key was rejected. Set a new one with the API key button."


def test_no_results_message(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), lambda r: httpx.Response(200, json={"success": True, "data": []})
                   if r.url.path.startswith("/api/v2/grids/") else None)
    assert dlg.status.text() == "No artwork matches these filters."


def test_thumbnails_load_in_parallel(tmp_path):
    # Each thumb request waits for the other: only passes if both run at the same time.
    both = threading.Barrier(2, timeout=5)

    def h(r):
        if r.url.path.startswith("/t/"):
            both.wait()
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), h)
    assert not both.broken
    assert all(not dlg.results.item(i).icon().isNull() for i in range(2))
    assert dlg.thumb_pool.maxThreadCount() == 6


class _Blocker(QRunnable):
    def __init__(self, event):
        super().__init__()
        self.event = event

    def run(self):
        self.event.wait(5)


def test_page_change_drops_old_thumbnails(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    fetched = []
    dlg.client.thumbnail = lambda url: fetched.append(url) or PNG_1X1
    release = threading.Event()
    dlg.thumb_pool.setMaxThreadCount(1)
    blocker = _Blocker(release)
    dlg.thumb_pool.start(blocker)  # occupy the only thread
    dlg._show_assets(dlg.art, [{"id": i, "thumb": f"{CDN}/t/{i}.png"} for i in (1, 2, 3)], 3)
    dlg._load()  # new page request: queued old thumbnails must be cleared
    release.set()
    settle(dlg)
    assert not any(u.endswith(("/t/3.png",)) for u in fetched)  # old page's third thumb never ran
    assert len(fetched) == 2  # only the new page's thumbnails


EVIL = '<a href="steam://x">click</a>'


def boxes(monkeypatch, answer=QMessageBox.Yes):
    """Replace QMessageBox.exec: record every box shown and answer it."""
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append((box.textFormat(), box.text())) or answer)
    return shown


def test_remote_text_is_never_rich_text(tmp_path, monkeypatch):
    def h(r):
        if r.url.path.startswith("/api/v2/grids/"):
            asset = {"id": 1, "score": 3, "style": EVIL, "author": {"name": EVIL},
                     "url": f"{CDN}/g/1.png", "thumb": f"{CDN}/t/1.png"}
            return httpx.Response(200, json={"success": True, "data": [asset]})
    dlg, *_ = make(tmp_path, Game(620, EVIL), h)
    dlg.results.setCurrentRow(0)
    assert dlg.details.textFormat() == Qt.PlainText and EVIL in dlg.details.text()
    assert dlg.status.textFormat() == Qt.PlainText
    assert "steam://" not in dlg.link.text()
    assert dlg.link.text() == '<a href="https://www.steamgriddb.com/grid/1">View on SteamGridDB</a>'
    # an odd score straight into _select must also stay out of the link label
    dlg.results.clear()
    dlg._show_assets(dlg.art, [{"id": 2, "score": EVIL, "author": EVIL, "thumb": f"{CDN}/t/2.png"}], 1)
    dlg.results.setCurrentRow(0)
    assert "steam://" not in dlg.link.text() and "By: unknown" in dlg.details.text()
    assert dlg.details.textFormat() == Qt.PlainText

    shown = boxes(monkeypatch, QMessageBox.No)
    dlg.revert_btn.setEnabled(True)
    dlg.revert_btn.click()
    assert shown == [(Qt.PlainText, f"Restore the original artwork for {EVIL}?")]


def test_apply_error_box_is_plain_text(tmp_path, monkeypatch):
    shown = boxes(monkeypatch)
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    monkeypatch.setattr(apply, "download", lambda url, http: (_ for _ in ()).throw(ValueError(EVIL)))
    dlg.results.setCurrentRow(0)
    dlg.apply_btn.click()
    settle()
    assert shown == [(Qt.PlainText, EVIL)]
    assert dlg.status.text() == EVIL and dlg.status.textFormat() == Qt.PlainText


def test_apply_is_locked_and_uses_the_clicked_asset(tmp_path, monkeypatch):
    shown = boxes(monkeypatch)
    gate, downloaded = threading.Event(), []

    def slow_download(url, http):
        gate.wait(5)
        downloaded.append(url)
        return PNG_1X1
    monkeypatch.setattr(apply, "download", slow_download)
    running = [True]  # Steam is running only for the first check
    dlg, grid, *_ = make(tmp_path, Game(620, "Portal 2"))
    dlg.steam_running = lambda: running.pop() if running else False
    dlg.results.setCurrentRow(0)
    dlg.apply_btn.click()
    assert len(shown) == 1  # asked before anything was downloaded
    dlg.results.setCurrentRow(1)  # the user clicks another image while the first downloads
    assert not dlg.apply_btn.isEnabled()
    dlg.tabs.setCurrentIndex(1)  # changing tabs reloads the results while the apply still runs
    deadline = time.monotonic() + 5
    while dlg.results.count() < 2 and time.monotonic() < deadline:
        app.processEvents()
    dlg.results.setCurrentRow(1)
    assert not dlg.apply_btn.isEnabled()
    gate.set()
    settle(dlg)
    assert downloaded == [f"{CDN}/g/1.png"] and len(shown) == 1
    assert dlg.apply_btn.isEnabled()


def test_no_popups_after_close(tmp_path, monkeypatch):
    shown = boxes(monkeypatch)
    gate = threading.Event()

    def failing_download(url, http):
        gate.wait(5)
        raise ValueError("boom")
    monkeypatch.setattr(apply, "download", failing_download)
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    dlg.results.setCurrentRow(0)
    dlg.apply_btn.click()
    dlg.reject()
    gate.set()
    settle(dlg)
    assert shown == [] and dlg.status.text() == "Applying…"


def test_odd_search_results_do_not_break_the_dialog(tmp_path, monkeypatch):
    class WindowsDate:  # Windows raises OSError for negative timestamps
        @staticmethod
        def fromtimestamp(t):
            if t < 0:
                raise OSError(22, "Invalid argument")
            return date.fromtimestamp(t)
    monkeypatch.setattr(art_browser, "date", WindowsDate)
    data = [{"id": 1, "name": "Neg", "release_date": -5}, {"id": 2, "name": "Huge", "release_date": 10**30},
            {"id": 3, "name": "Str", "release_date": "x"}, "junk", {"name": "no id"},
            {"id": 4, "name": "Old", "release_date": 400 * 86400}]
    dlg, *_ = make(tmp_path, Game(3001019365, "Emu", kind="shortcut"))
    dlg.match.clear()
    dlg._on_search(data)  # straight in: the slot must cope even if the client's cleaning changes
    settle(dlg)
    assert [dlg.match.itemText(i) for i in range(dlg.match.count())] == ["Neg", "Huge", "Str", "Old (1971)"]
    assert not dlg.match.signalsBlocked()
    assert dlg.results.count() == 2


def test_damaged_backups_do_not_crash(tmp_path, monkeypatch):
    def damaged(self):
        raise OSError("backup manifest is damaged")
    monkeypatch.setattr(BackupStore, "games", damaged)
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    assert not dlg.revert_btn.isEnabled()


def test_allow_nsfw_includes_both(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    assert dlg.filters[0].query()["nsfw"] == "false"
    dlg.filters[0].nsfw.setChecked(True)
    assert dlg.filters[0].query()["nsfw"] == "any"  # "true" would be NSFW only


def test_next_enabled_when_server_page_was_full(tmp_path):
    def h(r):  # a full page where one entry is invalid and gets filtered out
        if r.url.path.startswith("/api/v2/grids/"):
            assets = [{"id": i, "score": 1, "url": f"{CDN}/g/{i}.png", "thumb": f"{CDN}/t/{i}.png"}
                      for i in range(1, sgdb.PAGE_SIZE)] + [{"id": "bad"}]
            return httpx.Response(200, json={"success": True, "data": assets})
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), h)
    assert dlg.results.count() == sgdb.PAGE_SIZE - 1 and dlg.next.isEnabled()


# --- presets ---
def pick(dlg, name):
    combo = dlg.filters[dlg.tabs.currentIndex()].preset
    combo.setCurrentIndex(combo.findText(name))
    settle(dlg)


def test_preset_changes_request_for_current_tab_only(tmp_path):
    dlg, _, _, _ = make(tmp_path, Game(620, "Portal 2"))
    pick(dlg, "Vertical capsules only")
    assert "dimensions=600x900" in dlg.urls[-1] and "/grids/" in dlg.urls[-1]
    assert dlg.filters[0].dims.currentText() == "600x900"
    pick(dlg, "Material")
    assert "styles=material" in dlg.urls[-1] and "dimensions=600x900%2C342x482" in dlg.urls[-1]  # sizes back to default
    dlg.tabs.setCurrentIndex(2)  # hero tab: untouched by the capsule tab's preset
    settle(dlg)
    assert dlg.filters[2].preset.currentText() == "Custom" and "styles" not in dlg.urls[-1].replace("styles=&", "")
    pick(dlg, "Blurred heroes")
    assert "/heroes/" in dlg.urls[-1] and "styles=blurred" in dlg.urls[-1]
    dlg.tabs.setCurrentIndex(0)  # the capsule tab remembers its preset
    settle(dlg)
    assert dlg.filters[0].preset.currentText() == "Material" and dlg.filters[0].style.currentText() == "material"


def test_manual_filter_change_shows_custom(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    pick(dlg, "Material")
    dlg.filters[0].nsfw.setChecked(True)
    settle(dlg)
    assert dlg.filters[0].preset.currentText() == "Custom"
    assert "nsfw=any" in dlg.urls[-1]


def test_preset_applies_nsfw_and_type(tmp_path):
    (tmp_path / "presets.json").write_text(json.dumps({"version": 1, "presets": [
        {"name": "Wild", "arts": ["CAPSULE"], "styles": {}, "dimensions": {}, "types": "animated", "nsfw": True,
         "humor": False, "installed_only": True}]}))
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    pick(dlg, "Wild")
    url = dlg.urls[-1]
    assert "types=animated" in url and "nsfw=any" in url and "humor=false" in url


def test_animated_type_asks_for_webp_except_icons(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    settle(dlg)
    api = lambda: [u for u in dlg.urls if "/api/v2/" in u][-1]  # noqa: E731  (thumbnail URLs come after)
    assert "types=static" in api() and "webp" not in api()
    dlg.filters[0].kind.setCurrentText("Animated")
    settle(dlg)
    assert "types=animated" in api() and "mimes=image%2Fpng%2Cimage%2Fjpeg%2Cimage%2Fwebp" in api()
    dlg.filters[0].kind.setCurrentText("Both")
    settle(dlg)
    assert "types=static%2Canimated" in api() and "image%2Fwebp" in api()
    dlg.tabs.setCurrentIndex(4)
    dlg.filters[4].kind.setCurrentText("Animated")
    settle(dlg)
    assert "/icons/" in api() and "types=animated" in api() and "webp" not in api()


# 400x100, frame 0 red, frame 1 blue (made with Pillow, which the app doesn't depend on)
ANIM_WEBP = base64.b64decode(
    "UklGRoQAAABXRUJQVlA4WAoAAAACAAAAjwEAYwAAQU5JTQYAAAAAAAAAAABBTk1GKAAAAAAAAAAAAI8BAGMAAGQAAAJWUDhMDwAAAC+PwRgABxD9"
    "j/4HIqL/AQBBTk1GKAAAAAAAAAAAAI8BAGMAAGQAAABWUDhMDwAAAC+PwRgABxDR//4HIqL/AQA=")
ANIM_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAZAAAABkCAIAAAAnqfEgAAAACGFjVEwAAAACAAAAAPONk3AAAAAaZmNUTAAAAAAAAAGQAAAAZAAAAAAAAAAAAAEA"
    "CgAAEBCT/AAAAWJJREFUeJzt1EENACAQwDDAv+fDAj+ypFWw1/YsgIbzOwDglWEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhA"
    "hmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYF"
    "ZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFY"
    "QIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmG"
    "BWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZFyLRQHH85pHcAAAABpmY1RMAAAAAQAAAZAAAABkAAAAAAAAAAAAAQAKAACLY3koAAABZ2ZkQVQA"
    "AAACeJzt1EENACAQwLAD/57BAj+ypFWw19bMGYCC/TsA4JVhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBh"
    "WECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZ"
    "hgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQ"
    "YVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEBGYYFZBgWkGFYQIZhARmGBWQYFpBhWECGYQEZhgVkGBaQYVhAhmEB"
    "GYYFZBgWkGFYQIZhARmGBWRciUcBx+wB82wAAAAASUVORK5CYII=")


@pytest.mark.parametrize("data", [ANIM_WEBP, ANIM_PNG])
def test_animated_thumbnail_decodes_first_frame_small(data):
    img = art_browser._decode(data)
    assert (img.width(), img.height()) == (art_browser.PREVIEW, 55)
    assert img.pixelColor(10, 10).name() == "#ff0000"  # frame 0 (red), not frame 1 (blue)


def anim_thumbs(r):
    if r.url.path.startswith("/t/"):
        return httpx.Response(200, content=ANIM_WEBP, headers={"Content-Type": "image/webp"})


def test_thumbnails_decode_off_the_ui_thread(tmp_path, monkeypatch):
    threads = []
    real = art_browser._decode
    monkeypatch.setattr(art_browser, "_decode", lambda data: threads.append(threading.current_thread()) or real(data))
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), anim_thumbs)
    assert len(threads) == 2 and threading.main_thread() not in threads
    assert dlg._pix[1].width() == art_browser.PREVIEW  # the UI thread only ever gets the small image
    assert dlg.results.item(0).text() == "" and not dlg.results.item(0).icon().isNull()


def test_thumbnails_come_from_cache_next_time(tmp_path):
    make(tmp_path, Game(620, "Portal 2"), anim_thumbs)
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), anim_thumbs)
    assert not [u for u in dlg.urls if "/t/" in u]
    assert dlg._pix[1].width() == art_browser.PREVIEW


TINY_WEBM = base64.b64decode(  # 64x32 red VP8 clip, 2 frames
    "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAIWEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHYTbuMU6uE"
    "ElTDZ1OsggEeTbuMU6uEHFO7a1OsggIA7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsirXsYMPQkBNgI1MYXZmNjAuMTYuMTAwV0GNTGF2ZjYw"
    "LjE2LjEwMESJiEB5AAAAAAAAFlSua8GuAQAAAAAAADjXgQFzxYj+jDr6rmkeipyBACK1nIN1bmSIgQCGhVZfVlA4g4EBI+ODhAvrwgDgibCBQLqBIJqB"
    "AhJUw2f8c3OgY8CAZ8iaRaOHRU5DT0RFUkSHjUxhdmY2MC4xNi4xMDBzc9ZjwItjxYj+jDr6rmkeimfIoUWjh0VOQ09ERVJEh5RMYXZjNjAuMzEuMTAy"
    "IGxpYnZweGfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDAuNDAwMDAwMDAwAB9DtnXc54EAo8CBAACAUAMAnQEqQAAgAABHCIWFiIWEiAICAnWqA/gD+gIH"
    "hId82uUA/v1u8//jmTcwxP+Obf/xYTwOKMj/8VEAo5WBAMgAsQEAARAQABgAGFgv9AAIhAAcU7trkbuPs4EAt4r3gQHxggGf8IED")


def video_assets(r):
    """Asset 1 is animated (its thumb is a .webm), asset 2 is static."""
    if r.url.path.startswith(("/api/v2/grids/", "/api/v2/heroes/")):
        return httpx.Response(200, json={"success": True, "data": [
            {"id": 1, "score": 1, "url": f"{CDN}/grid/1.webp", "thumb": f"{CDN}/thumb/1.webm"},
            {"id": 2, "score": 1, "url": f"{CDN}/g/2.png", "thumb": f"{CDN}/t/2.png"}]})
    if r.url.path.startswith("/thumb/"):
        return httpx.Response(200, content=TINY_WEBM, headers={"Content-Type": "video/webm"})


class FakeSink(QObject):
    videoFrameChanged = Signal(object)


class FakePlayer(QObject):
    """Records what the browser asks of QMediaPlayer; real decoding is covered by test_real_webm_plays."""
    errorOccurred = Signal(object, str)
    Loops = SimpleNamespace(Infinite=-1)

    def __init__(self, parent):
        super().__init__(parent)
        self.log = []

    def setVideoSink(self, sink):
        self.sink = sink

    def setAudioOutput(self, out):
        self.log.append("audio")

    def setLoops(self, n):
        self.log.append(("loops", n))

    def setSource(self, url):
        self.log.append(("source", url.toLocalFile()))

    def play(self):
        self.log.append("play")

    def stop(self):
        self.log.append("stop")


class FakeFrame:
    def __init__(self, w, h):
        self.image = QImage(w, h, QImage.Format_RGB32)
        self.image.fill(QColor("red"))

    def isValid(self):
        return True

    def toImage(self):
        return self.image


@pytest.fixture
def fake_media(monkeypatch):
    monkeypatch.setattr(art_browser, "_media", lambda: (FakePlayer, FakeSink))


def videos(dlg):
    return [u for u in dlg.urls if "/thumb/" in u]


def test_video_thumbnail_shows_text_without_download(tmp_path, fake_media):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), video_assets)
    assert videos(dlg) == []  # grid tiles never download videos
    assert dlg.results.item(0).text() == art_browser.ANIMATED_TEXT
    dlg.results.setCurrentRow(0)
    assert dlg.preview.text() == art_browser.VIDEO_LOADING_TEXT and dlg.apply_btn.isEnabled()


def test_selecting_animated_art_plays_its_cached_video(tmp_path, fake_media):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), video_assets)
    dlg.results.setCurrentRow(0)
    settle(dlg)
    assert videos(dlg) == [f"{CDN}/thumb/1.webm"]
    log = dlg._player.log
    source = Path(log[-2][1])
    assert log[-1] == "play" and ("loops", -1) in log and "audio" not in log  # looping, silent
    assert source.is_relative_to(tmp_path / "cache") and source.read_bytes() == TINY_WEBM  # local file, not the URL
    dlg._sink.videoFrameChanged.emit(FakeFrame(64, 32))
    pix = dlg.preview.pixmap()
    assert (pix.width(), pix.height()) == (art_browser.PREVIEW, art_browser.PREVIEW // 2)  # fits the box, keeps aspect


def test_leaving_the_video_stops_it(tmp_path, fake_media):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), video_assets)
    for leave in (lambda: dlg.results.setCurrentRow(1), lambda: dlg.tabs.setCurrentIndex(2), dlg.reject):
        dlg.results.setCurrentRow(0)
        settle(dlg)
        assert dlg._player.log[-1] == "play"
        leave()
        assert dlg._player.log[-2:] == ["stop", ("source", "")]
        before = dlg.preview.pixmap().cacheKey() if dlg.preview.pixmap() else None
        dlg._sink.videoFrameChanged.emit(FakeFrame(64, 32))  # a late frame doesn't come back
        assert (dlg.preview.pixmap().cacheKey() if dlg.preview.pixmap() else None) == before
        settle(dlg)
    assert len(videos(dlg)) == 1  # replays come from the disk cache


def test_stale_video_is_not_played(tmp_path, fake_media):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), video_assets)
    dlg.results.setCurrentRow(0)
    dlg.results.setCurrentRow(1)  # before the download reports back
    settle(dlg)
    assert "play" not in dlg._player.log
    assert dlg.preview.pixmap() is not None and not dlg.preview.pixmap().isNull()  # the static thumbnail stays


def test_no_multimedia_says_preview_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(art_browser, "_media", lambda: None)
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), video_assets)
    dlg.results.setCurrentRow(0)
    settle(dlg)
    assert dlg.preview.text() == art_browser.VIDEO_FAILED_TEXT and videos(dlg) == []


def test_bad_video_says_preview_unavailable(tmp_path, fake_media):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), lambda r: video_assets(r) if r.url.path.startswith("/api/")
                   else None)  # the .webm URL answers with a PNG
    dlg.results.setCurrentRow(0)
    settle(dlg)
    assert dlg.preview.text() == art_browser.VIDEO_FAILED_TEXT and "play" not in dlg._player.log
    dlg2, *_ = make(tmp_path / "b", Game(620, "Portal 2"), video_assets)
    dlg2.results.setCurrentRow(0)
    settle(dlg2)
    dlg2._player.errorOccurred.emit(1, "decoder broke")  # playback errors fall back too
    assert dlg2.preview.text() == art_browser.VIDEO_FAILED_TEXT and dlg2._player.log[-1] == ("source", "")


@pytest.mark.skipif(art_browser._media() is None, reason="QtMultimedia missing")
def test_real_webm_plays(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), video_assets)
    dlg.results.setCurrentRow(0)
    settle(dlg)
    deadline = time.monotonic() + 10
    while (dlg.preview.pixmap() is None or dlg.preview.pixmap().isNull()) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    pix = dlg.preview.pixmap()
    assert pix is not None and (pix.width(), pix.height()) == (art_browser.PREVIEW, art_browser.PREVIEW // 2)
    assert pix.toImage().pixelColor(50, 50).red() > 200  # the clip is red
    dlg.reject()


@pytest.mark.parametrize("response", [
    httpx.Response(200, content=b"\x1a\x45\xdf\xa3webm", headers={"Content-Type": "video/webm"}),
    httpx.Response(200, content=PNG_1X1 + b"0" * sgdb.MAX_IMAGE, headers={"Content-Type": "image/png"}),
    httpx.Response(200, content=b"\x89PNG\r\n\x1a\nbroken", headers={"Content-Type": "image/png"}),
    httpx.Response(404),
])
def test_unusable_thumbnail_says_no_preview(tmp_path, response):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), lambda r: response if r.url.path.startswith("/t/") else None)
    assert [dlg.results.item(i).text() for i in range(2)] == [art_browser.NO_PREVIEW_TEXT] * 2
    dlg.results.setCurrentRow(0)
    assert dlg.preview.text() == art_browser.NO_PREVIEW_TEXT


def test_media_unavailable_backend_means_no_video(monkeypatch):
    QtMultimedia = pytest.importorskip("PySide6.QtMultimedia", exc_type=ImportError)  # e.g. libva missing on Linux
    art_browser._media.cache_clear()
    monkeypatch.setattr(QtMultimedia.QMediaPlayer, "isAvailable", lambda self: False)
    try:
        assert art_browser._media() is None  # so previews fall back instead of "Loading…" forever
    finally:
        art_browser._media.cache_clear()


def test_video_without_frames_times_out(tmp_path, fake_media, monkeypatch):
    monkeypatch.setattr(art_browser, "VIDEO_TIMEOUT_MS", 50)
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), video_assets)
    dlg.results.setCurrentRow(0)
    settle(dlg)
    assert dlg._player.log[-1] == "play"  # playing, but the fake never sends a frame
    deadline = time.monotonic() + 2
    while dlg.preview.text() != art_browser.VIDEO_FAILED_TEXT and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert dlg.preview.text() == art_browser.VIDEO_FAILED_TEXT


# Per-endpoint values from SteamGridDB's OpenAPI spec (https://www.steamgriddb.com/static/openapi.yml); anything else is a 400.
_ALLOWED = {"Capsule": ("grids", sgdb.GRID_STYLES, sgdb.GRID_DIMENSIONS, ("image/png", "image/jpeg", "image/webp")),
            "Wide": ("grids", sgdb.GRID_STYLES, sgdb.GRID_DIMENSIONS, ("image/png", "image/jpeg", "image/webp")),
            "Hero": ("heroes", sgdb.HERO_STYLES, sgdb.HERO_DIMENSIONS, ("image/png", "image/jpeg", "image/webp")),
            "Logo": ("logos", sgdb.LOGO_STYLES, (), ("image/png", "image/webp")),
            "Icon": ("icons", sgdb.ICON_STYLES, (), ("image/png", "image/vnd.microsoft.icon"))}


@pytest.mark.parametrize("kind", ["Static", "Animated", "Both"])
@pytest.mark.parametrize("tab", list(_ALLOWED))
def test_filters_only_send_values_the_endpoint_accepts(tmp_path, tab, kind):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"))
    f = dlg.filters[[t[0] for t in art_browser.TABS].index(tab)]
    f.kind.setCurrentIndex(f.kind.findText(kind))
    q = f.query()
    _, styles, dims, mimes = _ALLOWED[tab]
    assert q["mimes"] and set(q["mimes"]) <= set(mimes)
    assert set(q["styles"]) <= set(styles) and set(q["dimensions"]) <= set(dims)
    assert set(q["types"]) <= set(sgdb.TYPES)
    # also every choice offered in the combo boxes, not just the defaults
    for i in range(f.style.count()):
        f.style.setCurrentIndex(i)
        assert set(f.query()["styles"]) <= set(styles)
    for i in range(f.dims.count() if f.dims else 0):
        f.dims.setCurrentIndex(i)
        assert set(f.query()["dimensions"]) <= set(dims)


def test_see_it_in_steam_uses_selected_art_and_writes_nothing(tmp_path, monkeypatch):
    from steamart.artnames import Art
    from steamart.ui import steam_preview

    shown = []
    monkeypatch.setattr(steam_preview, "show", lambda parent, name, images, new: shown.append((name, images, new)))
    dlg, grid, _, seen = make(tmp_path, Game(620, "Portal 2"))
    grid.mkdir(exist_ok=True)
    (grid / "620_hero.png").write_bytes(PNG_1X1)
    dlg.results.setCurrentRow(0)
    dlg.mock_btn.click()
    assert not dlg.mock_btn.isEnabled()
    settle(dlg)
    name, images, new = shown[0]
    assert new is Art.CAPSULE and not images[Art.CAPSULE].isNull() and not images[Art.HERO].isNull()
    assert images[Art.LOGO] is None and dlg.mock_btn.isEnabled()
    assert any(path.startswith("/g/") for path in seen)  # the full image, not the thumbnail
    assert [p.name for p in grid.iterdir()] == ["620_hero.png"]
    assert not steam_preview.compose(name, images, new).isNull()


def test_see_it_in_steam_reports_a_failed_download(tmp_path):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"),
                   lambda r: httpx.Response(500) if r.url.path.startswith("/g/") else None)
    dlg.results.setCurrentRow(0)
    dlg.mock_btn.click()
    settle(dlg)
    assert dlg.mock_btn.isEnabled() and "Download failed" in dlg.status.text()
