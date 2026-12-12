"""Friendly API key setup: a settings dialog for both keys and a first-run welcome. Keys live only in the keychain."""
from pathlib import Path

import httpx
from PySide6.QtCore import QObject, QRunnable, QSettings, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QVBoxLayout)

from steamart import secrets, sgdb
from steamart.steam import webapi

SGDB_URL = "https://www.steamgriddb.com/profile/preferences/api"
WEB_URL = "https://steamcommunity.com/dev/apikey"
KEYCHAIN_MSG = ("Your system's keychain isn't available, so the key can't be saved safely. "
                "On Steam Deck, switch to Desktop Mode and try again.")


def _label(text: str, *, bold=False, wrap=True) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)  # some text comes from the network or errors
    label.setWordWrap(wrap)
    if bold:
        font = label.font()
        font.setBold(True)
        label.setFont(font)
    return label


class _Signals(QObject):
    done = Signal(str)  # "ok", "invalid", "offline" or "unknown"


class _Check(QRunnable):
    """Run test() off the UI thread; it returns the outcome word and never raises."""

    def __init__(self, test):
        super().__init__()
        self.test = test
        self.signals = _Signals()  # owned by the task, so it outlives the dialog

    def run(self):
        try:
            outcome = self.test()
        except Exception:  # never show or log the exception: it could echo the key
            outcome = "unknown"
        try:
            self.signals.done.emit(outcome)
        except RuntimeError:  # the dialog was closed while we worked
            pass


class _KeySection(QGroupBox):
    changed = Signal()

    def __init__(self, title, blurb, extra, get_label, get_url, name, test, parent=None):
        super().__init__(title, parent)
        self.name, self.test, self.url = name, test, get_url
        self.ok_messages = {"ok": "Key works", "invalid": "Rejected",
                            "offline": "Couldn't reach the server, saved anyway",
                            "unknown": "Saved, but couldn't be tested"}
        self.status = _label("")
        self.result = _label("")
        self.edit = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Paste your key here")
        self.edit.setClearButtonEnabled(True)
        self.edit.returnPressed.connect(self.save)
        self.toggle = QPushButton("Show", checkable=True, toggled=self._toggled)
        self.save_btn = QPushButton("Save", clicked=self.save)
        self.remove_btn = QPushButton("Remove", clicked=self.remove)
        self.get_btn = get_btn = QPushButton(get_label, clicked=lambda: QDesktopServices.openUrl(QUrl(get_url)))
        row = QHBoxLayout()
        for w in (self.edit, self.toggle):
            row.addWidget(w)
        buttons = QHBoxLayout()
        for w in (get_btn, self.save_btn, self.remove_btn):
            buttons.addWidget(w)
        buttons.addStretch()
        lay = QVBoxLayout(self)
        lay.addWidget(_label(blurb))
        if extra:
            lay.addWidget(_label(extra))
        lay.addWidget(self.status)
        lay.addLayout(row)
        lay.addLayout(buttons)
        lay.addWidget(self.result)
        self.refresh()

    def refresh(self):
        has = secrets.get_key(self.name) is not None
        self.status.setText("✓ Saved in your system keychain" if has else "Not set")
        self.remove_btn.setEnabled(has)

    def _toggled(self, shown):
        self.edit.setEchoMode(QLineEdit.Normal if shown else QLineEdit.Password)
        self.toggle.setText("Hide" if shown else "Show")

    def _say(self, text):
        self.result.setText(text)

    def save(self):
        key = self.edit.text().strip()
        try:
            secrets.set_key(key, name=self.name)
        except ValueError:
            self._say("That doesn't look like an API key. Copy the whole key and paste it again.")
            return
        except secrets.KeychainUnavailable:
            self._say(KEYCHAIN_MSG)
            return
        self.edit.clear()
        self.refresh()
        self.changed.emit()
        self._say("Saved. Testing…")
        self.save_btn.setEnabled(False)
        task = _Check(lambda: self.test(key))
        task.signals.done.connect(self._tested)
        QThreadPool.globalInstance().start(task)

    def _tested(self, outcome):
        self.save_btn.setEnabled(True)
        self._say(self.ok_messages.get(outcome, self.ok_messages["unknown"]))

    def remove(self):
        if QMessageBox.question(self, "Remove key", "Remove this key from your system keychain?") != QMessageBox.Yes:
            return
        try:
            secrets.delete_key(self.name)
        except secrets.KeychainUnavailable:
            self._say(KEYCHAIN_MSG)
            return
        self.refresh()
        self._say("Key removed.")
        self.changed.emit()


class SettingsDialog(QDialog):
    keys_changed = Signal()

    def __init__(self, parent=None, *, cache_dir: Path, steamid64: int | None = None, http=None):
        super().__init__(parent)
        self.setWindowTitle("API keys")
        self.cache_dir, self.steamid64, self.http = Path(cache_dir), steamid64, http

        self.sgdb = _KeySection(
            "SteamGridDB API key (required)",
            "SteamGridDB is where the artwork comes from. A free key lets this app search it for you.",
            None, "Get a free key", SGDB_URL, "steamgriddb", self._test_sgdb)
        self.sgdb.ok_messages["invalid"] = "SteamGridDB rejected this key"
        self.sgdb.ok_messages["offline"] = "Couldn't reach SteamGridDB, saved anyway"
        self.web = _KeySection(
            "Steam Web API key (optional)",
            "Shows games you own but haven't installed.",
            "On Steam's page, the domain field can be anything, like \"localhost\".",
            "Get a key", WEB_URL, "steamwebapi", self._test_web)
        self.web.ok_messages["invalid"] = "Steam rejected this key"
        for section in (self.sgdb, self.web):
            section.changed.connect(self.keys_changed)
        close = QPushButton("Close", clicked=self.accept, default=True)
        lay = QVBoxLayout(self)
        lay.addWidget(self.sgdb)
        lay.addWidget(self.web)
        lay.addWidget(close, alignment=Qt.AlignRight)
        self.setMinimumWidth(480)

    def _test_sgdb(self, key):
        try:
            with sgdb.Client(key, self.cache_dir) as client:
                client.search("Portal")
        except sgdb.InvalidKeyError:
            return "invalid"
        except sgdb.OfflineError:
            return "offline"
        except sgdb.SGDBError:
            return "unknown"
        return "ok"

    def _test_web(self, key):
        if self.steamid64 is None:
            return "unknown"
        try:
            if self.http is not None:
                webapi.owned_games(key, self.steamid64, self.http)
            else:
                with httpx.Client(timeout=15) as http:
                    webapi.owned_games(key, self.steamid64, http)
        except webapi.InvalidWebKeyError:
            return "invalid"
        except webapi.WebAPIOffline:
            return "offline"
        except webapi.PrivateProfileError:
            return "ok"  # Steam accepted the key; the profile just hides its games
        except webapi.WebAPIError:
            return "unknown"
        return "ok"


def _settings() -> QSettings:
    return QSettings("steamart", "steamart")


class WelcomeDialog(QDialog):
    def __init__(self, parent=None, *, cache_dir: Path, steamid64: int | None = None):
        super().__init__(parent)
        self.setWindowTitle("Welcome")
        self.cache_dir, self.steamid64 = Path(cache_dir), steamid64
        self.never = QCheckBox("Don't show this again")
        setup = QPushButton("Set up API key…", clicked=self._setup, default=True)
        later = QPushButton("Later", clicked=self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self.never)
        buttons.addStretch()
        buttons.addWidget(later)
        buttons.addWidget(setup)
        lay = QVBoxLayout(self)
        lay.addWidget(_label("Welcome to Steam Art Customiser", bold=True))
        for text in ("1. Get a free SteamGridDB key. It only takes a minute.",
                     "2. Pick a game and the art you like.",
                     "3. Close Steam (or press Restart Steam), then press Apply. "
                     "Everything is backed up, so you can always revert."):
            lay.addWidget(_label(text))
        lay.addWidget(_label("The first time art loads, thumbnails are downloaded, so it may take a few seconds."))
        lay.addLayout(buttons)
        self.setMinimumWidth(460)

    def _setup(self):
        SettingsDialog(self, cache_dir=self.cache_dir, steamid64=self.steamid64).exec()
        self.accept()

    def done(self, result):
        if self.never.isChecked():
            _settings().setValue("welcome/dismissed", True)
        super().done(result)


def maybe_show_welcome(parent, *, cache_dir, steamid64=None) -> bool:
    try:
        has_key = secrets.get_key() is not None
    except secrets.KeychainUnavailable:
        has_key = False
    if has_key or _settings().value("welcome/dismissed", False, type=bool):
        return False
    WelcomeDialog(parent, cache_dir=cache_dir, steamid64=steamid64).exec()
    return True
