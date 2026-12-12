"""Art pack UI (offscreen) with a fake steamart.artpack: no zip files needed."""
import os
import sys
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QStandardPaths, Qt, QThreadPool  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from steamart.artnames import Art  # noqa: E402
from steamart.backup import BackupError  # noqa: E402
from steamart.steam.library import Game  # noqa: E402
from steamart.ui import art_browser  # noqa: E402
from steamart.ui.artpack_dialog import ArtPackDialog  # noqa: E402
from steamart.ui.main_window import MainWindow  # noqa: E402
from tests.fakesteam import make_fake_steam  # noqa: E402

app = QApplication.instance() or QApplication([])
HOSTILE = '<a href="steam://x">x</a>'


class Entry:
    def __init__(self, appid, name, art=Art.CAPSULE, kind="steam"):
        self.appid, self.name, self.art, self.kind, self.member, self.size = appid, name, art, kind, "m", 1


class ArtPackError(Exception):
    pass


def settle():
    for _ in range(5):
        QThreadPool.globalInstance().waitForDone()
        app.processEvents()


@pytest.fixture(autouse=True)
def fake_artpack(monkeypatch):
    mod = types.ModuleType("steamart.artpack")
    mod.ArtPackError = ArtPackError
    mod.calls = []
    entries = [Entry(620, HOSTILE), Entry(999, "Unknown"), Entry(10, "Half-Life", Art.HERO)]
    mod.read_pack = lambda path: entries
    mod.match = lambda es, games: [(e, next((g for g in games if g.appid == e.appid), None)) for e in es]
    mod.import_pack = lambda path, pairs, grid, store, cancelled=None, progress=None: (
        mod.calls.append(pairs) or [(e, g, None) for e, g in pairs])
    mod.export_pack = lambda path, grid, games, progress=None: mod.calls.append((path, grid, games)) or 3
    monkeypatch.setitem(sys.modules, "steamart.artpack", mod)
    monkeypatch.setattr("steamart.artpack", mod, raising=False)  # "from steamart import artpack" reads the package attribute once the real module is loaded
    monkeypatch.setattr(art_browser, "warn", lambda parent, title, text: mod.calls.append(("warn", text)))
    monkeypatch.setattr("steamart.ui.artpack_dialog.warn", art_browser.warn)
    return mod


def make(tmp_path, running=False):
    games = [Game(620, "Portal 2"), Game(10, "Half-Life")]
    dlg = ArtPackDialog(tmp_path / "p.zip", tmp_path, None, games, lambda: running)
    settle()
    return dlg


def test_table_plain_text_and_disabled_unmatched(tmp_path):
    dlg = make(tmp_path)
    assert dlg.table.rowCount() == 3
    assert dlg.table.item(0, 0).text() == HOSTILE and dlg.table.item(0, 3).text() == "Portal 2"
    assert dlg.table.item(1, 3).text() == "Not in your library"
    assert not dlg.table.item(1, 0).flags() & Qt.ItemIsEnabled
    assert dlg.summary.text() == "2 of 3 images match games in your library"
    assert dlg.summary.textFormat() == Qt.PlainText and dlg.import_btn.isEnabled()


def test_import_only_checked(tmp_path, fake_artpack):
    dlg = make(tmp_path)
    dlg.table.item(2, 0).setCheckState(Qt.Unchecked)
    got = []
    dlg.applied.connect(lambda: got.append(1))
    dlg.import_btn.click()
    settle()
    assert [(e.appid, g.appid) for e, g in fake_artpack.calls[0]] == [(620, 620)]
    assert dlg.table.item(0, 5).text() == "imported" and got == [1]


def test_steam_running_no(tmp_path, fake_artpack, monkeypatch):
    monkeypatch.setattr("steamart.ui.artpack_dialog.ask", lambda *a: False)
    dlg = make(tmp_path, running=True)
    dlg.import_btn.click()
    settle()
    assert fake_artpack.calls == []


def test_load_error_disables_import(tmp_path, fake_artpack):
    def boom(path):
        raise ArtPackError(HOSTILE)

    fake_artpack.read_pack = boom
    dlg = make(tmp_path)
    assert dlg.summary.text() == HOSTILE and not dlg.import_btn.isEnabled()


def test_backup_error_warns(tmp_path, fake_artpack):
    def boom(*a, **k):
        raise BackupError("disk full")

    fake_artpack.import_pack = boom
    dlg = make(tmp_path)
    dlg.import_btn.click()
    settle()
    assert ("warn", "disk full") in fake_artpack.calls


def test_cancel_sets_event(tmp_path):
    dlg = make(tmp_path)
    dlg.cancel_btn.setEnabled(True)
    dlg.cancel_btn.click()
    assert dlg._cancel.is_set()


def test_no_popup_after_close(tmp_path, fake_artpack):
    def boom(*a, **k):
        raise BackupError("late")

    fake_artpack.import_pack = boom
    dlg = make(tmp_path)
    dlg.import_btn.click()
    dlg.reject()
    settle()
    assert ("warn", "late") not in fake_artpack.calls


# --- main window ---
@pytest.fixture
def window(tmp_path, monkeypatch):
    QStandardPaths.setTestModeEnabled(True)
    monkeypatch.setattr(MainWindow, "_appdata", lambda self: tmp_path / "appdata")
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    yield MainWindow()
    QStandardPaths.setTestModeEnabled(False)


def test_menu_actions(window):
    assert [a.text() for a in window.import_action.parent().actions()] == ["Export art pack…", "Import art pack…"]


def test_export_runs_with_forced_zip(window, tmp_path, fake_artpack, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "out.txt"), ""))
    window.export_pack()
    settle()
    path, grid, games = fake_artpack.calls[0]
    assert path == tmp_path / "out.zip" and grid == window.current_account().grid_dir
    assert games == list(window.model.games)
    assert window.statusBar().currentMessage() == "Exported 3 images"


def test_export_error_shown(window, tmp_path, fake_artpack, monkeypatch):
    def boom(*a, **k):
        raise ArtPackError(HOSTILE)

    fake_artpack.export_pack = boom
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "o.zip"), ""))
    window.export_pack()
    settle()
    assert ("warn", HOSTILE) in fake_artpack.calls


def test_import_opens_dialog(window, tmp_path, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(tmp_path / "p.zip"), ""))
    seen = []
    monkeypatch.setattr(ArtPackDialog, "exec", lambda self: seen.append((self.path, self.grid)))
    window.import_pack()
    assert seen == [(tmp_path / "p.zip", window.current_account().grid_dir)]
