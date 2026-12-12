"""Settings and welcome dialogs (offscreen) with in-memory secrets and fake network."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx  # noqa: E402
import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QSettings, QThreadPool  # noqa: E402
from PySide6.QtGui import QDesktopServices  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMessageBox  # noqa: E402

from steamart import secrets, sgdb  # noqa: E402
from steamart.steam import webapi  # noqa: E402
from steamart.ui import settings_dialog as sd  # noqa: E402

app = QApplication.instance() or QApplication([])
KEY = "SECRETKEY123abc"
SID = webapi.STEAMID64_BASE + 5


def settle():
    for _ in range(5):
        QThreadPool.globalInstance().waitForDone()
        app.processEvents()


class FakeClient:
    outcome = None  # exception to raise, or None

    def __init__(self, key, cache_dir):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def search(self, term):
        if FakeClient.outcome:
            raise FakeClient.outcome
        return []


@pytest.fixture
def env(monkeypatch, tmp_path):
    store, opened = {}, []
    monkeypatch.setattr(secrets, "get_key", lambda name="steamgriddb": store.get(name))
    monkeypatch.setattr(secrets, "set_key", lambda v, name="steamgriddb": store.__setitem__(name, secrets._validate(v)))
    monkeypatch.setattr(secrets, "delete_key", lambda name="steamgriddb": store.pop(name, None))
    monkeypatch.setattr(sd.sgdb, "Client", FakeClient)
    FakeClient.outcome = None
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    ini = str(tmp_path / "s.ini")
    monkeypatch.setattr(sd, "_settings", lambda: QSettings(ini, QSettings.IniFormat))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    return store, opened


def dlg(**kw):
    return sd.SettingsDialog(cache_dir="/tmp/x", **kw)


def texts(d):
    return [w.text() for w in d.findChildren(QLabel)]


def test_save_ok(env):
    store, opened = env
    d, got = dlg(), []
    d.keys_changed.connect(lambda: got.append(1))
    d.sgdb.edit.setText(f"  {KEY}\n")
    d.sgdb.save()
    settle()
    assert store["steamgriddb"] == KEY and got == [1]
    assert d.sgdb.result.text() == "Key works"
    assert d.sgdb.status.text().startswith("✓") and d.sgdb.edit.text() == ""
    assert not any(KEY in t for t in texts(d))
    d.sgdb.get_btn.click()
    assert opened == [sd.SGDB_URL]


@pytest.mark.parametrize("exc,msg", [(sgdb.InvalidKeyError("x"), "SteamGridDB rejected this key"),
                                     (sgdb.OfflineError("x"), "Couldn't reach SteamGridDB, saved anyway")])
def test_save_failures(env, exc, msg):
    FakeClient.outcome = exc
    d = dlg()
    d.sgdb.edit.setText(KEY)
    d.sgdb.save()
    settle()
    assert d.sgdb.result.text() == msg


def test_bad_key_and_keychain(env, monkeypatch):
    d = dlg()
    d.sgdb.edit.setText("has space")
    d.sgdb.save()
    assert "doesn't look like" in d.sgdb.result.text() and not env[0]

    def boom(*a, **k):
        raise secrets.KeychainUnavailable("x")
    monkeypatch.setattr(secrets, "set_key", boom)
    d.sgdb.edit.setText(KEY)
    d.sgdb.save()
    assert "Desktop Mode" in d.sgdb.result.text()
    assert not any(KEY in t for t in texts(d))


def test_remove(env):
    store, _ = env
    store["steamgriddb"] = KEY
    d, got = dlg(), []
    d.keys_changed.connect(lambda: got.append(1))
    assert d.sgdb.status.text().startswith("✓")
    d.sgdb.remove()
    assert "steamgriddb" not in store and d.sgdb.status.text() == "Not set" and got == [1]


def test_toggle(env):
    d = dlg()
    assert d.sgdb.edit.echoMode() == QLineEdit.Password
    d.sgdb.toggle.click()
    assert d.sgdb.edit.echoMode() == QLineEdit.Normal
    d.sgdb.toggle.click()
    assert d.sgdb.edit.echoMode() == QLineEdit.Password


@pytest.mark.parametrize("status,msg", [(200, "Key works"), (403, "Steam rejected this key")])
def test_web_key(env, status, msg):
    body = {"response": {"games": []}}
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))
    d = dlg(steamid64=SID, http=http)
    d.web.edit.setText(KEY)
    d.web.save()
    settle()
    assert env[0]["steamwebapi"] == KEY and d.web.result.text() == msg


def test_web_without_steamid_just_saves(env):
    d = dlg()
    d.web.edit.setText(KEY)
    d.web.save()
    settle()
    assert env[0]["steamwebapi"] == KEY and "saved" in d.web.result.text().lower()


def test_close_mid_test_is_safe(env):
    d = dlg()
    d.sgdb.edit.setText(KEY)
    d.sgdb.save()
    d.deleteLater()
    del d
    settle()


def test_welcome_once_then_suppressed(env, monkeypatch):
    shown = []
    monkeypatch.setattr(sd.WelcomeDialog, "exec", lambda self: shown.append(self) or self.never.setChecked(True)
                        or self.done(QDialog.Rejected))
    assert sd.maybe_show_welcome(None, cache_dir="/tmp/x") is True
    assert sd.maybe_show_welcome(None, cache_dir="/tmp/x") is False and len(shown) == 1


def test_welcome_later_without_checkbox_shows_again(env, monkeypatch):
    monkeypatch.setattr(sd.WelcomeDialog, "exec", lambda self: self.done(QDialog.Rejected))
    assert sd.maybe_show_welcome(None, cache_dir="/tmp/x") is True
    assert sd.maybe_show_welcome(None, cache_dir="/tmp/x") is True


def test_welcome_not_shown_with_key_or_unavailable_keychain(env, monkeypatch):
    env[0]["steamgriddb"] = KEY
    assert sd.maybe_show_welcome(None, cache_dir="/tmp/x") is False
    env[0].clear()

    def boom(name="steamgriddb"):
        raise secrets.KeychainUnavailable("x")
    monkeypatch.setattr(secrets, "get_key", boom)
    monkeypatch.setattr(sd.WelcomeDialog, "exec", lambda self: 0)
    assert sd.maybe_show_welcome(None, cache_dir="/tmp/x") is True


def test_welcome_setup_opens_settings(env, monkeypatch):
    opened = []
    monkeypatch.setattr(sd.SettingsDialog, "exec", lambda self: opened.append(self))
    w = sd.WelcomeDialog(cache_dir="/tmp/x")
    w._setup()
    assert len(opened) == 1 and w.result() == QDialog.Accepted
