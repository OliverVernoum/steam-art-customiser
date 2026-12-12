"""BulkDialog (offscreen) with a fake SteamGridDB."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
from PySide6.QtCore import QRunnable, QThreadPool
from PySide6.QtWidgets import QApplication, QMessageBox

from steamart import sgdb
from steamart.backup import BackupStore
from steamart.steam.library import Game
from steamart.ui.bulk_dialog import BulkDialog
from tests.fakesteam import PNG_1X1

CDN = "https://cdn2.steamgriddb.com"
app = QApplication.instance() or QApplication([])


def settle():
    for _ in range(5):
        QThreadPool.globalInstance().waitForDone()
        app.processEvents()


def make(tmp_path, running=False, status=200):
    seen = []

    def fake(request):
        seen.append(request.url.path)
        path = request.url.path
        if path.startswith("/api/v2/") and status != 200:
            return httpx.Response(status, json={"success": False, "errors": ["bad"]})
        if path.startswith("/api/v2/"):  # grids, heroes, logos
            asset = {"id": 5, "score": 9, "style": "alternate", "width": 600, "height": 900, "mime": "image/png",
                     "author": {"name": "bob"}, "url": f"{CDN}/g/5.png", "thumb": f"{CDN}/t/5.png"}
            return httpx.Response(200, json={"success": True, "data": [asset]})
        return httpx.Response(200, content=PNG_1X1, headers={"Content-Type": "image/png"})

    transport = httpx.MockTransport(fake)
    client = sgdb.Client("k", tmp_path / "cache", transport=transport, min_interval=0)
    grid = tmp_path / "grid"
    grid.mkdir()
    dlg = BulkDialog([Game(620, "Portal 2")], grid, client, httpx.Client(transport=transport),
                     BackupStore(tmp_path / "backups"), lambda: running)
    dlg.checks[next(a for a in dlg.checks if a.name == "ICON")].setChecked(False)
    return dlg, grid, seen


def test_dry_run_fills_table_and_writes_nothing(tmp_path):
    dlg, grid, _ = make(tmp_path)
    dlg.preview_btn.click()
    settle()
    assert dlg.table.rowCount() == 4
    assert dlg.table.item(0, 3).text() == "ready"
    assert dlg.summary.text() == "4 of 4 slots have art to apply"
    assert dlg.apply_btn.isEnabled()
    assert list(grid.iterdir()) == []


def test_apply_writes_missing_slots_only(tmp_path):
    dlg, grid, _ = make(tmp_path)
    (grid / "620p.png").write_bytes(b"mine")  # existing custom capsule
    got = []
    dlg.applied.connect(lambda: got.append(1))
    dlg.preview_btn.click()
    settle()
    assert dlg.table.rowCount() == 3
    dlg.apply_btn.click()
    settle()
    assert (grid / "620p.png").read_bytes() == b"mine"
    assert (grid / "620_hero.png").read_bytes() == PNG_1X1
    assert (grid / "620.png").exists() and (grid / "620_logo.png").exists()
    assert got == [1] and dlg.table.item(0, 3).text() == "applied"


def test_cancel_before_plan_makes_no_requests(tmp_path):
    dlg, _, seen = make(tmp_path)
    pool = dlg.pool = QThreadPool()
    pool.setMaxThreadCount(1)
    gate = __import__("threading").Event()

    class Blocker(QRunnable):
        def run(self):
            gate.wait(5)

    pool.start(Blocker())  # keeps the plan queued until we have cancelled
    dlg.preview_btn.click()
    dlg.cancel_btn.click()
    gate.set()
    pool.waitForDone()
    app.processEvents()
    assert seen == []


def test_steam_running_declined_writes_nothing(tmp_path, monkeypatch):
    dlg, grid, _ = make(tmp_path, running=True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    dlg.preview_btn.click()
    settle()
    dlg.apply_btn.click()
    settle()
    assert list(grid.iterdir()) == []


def test_steam_running_accepted_applies(tmp_path, monkeypatch):
    dlg, grid, _ = make(tmp_path, running=True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dlg.preview_btn.click()
    settle()
    dlg.apply_btn.click()
    settle()
    assert (grid / "620p.png").exists()


def test_invalid_key_message(tmp_path):
    dlg, _, _ = make(tmp_path, status=401)
    dlg.preview_btn.click()
    settle()
    assert "API key was rejected" in dlg.summary.text()
    assert not dlg.apply_btn.isEnabled()


def test_filters_only_include_non_default_choices(tmp_path):
    dlg, _, _ = make(tmp_path)
    f = dlg.filters()
    assert f[next(iter(f))] == {"nsfw": "false", "humor": "any", "types": ("static",)}
    dlg.kind.setCurrentText("Both")
    dlg.styles[next(iter(f))].setCurrentIndex(1)
    assert "types" not in dlg.filters()[next(iter(f))] and "styles" in dlg.filters()[next(iter(f))]
