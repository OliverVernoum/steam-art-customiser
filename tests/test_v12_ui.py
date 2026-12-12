"""v1.2 frontend: theme, icon, first-load banner, progress text."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication

from steamart.steam.library import Game
from steamart.ui import theme
from tests.test_art_browser import make as make_browser, settle as settle_browser
from tests.test_bulk_dialog import make as make_bulk, settle as settle_bulk

app = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(tmp_path / "qs"))
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "qs"))
    monkeypatch.setattr("steamart.ui.art_browser._settings", lambda: QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))


def lum(c: QColor) -> float:
    f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4  # noqa: E731
    return 0.2126 * f(c.redF()) + 0.7152 * f(c.greenF()) + 0.0722 * f(c.blueF())


def contrast(a, b) -> float:
    hi, lo = sorted((lum(QColor(a)), lum(QColor(b))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_apply_theme_sets_fusion_and_palette(monkeypatch):
    old = (app.style().objectName(), app.palette(), app.styleSheet())
    monkeypatch.delenv("STEAMART_THEME", raising=False)
    try:
        sheets = []
        monkeypatch.setattr(app, "setStyleSheet", sheets.append)  # a stylesheet hides the real style's name
        assert theme.apply_theme(app) is True
        assert app.style().objectName().lower() == "fusion"
        assert sheets[0].startswith(theme.STYLE) and "check.svg" in sheets[0]
        assert app.palette().color(QPalette.Window) == QColor(theme.BG)
        disabled = app.palette().color(QPalette.Disabled, QPalette.ButtonText)
        assert disabled != app.palette().color(QPalette.Active, QPalette.ButtonText)
    finally:
        monkeypatch.undo()
        app.setStyleSheet("")
        app.setStyle(old[0] or "Fusion")
        app.setPalette(old[1])
        app.setStyleSheet(old[2])


def test_system_theme_skips(monkeypatch):
    monkeypatch.setenv("STEAMART_THEME", "system")
    before = app.styleSheet()
    assert theme.apply_theme(app) is False
    assert app.styleSheet() == before


@pytest.mark.parametrize("fg,bg", [(theme.TEXT, theme.BG), (theme.TEXT, theme.BASE), (theme.TEXT, theme.PANEL),
                                   (theme.MUTED, theme.BG), (theme.MUTED, theme.PANEL),
                                   (theme.ON_ACCENT, theme.ACCENT), (theme.ACCENT, theme.BG)])
def test_contrast_is_readable(fg, bg):
    assert contrast(fg, bg) >= 4.5


def test_icon_asset_resolves():
    assert theme.asset_path("icon.png").is_file()
    assert not theme.app_icon().isNull() and isinstance(theme.app_icon(), QIcon)


def test_first_load_banner_shown_until_dismissed(tmp_path):
    dlg, *_ = make_browser(tmp_path, Game(620, "Portal 2"))
    assert not dlg.banner.isHidden()  # fresh cache dir; nothing dismissed
    dlg._dismiss_banner()
    assert dlg.banner.isHidden()
    dlg.close()
    again, *_ = make_browser(tmp_path, Game(620, "Portal 2"))
    assert again.banner.isHidden()  # dismissal remembered (and the cache is warm now)


def test_banner_hidden_when_thumbnails_cached(tmp_path):
    make_browser(tmp_path, Game(620, "Portal 2"))  # downloads and caches thumbnails
    dlg, *_ = make_browser(tmp_path, Game(620, "Portal 2"))
    assert dlg.banner.isHidden()


def test_thumbnail_tiles_start_as_loading_then_fill(tmp_path):
    dlg, *_ = make_browser(tmp_path, Game(620, "Portal 2"))
    assert all(dlg.results.item(i).text() == "" for i in range(dlg.results.count()))
    dlg._show_assets(dlg.art, [{"id": 9, "thumb": "x"}], 1)
    assert dlg.results.item(dlg.results.count() - 1).text() == "Loading…"


def test_bulk_progress_text_names_the_game(tmp_path):
    dlg, *_ = make_bulk(tmp_path)
    dlg._names = ["Portal 2", "Half-Life"]
    dlg._on_progress(2, 40)
    assert dlg.summary.text() == "2 of 40 — Half-Life"
    dlg.preview_btn.click()
    settle_bulk()
    dlg.apply_btn.click()
    settle_bulk()
    assert dlg.summary.text().startswith("Done! Applied 4 of 4 images.")
