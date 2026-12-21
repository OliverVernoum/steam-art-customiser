import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)  # skips if system Qt libs (libEGL) are missing
from PySide6.QtCore import QSettings, QStandardPaths, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from steamart.ui.main_window import MainWindow  # noqa: E402
from tests.fakesteam import make_fake_steam  # noqa: E402


@pytest.fixture(autouse=True)
def _test_appdata(tmp_path, monkeypatch):
    QStandardPaths.setTestModeEnabled(True)  # never touch the real app data folder
    monkeypatch.setattr(MainWindow, "_appdata", lambda self: tmp_path / "appdata")  # and keep tests apart
    QSettings.setDefaultFormat(QSettings.IniFormat)  # nor the real settings (e.g. a remembered Steam folder)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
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
    w.search.setText("portal 2")
    assert w.proxy.rowCount() == 5  # debounced: typing doesn't refilter on every key
    QTest.qWait(300)
    assert w.proxy.rowCount() == 1 and w.count.text() == "1 of 5 games"
    w.search.setText("")
    w.missing.setChecked(True)
    names = [w.proxy.index(i, 0).data() for i in range(w.proxy.rowCount())]
    assert "Portal 2" not in names and len(names) == 4


def test_steam_not_found(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(tmp_path / "nope"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("steamart.ui.main_window.find_steam", lambda *a: None)
    w = MainWindow()
    assert w.stack.currentWidget() is w.nosteam_page and w.bar.isHidden()
    assert w.nosteam_title.text() == "Steam not found"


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


def test_settings_opens_dialog_and_resets_client(app, tmp_path, monkeypatch):
    import steamart.ui.main_window as mw
    from steamart.steam.paths import STEAMID64_BASE
    seen = {}

    class FakeSettings:
        def __init__(self, parent, **kw):
            seen.update(kw)
            from PySide6.QtCore import QObject, Signal

            class S(QObject):
                keys_changed = Signal()
            self.s = S()
            self.keys_changed = self.s.keys_changed

        def exec(self):
            self.keys_changed.emit()

        def deleteLater(self):
            pass

    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    monkeypatch.setattr(mw, "SettingsDialog", FakeSettings)
    w = MainWindow()
    w.client = object()
    w.open_settings()
    assert w.client is None  # rebuilt with the new key
    assert seen["steamid64"] == 22202 + STEAMID64_BASE and seen["cache_dir"] == tmp_path / "appdata" / "cache"


def test_update_check_every_start_and_opt_out(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    started = []
    monkeypatch.setattr(w.pool, "start", lambda task: started.append(task))
    monkeypatch.setenv("STEAMART_NO_UPDATE_CHECK", "1")
    w.check_updates()
    assert started == []
    w.check_updates(manual=True)  # the menu item always checks
    monkeypatch.delenv("STEAMART_NO_UPDATE_CHECK")
    w.check_updates()
    w.check_updates()  # no once-a-day limit: a release made since the last start must show up
    assert len(started) == 3


def test_auto_update_failure_shows_in_status_bar(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    w._update_failed(False, "Couldn't check for updates (no connection to GitHub?).")
    assert "Couldn't check for updates" in w.statusBar().currentMessage()


def test_update_prompt_download_skip_and_latest(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from steamart import updates
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    upd = updates.Update("9.0.0", updates.PAGE_PREFIX + "tag/v9.0.0")
    opened, info, click = [], [], {"text": "Download…"}
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton",
                        lambda self: next(b for b in self.buttons() if b.text() == click["text"]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: info.append(a[2]))
    w._update_found(False, upd)
    assert opened == [upd.page]  # not an installed Windows copy: open the release page
    click["text"] = "Skip this version"
    w._update_found(False, upd)
    opened.clear()
    w._update_found(False, upd)  # skipped version: no prompt on automatic checks
    assert opened == [] and QSettings().value("updates/skip") == "9.0.0"
    w._update_found(True, None)
    assert info and "latest version" in info[0]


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
    seen, kw = [], []

    class FakeBulk(QObject):
        applied = Signal()

        def __init__(self, *args, **kwargs):
            super().__init__()
            seen.append(args)
            kw.append(kwargs)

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
    assert kw[0] == {"steam": w.steam, "only_missing": False}
    w.open_fill_missing()  # the toolbar action: same dialog, "no art at all" mode
    assert kw[1] == {"steam": w.steam, "only_missing": True}
    assert "Fill missing art…" in [a.text() for a in w.bar.actions()]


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

        def __init__(self, *args, **kwargs):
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
    _settle(app)
    first = len(calls)
    assert first and len({c[1] for c in calls}) == first  # once per game, not once per paint
    w.refresh_art()
    paint_all()
    _settle(app)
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


def test_thumbnail_loads_in_background(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QPixmap, QPixmapCache
    from steamart.ui.main_window import NO_ART_ROLE
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    QPixmapCache.clear()
    w = MainWindow()
    _settle(app)  # the window may have started loading visible tiles already
    w.refresh_art()
    row = next(i for i, g in enumerate(w.model.games) if g.appid == 620)  # has custom art
    changed = []
    w.model.dataChanged.connect(lambda a, b, roles: changed.append(a.row()))
    index = w.model.index(row)
    assert index.data(Qt.DecorationRole) is None  # placeholder while loading; no disk work here
    assert index.data(Qt.DecorationRole) is None and len(w.model.loading) == 1  # asked once, not twice
    _settle(app)
    assert isinstance(index.data(Qt.DecorationRole), QPixmap) and changed == [row]
    shortcut = next(i for i, g in enumerate(w.model.games) if g.kind == "shortcut")
    w.model.index(shortcut).data(Qt.DecorationRole)
    _settle(app)
    assert w.model.index(shortcut).data(Qt.DecorationRole) is None
    assert w.model.index(shortcut).data(NO_ART_ROLE) is True  # no art anywhere: the tile says so


def test_stale_thumbnail_ignored(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QPixmap, QPixmapCache
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    _settle(app)
    w.refresh_art()
    row = next(i for i, g in enumerate(w.model.games) if g.appid == 620)
    w.model.index(row).data(Qt.DecorationRole)
    w.reload()  # e.g. account switch: the result, queued but not yet delivered, is now stale
    _settle(app)
    assert not QPixmapCache.find(w.model._key(620), QPixmap()) and not w.model.loading


def test_empty_search_shows_message(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    assert w.stack.currentWidget() is w.view
    w.search.setText("no such game")
    w._refilter()  # skip the debounce
    assert w.stack.currentWidget() is w.empty and w.empty.text() == "No games match your search"
    w.search.setText("")
    w._refilter()
    assert w.stack.currentWidget() is w.view


def test_locate_steam_flow(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from steamart.ui.main_window import STEAM_PATH_KEY
    monkeypatch.delenv("STEAMART_STEAM_PATH", raising=False)
    monkeypatch.setattr("steamart.ui.main_window.find_steam", lambda remembered=None: None)
    boxes = _plain_boxes(monkeypatch)
    w = MainWindow()
    assert w.stack.currentWidget() is w.nosteam_page
    steam = make_fake_steam(tmp_path / "elsewhere")
    picks = iter(["", str(tmp_path), str(steam)])  # cancel, a non-Steam folder, then the real one
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: next(picks))
    w.locate_button.click()
    assert w.stack.currentWidget() is w.nosteam_page and not boxes
    w.locate_button.click()
    assert "doesn't look like a Steam folder" in boxes[0][0] and QSettings().value(STEAM_PATH_KEY) is None
    w.locate_button.click()
    assert QSettings().value(STEAM_PATH_KEY) == str(steam)
    assert w.stack.currentWidget() is w.view and not w.bar.isHidden() and w.proxy.rowCount() == 5


def test_remembered_steam_path_used(app, tmp_path, monkeypatch):
    from steamart.ui.main_window import STEAM_PATH_KEY
    monkeypatch.delenv("STEAMART_STEAM_PATH", raising=False)
    QSettings().setValue(STEAM_PATH_KEY, str(make_fake_steam(tmp_path)))
    assert MainWindow().proxy.rowCount() == 5


def test_delegate_paints_every_state(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    w.resize(1280, 800)
    w.show()
    _settle(app)
    delegate = w.view.itemDelegate()
    image = QImage(200, 300, QImage.Format_ARGB32)
    for row in range(w.proxy.rowCount()):  # loaded art, custom badge, no-art placeholder
        for state in (QStyle.State_None, QStyle.State_MouseOver, QStyle.State_Selected):
            option = QStyleOptionViewItem()
            w.view.initViewItemOption(option)
            option.rect = image.rect().adjusted(0, 0, -50, -50)
            option.state |= state
            image.fill(0)
            p = QPainter(image)
            delegate.paint(p, option, w.proxy.index(row, 0))
            p.end()
    assert w.grab().width() == 1280  # the whole grid paints too
    assert w.proxy.index(0, 0).data(Qt.DisplayRole) and w.proxy.index(0, 0).data(Qt.ToolTipRole)


def test_two_line_names_elide(app):
    from PySide6.QtGui import QFont
    from steamart.ui.main_window import _two_lines
    lines = _two_lines("A very long game name that cannot possibly fit on two short lines", QFont(), 100)
    assert len(lines) == 2 and lines[1].endswith("…")
    assert _two_lines("Portal", QFont(), 100) == ["Portal"]


def test_coverage_badge_counts_missing_library_art(app, tmp_path):
    from steamart.steam.library import Game
    from steamart.ui.main_window import COVERAGE_ROLE, GameModel
    from tests.fakesteam import PNG_1X1

    steam, grid = tmp_path / "steam", tmp_path / "grid"
    cache = steam / "appcache" / "librarycache"
    cache.mkdir(parents=True)
    grid.mkdir()
    for name in ("620_library_600x900.jpg", "620_header.jpg", "620_library_hero.jpg", "620_logo.png",
                 "440_library_600x900.jpg"):
        (cache / name).write_bytes(PNG_1X1)
    (grid / "440.png").write_bytes(PNG_1X1)  # custom art counts too
    model = GameModel(steam, grid, [Game(620, "Portal 2", installed=True), Game(440, "TF2", installed=True),
                                    Game(730, "CS2")])  # owned, not installed: Steam may not have cached its art
    for row in range(3):
        model.data(model.index(row), Qt.DecorationRole)
    _settle(app)
    assert [model.data(model.index(r), COVERAGE_ROLE) for r in range(3)] == [None, "2/4", None]
    assert model.data(model.index(1), Qt.ToolTipRole) == "TF2\nMissing: Hero, Logo"
