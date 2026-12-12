import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)  # skips if system Qt libs (libEGL) are missing
from PySide6.QtCore import QStandardPaths, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QLabel, QMessageBox  # noqa: E402

from steamart.ui.main_window import MainWindow  # noqa: E402
from tests.fakesteam import make_fake_steam  # noqa: E402


@pytest.fixture(autouse=True)
def _test_appdata(tmp_path, monkeypatch):
    QStandardPaths.setTestModeEnabled(True)  # never touch the real app data folder
    monkeypatch.setattr(MainWindow, "_appdata", lambda self: tmp_path / "appdata")  # and keep tests apart
    yield
    QStandardPaths.setTestModeEnabled(False)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_games_and_filters(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    assert w.current_account().id3 == "22202"
    assert w.proxy.rowCount() == 5
    w.search.setText("portal")
    assert w.proxy.rowCount() == 2
    w.search.setText("")
    w.missing.setChecked(True)
    names = [w.proxy.index(i, 0).data() for i in range(w.proxy.rowCount())]
    assert "Portal 2" not in names and len(names) == 4


def test_steam_not_found(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(tmp_path / "nope"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("steamart.ui.main_window.find_steam", lambda: None)
    w = MainWindow()
    assert isinstance(w.centralWidget(), QLabel)
    assert "Steam not found" in w.centralWidget().text()


def test_shortcuts_and_kind_filter(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    names = [w.proxy.index(i, 0).data() for i in range(5)]
    assert "My Emu Game" in names and "Retro Thing" in names
    idx = w.proxy.index(names.index("Retro Thing"), 0)
    assert idx.data(Qt.ToolTipRole) == "Non-Steam shortcut"
    w.kind_box.setCurrentIndex(w.kind_box.findData("shortcut"))
    assert w.proxy.rowCount() == 2
    w.kind_box.setCurrentIndex(w.kind_box.findData("steam"))
    assert w.proxy.rowCount() == 3


def test_account_switch_reloads(app, tmp_path, monkeypatch):
    steam = make_fake_steam(tmp_path)
    (steam / "userdata" / "5").mkdir()
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(steam))
    w = MainWindow()
    assert w.proxy.rowCount() == 5
    w.account_box.setCurrentIndex(next(i for i in range(w.account_box.count()) if w.account_box.itemData(i).id3 == "5"))
    assert w.proxy.rowCount() == 3  # no shortcuts for this account


def test_api_key_dialog(app, tmp_path, monkeypatch):
    import keyring
    from keyring.backend import KeyringBackend

    class Mem(KeyringBackend):
        priority = 1
        d = {}

        def get_password(self, s, u):
            return self.d.get((s, u))

        def set_password(self, s, u, p):
            self.d[(s, u)] = p

        def delete_password(self, s, u):
            self.d.pop((s, u), None)

    old = keyring.get_keyring()
    keyring.set_keyring(Mem())
    try:
        monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
        warnings = []
        monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[2]))
        w = MainWindow()
        monkeypatch.setattr(QInputDialog, "getText", lambda *a: ("bad key with spaces", True))
        assert not w.ask_key() and warnings == ["That doesn't look like an API key"]
        monkeypatch.setattr(QInputDialog, "getText", lambda *a: ("abc123", True))
        assert w.ask_key()
        from steamart import secrets
        assert secrets.get_key() == "abc123"
    finally:
        keyring.set_keyring(old)


@pytest.fixture
def mem_keyring():
    import keyring
    from keyring.backend import KeyringBackend

    class Mem(KeyringBackend):
        priority = 1

        def __init__(self):
            self.d = {}

        def get_password(self, s, u):
            return self.d.get((s, u))

        def set_password(self, s, u, p):
            self.d[(s, u)] = p

        def delete_password(self, s, u):
            self.d.pop((s, u), None)

    old = keyring.get_keyring()
    keyring.set_keyring(Mem())
    yield
    keyring.set_keyring(old)


def _settle(app):
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone()
    app.processEvents()


def test_web_key_dialog_saves_and_deletes(app, tmp_path, monkeypatch, mem_keyring):
    from steamart import secrets
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    monkeypatch.setattr("steamart.steam.webapi.owned_games_cached", lambda *a, **k: [])
    w = MainWindow()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a: ("webkey1", True))
    assert w.ask_web_key() and secrets.get_key(name="steamwebapi") == "webkey1"
    monkeypatch.setattr(QInputDialog, "getText", lambda *a: ("", True))
    assert w.ask_web_key() and secrets.get_key(name="steamwebapi") is None
    _settle(app)


def test_owned_games_merge_and_filter(app, tmp_path, monkeypatch, mem_keyring):
    from steamart import secrets
    from steamart.steam.library import Game
    from steamart.steam.paths import STEAMID64_BASE
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    secrets.set_key("webkey1", name="steamwebapi")
    calls = []

    def fake_owned(key, steamid64, http, cache_dir, **kw):
        calls.append((key, steamid64))
        assert cache_dir.name == "owned"
        return [Game(999001, "Zzz Uninstalled"), Game(620, "Portal 2 dupe")]

    monkeypatch.setattr("steamart.steam.webapi.owned_games_cached", fake_owned)
    w = MainWindow()
    _settle(app)
    assert calls == [("webkey1", STEAMID64_BASE + 22202)]
    assert w.proxy.rowCount() == 6  # 5 + the one new game; appid 620 already present
    w.kind_box.setCurrentIndex(w.kind_box.findData("owned"))
    assert [w.proxy.index(i, 0).data() for i in range(w.proxy.rowCount())] == ["Zzz Uninstalled"]
    assert w.proxy.index(0, 0).data(Qt.ToolTipRole) == "Owned, not installed"
    w.kind_box.setCurrentIndex(w.kind_box.findData("steam"))
    assert w.proxy.rowCount() == 3  # installed Steam games only


def test_owned_games_error_goes_to_status_bar(app, tmp_path, monkeypatch, mem_keyring):
    from steamart import secrets
    from steamart.steam import webapi
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    secrets.set_key("webkey1", name="steamwebapi")

    def private(*a, **k):
        raise webapi.PrivateProfileError(webapi.PRIVATE)

    monkeypatch.setattr("steamart.steam.webapi.owned_games_cached", private)
    w = MainWindow()
    _settle(app)
    assert "private" in w.statusBar().currentMessage()
    assert w.proxy.rowCount() == 5


def test_bulk_action_builds_dialog(app, tmp_path, monkeypatch, mem_keyring):
    import sys
    import types
    from PySide6.QtCore import QObject, Signal
    from steamart import secrets
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    secrets.set_key("sgdbkey", name="steamgriddb")
    seen = []

    class FakeBulk(QObject):
        applied = Signal()

        def __init__(self, *args):
            super().__init__()
            seen.append(args)

        def exec(self):
            self.applied.emit()

    monkeypatch.setitem(sys.modules, "steamart.ui.bulk_dialog", types.SimpleNamespace(BulkDialog=FakeBulk))
    w = MainWindow()
    w.search.setText("portal")  # the dialog must still get every game, not the filtered view
    w.open_bulk()
    games, grid, client, http, store, running, parent = seen[0]
    assert len(games) == 5 and grid == w.current_account().grid_dir
    assert client is w.client and http is w.http and parent is w
    assert callable(running) and store is w.stores["22202"]


def _msgs(monkeypatch, answer):
    seen = {"info": [], "ask": [], "warn": []}
    monkeypatch.setattr(QMessageBox, "information", lambda *a: seen["info"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: seen["warn"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: seen["ask"].append(a[2]) or answer)
    return seen


def _window_with_applied_art(tmp_path, monkeypatch):
    from steamart.apply import apply_image
    from steamart.artnames import Art
    from tests.fakesteam import PNG_1X1
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    monkeypatch.setattr("steamart.ui.main_window.process.steam_running", lambda: False)
    w = MainWindow()  # no SteamGridDB key anywhere: revert must not need one
    grid = w.current_account().grid_dir
    (grid / "620p.png").write_bytes(b"original")
    apply_image(grid, 620, Art.CAPSULE, PNG_1X1, w._store())
    return w, grid


def test_revert_all_nothing_to_revert(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    seen = _msgs(monkeypatch, QMessageBox.Yes)
    w = MainWindow()
    w.revert_all()
    assert "Nothing to revert" in seen["info"][0] and not seen["ask"]


def test_revert_all_yes_and_no(app, tmp_path, monkeypatch):
    w, grid = _window_with_applied_art(tmp_path, monkeypatch)
    assert (grid / "620p.png").read_bytes() != b"original"
    seen = _msgs(monkeypatch, QMessageBox.No)
    w.revert_all()
    assert "1 games" in seen["ask"][0] and w._store().games() == [620]
    assert (grid / "620p.png").read_bytes() != b"original"  # answering No changes nothing
    _msgs(monkeypatch, QMessageBox.Yes)
    w.revert_all()
    assert w._store().games() == [] and (grid / "620p.png").read_bytes() == b"original"
    assert w.statusBar().currentMessage() == "Reverted 1 games"


def _plain_boxes(monkeypatch):
    """Capture (text, textFormat) of every QMessageBox run via exec instead of showing it."""
    seen = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: seen.append((self.text(), self.textFormat())) or 0)
    return seen


def test_revert_all_oserror_warns(app, tmp_path, monkeypatch):
    w, grid = _window_with_applied_art(tmp_path, monkeypatch)
    _msgs(monkeypatch, QMessageBox.Yes)
    boxes = _plain_boxes(monkeypatch)

    def boom(grid):
        try:
            from steamart.backup import BackupError  # another change adds it; it is an OSError
        except ImportError:
            BackupError = OSError
        raise BackupError("<b>disk full</b>")

    monkeypatch.setattr(w._store(), "revert_all", boom)
    w.revert_all()
    assert "<b>disk full</b>" in boxes[0][0]
    assert boxes[0][1] == Qt.PlainText  # error text may come from file names


def test_refresh_owned_uses_force(app, tmp_path, monkeypatch, mem_keyring):
    from steamart import secrets
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    calls = []
    monkeypatch.setattr("steamart.steam.webapi.owned_games_cached",
                        lambda key, sid, http, cache_dir, force=False: calls.append((cache_dir, force)) or [])
    w = MainWindow()
    _settle(app)
    assert calls == [] and not w.refresh_action.isEnabled()  # no key yet
    secrets.set_key("webkey1", name="steamwebapi")
    w.reload()
    _settle(app)
    assert w.refresh_action.isEnabled()
    w.refresh_action.trigger()
    _settle(app)
    assert [f for _, f in calls] == [False, True] and calls[0][0].name == "owned"


def test_account_switch_does_not_force_refresh(app, tmp_path, monkeypatch, mem_keyring):
    from steamart import secrets
    steam = make_fake_steam(tmp_path)
    (steam / "userdata" / "5").mkdir()
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(steam))
    secrets.set_key("webkey1", name="steamwebapi")
    calls = []
    monkeypatch.setattr("steamart.steam.webapi.owned_games_cached",
                        lambda key, sid, http, cache_dir, force=False: calls.append(force) or [])
    w = MainWindow()
    w.account_box.setCurrentIndex(1)  # index 1 is truthy: it used to land in force=
    _settle(app)
    assert calls == [False, False]


def test_dialogs_are_freed(app, tmp_path, monkeypatch, mem_keyring):
    import sys
    import types
    from PySide6.QtCore import QObject, Signal
    from steamart import secrets
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    secrets.set_key("sgdbkey", name="steamgriddb")
    freed = []

    class Fake(QObject):
        applied = Signal()

        def __init__(self, *args):
            super().__init__()

        def exec(self):
            pass

        def deleteLater(self):
            freed.append(1)

    monkeypatch.setitem(sys.modules, "steamart.ui.bulk_dialog", types.SimpleNamespace(BulkDialog=Fake))
    monkeypatch.setitem(sys.modules, "steamart.ui.art_browser", types.SimpleNamespace(ArtBrowser=Fake))
    w = MainWindow()
    w.open_bulk()
    w.open_browser(w.model.games[0])
    assert len(freed) == 2


def test_restart_runs_in_background(app, tmp_path, monkeypatch):
    import threading
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    _msgs(monkeypatch, QMessageBox.Yes)
    gate, ran_in = threading.Event(), []
    monkeypatch.setattr("steamart.ui.main_window.process.restart_steam",
                        lambda: ran_in.append(threading.current_thread()) or gate.wait(5) or True)
    w = MainWindow()
    w.restart_steam()  # returns at once even though the worker is still waiting
    assert not w.restart_action.isEnabled()
    gate.set()
    _settle(app)
    assert w.restart_action.isEnabled() and w.statusBar().currentMessage() == "Steam restarted"
    assert ran_in[0] is not threading.main_thread()


def test_restart_failure_warns_plain(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    _msgs(monkeypatch, QMessageBox.Yes)
    boxes = _plain_boxes(monkeypatch)
    monkeypatch.setattr("steamart.ui.main_window.process.restart_steam", lambda: False)
    w = MainWindow()
    w.restart_steam()
    _settle(app)
    assert "did not shut down" in boxes[0][0] and w.restart_action.isEnabled()


def test_thumbnails_resolved_once_and_cached(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QPixmapCache
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    calls = []
    import steamart.ui.main_window as mw
    real = mw.steam_default
    monkeypatch.setattr(mw, "steam_default", lambda *a: calls.append(a) or real(*a))
    QPixmapCache.clear()
    w = MainWindow()
    def paint_all():
        for r in range(w.model.rowCount()):
            w.model.data(w.model.index(r), Qt.DecorationRole)

    for _ in range(3):
        paint_all()
    first = len(calls)
    assert first and len({c[1] for c in calls}) == first  # once per game, not once per paint
    w.refresh_art()
    paint_all()
    assert len(calls) == 2 * first  # refresh clears the path cache


def test_art_packs_menu_in_toolbar(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    assert [a.text() for a in w.export_action.parent().actions()] == ["Export art pack…", "Import art pack…"]


def test_enter_opens_browser_and_ctrl_f_focuses_search(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QModelIndex
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    w.show()
    w.activateWindow()
    QTest.qWaitForWindowActive(w)
    opened = []
    monkeypatch.setattr(w, "open_browser", lambda g: opened.append(g))
    w.game_activated.disconnect()
    w.game_activated.connect(w.open_browser)
    w.view.setFocus()
    w.view.setCurrentIndex(w.proxy.index(0, 0))
    QTest.keyClick(w.view, Qt.Key_Return)
    assert len(opened) == 1 and opened[0] is w.proxy.index(0, 0).data(Qt.UserRole)
    w.search.clearFocus()
    QTest.keySequence(w, QKeySequence.Find)
    assert w.search.hasFocus()
