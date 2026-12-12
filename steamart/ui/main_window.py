"""Main window: account picker, search box and a grid of game capsules."""
from PySide6.QtCore import QAbstractListModel, QModelIndex, QSize, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QPixmap, QPixmapCache
from PySide6.QtWidgets import (QCheckBox, QComboBox, QLabel, QLineEdit, QListView,
                               QMainWindow, QToolBar, QWidget)

from ..artnames import Art, existing, steam_default
from ..steam.library import installed_games
from ..steam.paths import find_steam, list_accounts

ICON = QSize(120, 180)
NOT_FOUND = "Steam not found. Install Steam or set STEAMART_STEAM_PATH."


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
        if role == Qt.UserRole:
            return self.games[index.row()]
        return None


class GameFilter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.text = ""
        self.missing_only = False

    def set_filters(self, text: str, missing_only: bool):
        begin = getattr(self, "beginFilterChange", None)
        if begin:  # Qt 6.9+
            begin()
            self.text, self.missing_only = text.strip().lower(), missing_only
            self.endFilterChange()
        else:
            self.text, self.missing_only = text.strip().lower(), missing_only
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        if self.text and self.text not in model.games[row].name.lower():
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
        self.count = QLabel()
        self.count.setAccessibleName("Game count")
        bar = QToolBar()
        for w in (self.account_box, self.search, self.missing, self.count):
            bar.addWidget(w)
        self.addToolBar(bar)

        self.model = GameModel()
        self.proxy = GameFilter()
        self.proxy.setSourceModel(self.model)
        self.view = QListView()
        self.view.setAccessibleName("Games")
        self.view.setViewMode(QListView.IconMode)
        self.view.setResizeMode(QListView.Adjust)
        self.view.setIconSize(ICON)
        self.view.setGridSize(QSize(150, 230))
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
        self.reload()

    def current_account(self):
        return self.account_box.currentData()

    def _refilter(self):
        self.proxy.set_filters(self.search.text(), self.missing.isChecked())
        self.count.setText(f"{self.proxy.rowCount()} games")

    def reload(self):
        acct = self.current_account()
        if not self.steam or not acct:
            return
        self.model.beginResetModel()
        self.model.steam, self.model.grid = self.steam, acct.grid_dir
        self.model.games = installed_games(self.steam)
        self.model.refresh_custom()
        self.model.endResetModel()
        self._refilter()
