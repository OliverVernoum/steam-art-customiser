import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)  # skips if system Qt libs (libEGL) are missing
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from steamart.ui.main_window import MainWindow  # noqa: E402
from tests.fakesteam import make_fake_steam  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_games_and_filters(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(make_fake_steam(tmp_path)))
    w = MainWindow()
    assert w.current_account().id3 == "22202"
    assert w.proxy.rowCount() == 3
    w.search.setText("portal")
    assert w.proxy.rowCount() == 2
    w.search.setText("")
    w.missing.setChecked(True)
    names = [w.proxy.index(i, 0).data() for i in range(w.proxy.rowCount())]
    assert "Portal 2" not in names and len(names) == 2


def test_steam_not_found(app, tmp_path, monkeypatch):
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(tmp_path / "nope"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("steamart.ui.main_window.find_steam", lambda: None)
    w = MainWindow()
    assert isinstance(w.centralWidget(), QLabel)
    assert "Steam not found" in w.centralWidget().text()
