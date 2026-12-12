"""Main window: account picker, search box and a grid of game capsules."""
from pathlib import Path

import httpx
from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, QRunnable, QSize,
                            QSortFilterProxyModel, QStandardPaths, Qt, QThreadPool, Signal)
from PySide6.QtGui import QAction, QColor, QPixmap, QPixmapCache
from PySide6.QtWidgets import (QCheckBox, QComboBox, QInputDialog, QLabel, QLineEdit,
                               QListView, QMainWindow, QMessageBox, QToolBar)

from .. import secrets, sgdb
from ..artnames import Art, existing, steam_default
from ..backup import BackupStore
from ..steam import process
from ..steam.library import installed_games
from ..steam import webapi
from ..steam.paths import STEAMID64_BASE, find_steam, list_accounts
from ..steam.shortcuts import read_shortcuts

ICON = QSize(120, 180)
GRID = QSize(150, 250)  # tall enough for the icon plus two lines of name
KEY_HINT = "Get a key at steamgriddb.com → Preferences → API"
WEB_KEY_HINT = ("Optional: lets the app list games you own but haven't installed. "
                "Get yours at steamcommunity.com/dev/apikey")
NOT_FOUND = "Steam not found. Install Steam or set STEAMART_STEAM_PATH."


class _OwnedSignals(QObject):
    done = Signal(object, object)  # token, games
    failed = Signal(object, object)  # token, exception


class _OwnedTask(QRunnable):
    """Fetch owned games off the UI thread; the signals object lives on the window."""

    def __init__(self, signals, token, key, steamid64, http):
        super().__init__()
        self.signals, self.token, self.args = signals, token, (key, steamid64, http)

    def run(self):
        try:
            games = webapi.owned_games(*self.args)
        except Exception as exc:  # shown in the status bar, never raised in a thread
            self.signals.failed.emit(self.token, exc)
        else:
            self.signals.done.emit(self.token, games)


class GameModel(QAbstractListModel):
    def __init__(self, steam=None, grid=None, games=()):
        super().__init__()
        self.steam, self.grid, self.games = steam, grid, list(games)
        self.refresh_custom()

    def refresh_custom(self):
        self.custom = {g.appid for g in self.games if self.grid and existing(self.grid, g.appid, Art.CAPSULE)}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.games)

    def has_custom(self, row: int) -> bool:
        return self.games[row].appid in self.custom

    def _pixmap(self, row: int) -> QPixmap:
        game = self.games[row]
        custom = existing(self.grid, game.appid, Art.CAPSULE) if self.grid else []
        path = custom[0] if custom else steam_default(self.steam, game.appid) if self.steam else None
        key = f"capsule:{path}"  # lazy: only decoded when the view asks, then cached
        pix = QPixmap()
        if not QPixmapCache.find(key, pix):
            pix = QPixmap(str(path)) if path else QPixmap()
            if pix.isNull():
                pix = QPixmap(ICON)
                pix.fill(QColor("#555555"))
            else:
                pix = pix.scaled(ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            QPixmapCache.insert(key, pix)
        return pix

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.DisplayRole:
            return self.games[index.row()].name
        if role == Qt.DecorationRole:
            return self._pixmap(index.row())
        game = self.games[index.row()]
        if role == Qt.ToolTipRole and game.kind == "shortcut":
            return "Non-Steam shortcut"
        if role == Qt.ToolTipRole and not game.installed:
            return "Owned, not installed"
        if role == Qt.UserRole:
            return self.games[index.row()]
        return None


class GameFilter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.text = ""
        self.missing_only = False
        self.kind = "all"  # "all", "steam" (installed), "owned" (not installed) or "shortcut"

    def set_filters(self, text: str, missing_only: bool, kind: str = "all"):
        begin = getattr(self, "beginFilterChange", None)
        if begin:  # Qt 6.9+
            begin()
            self.text, self.missing_only, self.kind = text.strip().lower(), missing_only, kind
            self.endFilterChange()
        else:
            self.text, self.missing_only, self.kind = text.strip().lower(), missing_only, kind
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        game = model.games[row]
        if self.text and self.text not in game.name.lower():
            return False
        if self.kind == "steam" and (game.kind == "shortcut" or not game.installed):
            return False
        if self.kind == "owned" and (game.kind == "shortcut" or game.installed):
            return False
        if self.kind == "shortcut" and game.kind != "shortcut":
            return False
        return not (self.missing_only and model.has_custom(row))


class MainWindow(QMainWindow):
    game_activated = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Steam Art Customiser")
        self.resize(900, 650)
        self.steam = find_steam()
        self.accounts = list_accounts(self.steam) if self.steam else []

        self.account_box = QComboBox()
        self.account_box.setAccessibleName("Account")
        self.search = QLineEdit(placeholderText="Search games")
        self.search.setAccessibleName("Search games")
        self.missing = QCheckBox("Missing capsule art only")
        self.missing.setAccessibleName("Missing capsule art only")
        self.kind_box = QComboBox()
        self.kind_box.setAccessibleName("Show")
        for label, kind in (("All", "all"), ("Steam", "steam"), ("Not installed", "owned"),
                            ("Non-Steam", "shortcut")):
            self.kind_box.addItem(label, kind)
        self.count = QLabel()
        self.count.setAccessibleName("Game count")
        bar = QToolBar()
        for w in (self.account_box, self.search, self.missing, self.kind_box, self.count):
            bar.addWidget(w)
        key_action = QAction("API key…", self, triggered=self.ask_key)
        key_action.setToolTip(KEY_HINT)
        web_action = QAction("Steam Web API key…", self, triggered=self.ask_web_key)
        web_action.setToolTip(WEB_KEY_HINT)
        bulk_action = QAction("Bulk apply…", self, triggered=self.open_bulk)
        restart_action = QAction("Restart Steam", self, triggered=self.restart_steam)
        bar.addAction(key_action)
        bar.addAction(web_action)
        bar.addAction(bulk_action)
        bar.addAction(restart_action)
        self.client = self.http = None  # built on first use
        self.stores = {}
        self.pool = QThreadPool.globalInstance()
        self.owned_token = 0  # bumped on every reload so stale results are ignored
        self.owned_signals = _OwnedSignals()
        self.owned_signals.done.connect(self._owned_done)
        self.owned_signals.failed.connect(self._owned_failed)
        self.addToolBar(bar)

        self.model = GameModel()
        self.proxy = GameFilter()
        self.proxy.setSourceModel(self.model)
        self.view = QListView()
        self.view.setAccessibleName("Games")
        self.view.setViewMode(QListView.IconMode)
        self.view.setResizeMode(QListView.Adjust)
        self.view.setIconSize(ICON)
        self.view.setGridSize(GRID)
        self.view.setWordWrap(True)
        self.view.setUniformItemSizes(True)
        self.view.setLayoutMode(QListView.Batched)
        self.view.setBatchSize(50)
        self.view.setMovement(QListView.Static)
        self.view.setModel(self.proxy)
        self.view.doubleClicked.connect(lambda i: self.game_activated.emit(i.data(Qt.UserRole)))

        if not self.steam or not self.accounts:
            self.setCentralWidget(QLabel(NOT_FOUND if not self.steam else "No Steam accounts found."))
            self.centralWidget().setAlignment(Qt.AlignCenter)
            bar.setEnabled(False)
            return
        self.setCentralWidget(self.view)
        for a in self.accounts:
            self.account_box.addItem(a.name, a)
        self.account_box.currentIndexChanged.connect(self.reload)
        self.search.textChanged.connect(self._refilter)
        self.missing.toggled.connect(self._refilter)
        self.kind_box.currentIndexChanged.connect(self._refilter)
        self.game_activated.connect(self.open_browser)
        self.reload()

    def current_account(self):
        return self.account_box.currentData()

    def _refilter(self):
        self.proxy.set_filters(self.search.text(), self.missing.isChecked(), self.kind_box.currentData())
        self.count.setText(f"{self.proxy.rowCount()} games")

    def reload(self):
        acct = self.current_account()
        if not self.steam or not acct:
            return
        self.model.beginResetModel()
        self.model.steam, self.model.grid = self.steam, acct.grid_dir
        self.model.games = sorted(installed_games(self.steam) + read_shortcuts(acct.path),
                                  key=lambda g: g.name.lower())
        self.model.refresh_custom()
        self.model.endResetModel()
        self._refilter()
        self._fetch_owned(acct)

    def _fetch_owned(self, acct):
        """If the user saved a Web API key, list owned games in the background."""
        self.owned_token += 1
        key = secrets.get_key(name="steamwebapi")
        if key:
            self.http = self.http or httpx.Client(timeout=30)
            steamid64 = int(acct.id3) + STEAMID64_BASE
            self.pool.start(_OwnedTask(self.owned_signals, (self.owned_token, acct.id3), key, steamid64, self.http))

    def _owned_done(self, token, owned):
        if token != (self.owned_token, getattr(self.current_account(), "id3", None)):
            return  # the user switched account since this was requested
        have = {g.appid for g in self.model.games}
        extra = [g for g in owned if g.appid not in have]
        self.model.beginResetModel()
        self.model.games = sorted(self.model.games + extra, key=lambda g: g.name.lower())
        self.model.refresh_custom()
        self.model.endResetModel()
        self._refilter()

    def _owned_failed(self, token, exc):
        if token == (self.owned_token, getattr(self.current_account(), "id3", None)):
            self.statusBar().showMessage(str(exc) if isinstance(exc, webapi.WebAPIError)
                                         else "Couldn't list owned games.", 10000)

    def ask_web_key(self) -> bool:
        """Ask for the optional Steam Web API key (keychain only). Empty input removes it."""
        text, ok = QInputDialog.getText(self, "Steam Web API key", WEB_KEY_HINT, QLineEdit.Password)
        if not ok:
            return False
        try:
            if text.strip():
                secrets.set_key(text, name="steamwebapi")
            else:
                secrets.delete_key(name="steamwebapi")
        except ValueError:
            QMessageBox.warning(self, "Web API key", "That doesn't look like an API key")
            return False
        except secrets.KeychainUnavailable:
            QMessageBox.warning(self, "Web API key", "No OS keychain available, so the key can't be saved securely.")
            return False
        self.reload()  # shows or drops owned games right away
        return True

    def ask_key(self) -> bool:
        """Ask for the SteamGridDB key and save it in the OS keychain only. True if saved."""
        text, ok = QInputDialog.getText(self, "SteamGridDB API key", KEY_HINT, QLineEdit.Password)
        if not ok:
            return False
        try:
            secrets.set_key(text)
        except ValueError:
            QMessageBox.warning(self, "API key", "That doesn't look like an API key")
            return False
        except secrets.KeychainUnavailable:
            QMessageBox.warning(self, "API key", "No OS keychain available, so the key can't be saved securely.")
            return False
        self.client = None  # rebuilt with the new key
        return True

    def restart_steam(self):
        question = "Restart Steam now? Unsaved Steam state such as downloads will pause."
        if QMessageBox.question(self, "Restart Steam", question) != QMessageBox.Yes:
            return
        if not process.restart_steam():
            QMessageBox.warning(self, "Restart Steam", "Steam did not shut down in time.")

    def _client(self):
        if self.client is None:
            key = secrets.get_key()
            if key is None and self.ask_key():
                key = secrets.get_key()
            if key is None:
                return None
            cache = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
            self.client = sgdb.Client(key, Path(cache) / "cache")
            self.http = self.http or httpx.Client(timeout=30)
        return self.client

    def _art_setup(self):
        """What both art dialogs need: (client, backup store), or None if there's no SteamGridDB key."""
        client = self._client()
        if client is None:
            return None
        acct = self.current_account()
        appdata = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))
        return client, self.stores.setdefault(acct.id3, BackupStore(appdata / "backups" / acct.id3))

    def open_browser(self, game):
        from .art_browser import ArtBrowser  # lazy: keeps this window usable on its own

        setup = self._art_setup()
        if setup is None:
            return
        dialog = ArtBrowser(game, self.current_account().grid_dir, setup[0], self.http, setup[1],
                            process.steam_running, self)
        dialog.applied.connect(self.refresh_art)
        dialog.exec()

    def open_bulk(self):
        from .bulk_dialog import BulkDialog  # lazy: separate module, only needed here

        setup = self._art_setup()
        if setup is None:
            return
        dialog = BulkDialog(list(self.model.games), self.current_account().grid_dir, setup[0], self.http,
                            setup[1], process.steam_running, self)
        dialog.applied.connect(self.refresh_art)
        dialog.exec()

    def refresh_art(self):
        QPixmapCache.clear()
        self.model.beginResetModel()
        self.model.refresh_custom()
        self.model.endResetModel()
        self._refilter()
