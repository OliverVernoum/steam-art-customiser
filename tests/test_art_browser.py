"""ArtBrowser dialog (offscreen) with a fake SteamGridDB."""
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
import pytest
from PySide6.QtCore import QRunnable, QThreadPool
from PySide6.QtWidgets import QApplication, QMessageBox

from steamart import sgdb
from steamart.backup import BackupStore
from steamart.steam.library import Game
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

    def fake(request):
        seen.append(request.url.path)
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
    dlg = ArtBrowser(game, grid, client, httpx.Client(transport=transport), store, lambda: running)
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
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dlg.revert_btn.click()
    assert not (grid / "620p.png").exists() and got == [1, 1]
    assert not dlg.revert_btn.isEnabled()


@pytest.mark.parametrize("answer", [QMessageBox.No, QMessageBox.Yes])
def test_steam_running_asks_first(tmp_path, monkeypatch, answer):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answer)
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
    dlg._show_assets(dlg.art, [{"id": i, "thumb": f"{CDN}/t/{i}.png"} for i in (1, 2, 3)])
    dlg._load()  # new page request: queued old thumbnails must be cleared
    release.set()
    settle(dlg)
    assert not any(u.endswith(("/t/3.png",)) for u in fetched)  # old page's third thumb never ran
    assert len(fetched) == 2  # only the new page's thumbnails
