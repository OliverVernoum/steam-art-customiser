"""Main window: account picker, search box and a grid of game capsules."""
import os
import subprocess
from pathlib import Path

import httpx
from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, QPoint, QRect, QRectF, QRunnable, QSettings,
                            QSize, QSortFilterProxyModel, QStandardPaths, Qt, QThreadPool, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QFontMetrics, QImage, QImageReader, QKeySequence, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap, QPixmapCache, QShortcut, QTextLayout,
                           QTextOption)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListView, QMainWindow, QMenu, QMessageBox, QProgressDialog, QPushButton,
                               QStackedWidget, QStyle, QStyledItemDelegate, QToolBar, QToolButton, QVBoxLayout,
                               QWidget)

from .. import __version__, bulk, secrets, sgdb, updates
from ..artnames import EXTS, LIBRARY_ARTS, Art, existing, filename, steam_default
from ..backup import BackupStore
from ..steam import process
from ..steam.library import installed_games
from ..steam import webapi
from ..steam.paths import STEAMID64_BASE, find_steam, list_accounts, looks_like_steam
from ..steam.shortcuts import read_shortcuts
from .settings_dialog import SettingsDialog

ICON = QSize(120, 180)
GRID = QSize(150, 250)  # tall enough for the icon plus two lines of name
THUMB_CACHE_KB = 100 * 1024  # Qt's default (10 MB) holds only ~100 capsules, so scrolling re-decoded them
STEAM_PATH_KEY = "steam_path"  # QSettings: the Steam folder the user picked with "Locate Steam folder…"
NO_ART_ROLE = Qt.UserRole + 1  # True once loading found no art for the game
CUSTOM_ROLE = Qt.UserRole + 2  # True if the game has custom capsule art
COVERAGE_ROLE = Qt.UserRole + 3  # "2/4" when some library art is missing, else None
_UNKNOWN = object()  # art path not resolved yet


class _ExportProgress(QObject):
    changed = Signal(int, int)  # done, total; emitted by the export worker


class _OwnedSignals(QObject):
    done = Signal(object, object)  # token, games
    failed = Signal(object, object)  # token, exception


class _RestartSignals(QObject):
    done = Signal(bool)  # True if Steam came back


class _RestartTask(QRunnable):
    """Restart Steam off the UI thread: waiting for it to exit can take 30 s."""

    def __init__(self, signals):
        super().__init__()
        self.signals = signals

    def run(self):
        try:
            ok = process.restart_steam()
        except OSError:  # e.g. xdg-open missing
            ok = False
        self.signals.done.emit(ok)


class _UpdateSignals(QObject):
    found = Signal(bool, object)  # manual, Update or None
    downloaded = Signal(object)  # path of the verified installer
    failed = Signal(bool, str)  # manual, fixed message
    progress = Signal(int, int)


class _UpdateTask(QRunnable):
    """Runs updates.check (-> found) or updates.download (-> downloaded) off the UI thread."""

    def __init__(self, signals, manual, fn, *args):
        super().__init__()
        self.signals, self.manual, self.fn, self.args = signals, manual, fn, args

    def run(self):
        try:
            result = self.fn(*self.args)
        except updates.UpdateError as exc:
            self.signals.failed.emit(self.manual, str(exc))
        except Exception:
            self.signals.failed.emit(self.manual, "The update check failed.")
        else:
            if self.fn is updates.download:
                self.signals.downloaded.emit(result)
            else:
                self.signals.found.emit(self.manual, result)


class _OwnedTask(QRunnable):
    """Fetch owned games off the UI thread; the signals object lives on the window."""

    def __init__(self, signals, token, key, steamid64, http, cache_dir, force=False):
        super().__init__()
        self.signals, self.token = signals, token
        self.args, self.kwargs = (key, steamid64, http, cache_dir), {"force": force}

    def run(self):
        try:
            games = webapi.owned_games_cached(*self.args, **self.kwargs)
        except Exception as exc:  # shown in the status bar, never raised in a thread
            self.signals.failed.emit(self.token, exc)
        else:
            self.signals.done.emit(self.token, games)


class _ThumbSignals(QObject):
    done = Signal(object, object, object, object, object, object)
    # token, row, appid (may exceed int32), path, QImage, missing art types


class _ThumbTask(QRunnable):
    """Find and decode one capsule, and see which art the game lacks, off the UI thread.

    QImage is safe here; QPixmap is not.
    """

    def __init__(self, signals, token, row, game, path, steam, grid):
        super().__init__()
        self.signals, self.token, self.row, self.game, self.appid = signals, token, row, game, game.appid
        self.path, self.steam, self.grid = path, steam, grid

    def run(self):
        path = self.path
        if path is _UNKNOWN:  # not custom art (refresh_custom records those), so Steam's own
            path = steam_default(self.steam, self.appid) if self.steam else None
        image = QImage()
        reader = QImageReader(str(path)) if path else None
        if reader and reader.size().isValid():
            reader.setScaledSize(reader.size().scaled(ICON, Qt.KeepAspectRatio))  # decode small, not 600x900
            image = reader.read()
        # Not for uninstalled games: Steam may simply not have cached their art yet.
        lacks = ([j.art for j in bulk.missing([self.game], self.grid, LIBRARY_ARTS, self.steam)]
                 if self.game.installed and self.grid else [])
        self.signals.done.emit(self.token, self.row, self.appid, path, image, lacks)


class GameModel(QAbstractListModel):
    def __init__(self, steam=None, grid=None, games=()):
        super().__init__()
        self.steam, self.grid, self.games = steam, grid, list(games)
        self.art_paths = {}  # appid -> art file; resolving it walks the disk, so do it once
        self.lacks = {}  # appid -> art types with neither custom nor Steam art (same rule as Fill missing art)
        self.no_art = set()  # appids whose art is missing or unreadable
        self.loading = set()  # appids with a thumbnail task in flight, so each is requested once
        self.token = 0  # bumped on reset: results for the old rows/account are dropped
        self.thumbs = _ThumbSignals()
        self.thumbs.done.connect(self._thumb_done)
        self.modelAboutToBeReset.connect(self._new_generation)
        self.refresh_custom()

    def _new_generation(self):
        self.token += 1
        self.loading.clear()

    def refresh_custom(self):
        """Which games have custom capsule art, and where. Lists grid/ once instead of six stats per game."""
        try:
            names = {os.path.normcase(n) for n in os.listdir(self.grid)} if self.grid else set()
        except OSError:
            names = set()
        self.custom = set()
        for g in self.games:
            if (any(os.path.normcase(filename(g.appid, Art.CAPSULE, ext)) in names for ext in EXTS)
                    and (found := existing(self.grid, g.appid, Art.CAPSULE))):  # skips links, as before
                self.custom.add(g.appid)
                self.art_paths[g.appid] = found[0]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.games)

    def has_custom(self, row: int) -> bool:
        return self.games[row].appid in self.custom

    def clear_art_cache(self):
        self.art_paths.clear()
        self.no_art.clear()
        self.lacks.clear()
        QPixmapCache.clear()
        self._new_generation()

    def _key(self, appid: int) -> str:
        return f"capsule:{self.grid}:{appid}"  # per account, since custom art differs

    def _pixmap(self, row: int) -> QPixmap | None:
        """The cached thumbnail, or None while it loads in the background (or if there is no art)."""
        appid = self.games[row].appid
        pix = QPixmap()
        if QPixmapCache.find(self._key(appid), pix):  # a repaint must not touch the disk
            return pix
        if appid not in self.no_art and appid not in self.loading:
            self.loading.add(appid)
            QThreadPool.globalInstance().start(_ThumbTask(
                self.thumbs, self.token, row, self.games[row], self.art_paths.get(appid, _UNKNOWN), self.steam,
                self.grid))
        return None

    def _thumb_done(self, token, row, appid, path, image, lacks):
        if token != self.token:
            return  # the library or account changed since this was requested
        self.loading.discard(appid)
        self.art_paths[appid] = path
        self.lacks[appid] = lacks
        if image.isNull():
            self.no_art.add(appid)
        else:
            QPixmapCache.insert(self._key(appid), QPixmap.fromImage(image))
        index = self.index(row)
        self.dataChanged.emit(index, index, [Qt.DecorationRole, NO_ART_ROLE, COVERAGE_ROLE, Qt.ToolTipRole])

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.DisplayRole:
            return self.games[index.row()].name
        if role == Qt.DecorationRole:
            return self._pixmap(index.row())
        game = self.games[index.row()]
        if role in (Qt.ToolTipRole, Qt.AccessibleDescriptionRole):
            text = ("Non-Steam shortcut" if game.kind == "shortcut" else
                    game.name if game.installed else "Owned, not installed")  # the tile may elide the name
            lacks = self.lacks.get(game.appid)
            return f"{text}\nMissing: {', '.join(a.name.title() for a in lacks)}" if lacks else text
        if role == COVERAGE_ROLE:
            lacks = self.lacks.get(game.appid)
            return f"{len(LIBRARY_ARTS) - len(lacks)}/{len(LIBRARY_ARTS)}" if lacks else None
        if role == Qt.UserRole:
            return game
        if role == NO_ART_ROLE:
            return game.appid in self.no_art
        if role == CUSTOM_ROLE:
            return game.appid in self.custom
        return None


def _two_lines(text: str, font: QFont, width: int) -> list[str]:
    """Wrap text to at most two lines of `width`, eliding the second."""
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    first = layout.createLine()
    first.setLineWidth(width)
    layout.endLayout()
    end = first.textStart() + first.textLength()
    rest = text[end:].strip()
    lines = [text[:end].strip()]
    if rest:
        lines.append(QFontMetrics(font).elidedText(rest, Qt.ElideRight, width))
    return lines


class GameDelegate(QStyledItemDelegate):
    """A tile: rounded cover (or a muted placeholder), hover/selection highlight, custom-art badge, 2-line name."""

    PAD, RADIUS = 8, 8

    def sizeHint(self, option, index):
        return GRID - QSize(6, 6)

    @staticmethod
    def _pill(p, font, text, top_right, fill, ink):
        small = QFont(font)
        small.setPointSizeF(small.pointSizeF() * 0.8)
        small.setBold(True)
        p.setFont(small)
        badge = p.fontMetrics().boundingRect(text).adjusted(-6, -2, 6, 2)
        badge.moveTopRight(top_right)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(badge), badge.height() / 2, badge.height() / 2)
        p.setPen(ink)
        p.drawText(badge, Qt.AlignCenter, text)
        p.setFont(font)

    def paint(self, p, option, index):
        pal, r = option.palette, option.rect
        selected = bool(option.state & QStyle.State_Selected)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if selected or option.state & QStyle.State_MouseOver:
            tint = QColor(pal.color(QPalette.Highlight))
            tint.setAlpha(70 if selected else 35)
            p.setPen(Qt.NoPen)
            p.setBrush(tint)
            p.drawRoundedRect(QRectF(r).adjusted(1, 1, -1, -1), self.RADIUS, self.RADIUS)
        cover = QRect(r.x() + (r.width() - ICON.width()) // 2, r.y() + self.PAD, ICON.width(), ICON.height())
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(cover), self.RADIUS, self.RADIUS)
        muted = QColor(pal.color(QPalette.Text))
        muted.setAlpha(30)  # a faint wash of the text colour works on light and dark themes
        p.fillPath(shape, muted)
        name = index.data(Qt.DisplayRole) or ""
        pix = index.data(Qt.DecorationRole)
        if isinstance(pix, QPixmap) and not pix.isNull():
            target = QRect(cover.topLeft(), pix.size())
            target.moveCenter(cover.center())
            p.setClipPath(shape)
            p.drawPixmap(target, pix)
            p.setClipping(False)
        elif index.data(NO_ART_ROLE):
            p.setPen(pal.color(QPalette.PlaceholderText))
            p.drawText(cover.adjusted(10, 10, -10, -30), Qt.AlignCenter | Qt.TextWordWrap, name)
            small = QFont(option.font)
            small.setPointSizeF(small.pointSizeF() * 0.85)
            p.setFont(small)
            p.drawText(cover.adjusted(0, 0, 0, -10), Qt.AlignHCenter | Qt.AlignBottom, "No art")
            p.setFont(option.font)
        if index.data(CUSTOM_ROLE):
            self._pill(p, option.font, "Custom", cover.topRight() + QPoint(-6, 6),
                       pal.color(QPalette.Highlight), pal.color(QPalette.HighlightedText))
        if coverage := index.data(COVERAGE_ROLE):  # only when something is missing
            self._pill(p, option.font, coverage, cover.bottomRight() + QPoint(-6, -24), QColor(0, 0, 0, 200), Qt.white)
        if selected:
            p.setPen(QPen(pal.color(QPalette.Highlight), 3))
            p.setBrush(Qt.NoBrush)
            p.drawPath(shape)
        p.setPen(pal.color(QPalette.Text))
        p.setFont(option.font)
        line_h = option.fontMetrics.height()
        text_rect = QRect(r.x() + 4, cover.bottom() + 6, r.width() - 8, line_h)
        for line in _two_lines(name, option.font, text_rect.width()):
            p.drawText(text_rect, Qt.AlignHCenter | Qt.AlignTop, line)
            text_rect.translate(0, line_h)
        p.restore()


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


QPixmapCache.setCacheLimit(THUMB_CACHE_KB)


class MainWindow(QMainWindow):
    game_activated = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Steam Art Customiser")
        self.resize(1100, 720)
        icon = self.style().standardIcon

        self.account_box = QComboBox()
        self.account_box.setAccessibleName("Account")
        self.search = QLineEdit(placeholderText="Search games")
        self.search.setMinimumWidth(180)
        self.search.setMaximumWidth(360)  # wider only pushes the actions to the far edge
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search games")
        self.search_timer = QTimer(self, singleShot=True, interval=150)  # filter once typing pauses
        self.search_timer.timeout.connect(self._refilter)
        self.missing = QCheckBox("Missing art")
        self.missing.setAccessibleName("Missing capsule art only")
        self.kind_box = QComboBox()
        self.kind_box.setAccessibleName("Show")
        for label, kind in (("All", "all"), ("Steam", "steam"), ("Not installed", "owned"),
                            ("Non-Steam", "shortcut")):
            self.kind_box.addItem(label, kind)
        self.count = QLabel()
        self.count.setAccessibleName("Game count")
        self.statusBar().addPermanentWidget(self.count)
        self.bar = bar = QToolBar("Main")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for w in (self.account_box, self.search, self.missing, self.kind_box):
            bar.addWidget(w)
        bar.addSeparator()
        bulk_action = QAction(icon(QStyle.SP_DialogApplyButton), "Bulk apply…", self, triggered=self.open_bulk)
        bulk_action.setToolTip("Find and apply art for many games at once")
        fill_action = QAction(icon(QStyle.SP_DialogApplyButton), "Fill missing art…", self,
                              triggered=self.open_fill_missing)
        fill_action.setToolTip("Find art for games that show none at all, then review before applying")
        self.restart_action = QAction(icon(QStyle.SP_BrowserReload), "Restart Steam", self,
                                      triggered=self.restart_steam)
        self.restart_action.setToolTip("Restart Steam so it shows the new art")
        settings = QAction(icon(QStyle.SP_FileDialogDetailedView), "Settings…", self, triggered=self.open_settings)
        settings.setToolTip("API keys: SteamGridDB (needed for art) and Steam Web API (optional)")
        self.refresh_action = QAction(icon(QStyle.SP_BrowserReload), "Refresh owned games", self,
                                      triggered=lambda: self.reload(force=True))
        self.refresh_action.setEnabled(False)  # needs a Steam Web API key
        revert_action = QAction(icon(QStyle.SP_DialogResetButton), "Revert all…", self, triggered=self.revert_all)
        revert_action.setToolTip("Restore the original art for every game the app changed")
        more = QToolButton(text="More", popupMode=QToolButton.InstantPopup)
        more.setAccessibleName("More actions")
        more.setMenu(QMenu(more))
        packs = more.menu().addMenu(icon(QStyle.SP_DirIcon), "Art packs")
        self.export_action = packs.addAction("Export art pack…", self.export_pack)
        self.import_action = packs.addAction("Import art pack…", self.import_pack)
        more.menu().addActions([self.refresh_action, revert_action])
        more.menu().addAction(icon(QStyle.SP_ArrowUp), "Check for updates…", lambda: self.check_updates(manual=True))
        bar.addAction(bulk_action)
        bar.addAction(fill_action)
        bar.addAction(self.restart_action)
        bar.addAction(settings)
        bar.addWidget(more)
        self.client = self.http = None  # built on first use
        self.stores = {}
        self.pool = QThreadPool.globalInstance()
        self.owned_token = 0  # bumped on every reload so stale results are ignored
        self.restart_signals = _RestartSignals()
        self.restart_signals.done.connect(self._restart_done)
        self.update_signals = _UpdateSignals()
        self.update_signals.found.connect(self._update_found)
        self.update_signals.downloaded.connect(self._update_downloaded)
        self.update_signals.failed.connect(self._update_failed)
        self.update_signals.progress.connect(lambda done, _total: self.update_progress.setValue(done))
        self.owned_signals = _OwnedSignals()
        self.owned_signals.done.connect(self._owned_done)
        self.owned_signals.failed.connect(self._owned_failed)
        self.export_progress = _ExportProgress()
        self.export_progress.changed.connect(self._export_progress)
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
        self.view.setItemDelegate(GameDelegate(self.view))
        self.view.setMouseTracking(True)  # hover highlight
        self.view.setUniformItemSizes(True)
        self.view.setLayoutMode(QListView.Batched)
        self.view.setBatchSize(50)
        self.view.setMovement(QListView.Static)
        self.view.setModel(self.proxy)
        self.view.doubleClicked.connect(lambda i: self.game_activated.emit(i.data(Qt.UserRole)))
        self.empty = QLabel("No games match your search")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setAccessibleName("No games")
        self.empty.setForegroundRole(QPalette.PlaceholderText)
        self.empty.setBackgroundRole(QPalette.Base)  # same backdrop as the grid it replaces
        self.empty.setAutoFillBackground(True)
        font = self.empty.font()
        font.setPointSizeF(font.pointSizeF() * 1.3)
        self.empty.setFont(font)
        self.nosteam_page = self._nosteam_page()
        self.stack = QStackedWidget()
        for page in (self.view, self.empty, self.nosteam_page):
            self.stack.addWidget(page)
        self.setCentralWidget(self.stack)

        self.account_box.currentIndexChanged.connect(lambda _i: self.reload())  # the index would land in force=
        self.search.textChanged.connect(self.search_timer.start)
        self.missing.toggled.connect(self._refilter)
        self.kind_box.currentIndexChanged.connect(self._refilter)
        self.game_activated.connect(self.open_browser)
        self.view.setFocusPolicy(Qt.StrongFocus)
        for key in ("Return", "Enter"):  # the view's own `activated` also fires on a single click in KDE
            QShortcut(QKeySequence(key), self.view, self._open_current, context=Qt.WidgetShortcut)
        QShortcut(QKeySequence.Find, self, lambda: (self.search.setFocus(), self.search.selectAll()))
        self.setTabOrder(self.account_box, self.search)
        self.setTabOrder(self.search, self.missing)
        self.setTabOrder(self.missing, self.kind_box)
        self.setTabOrder(self.kind_box, self.view)
        self._use_steam(find_steam(QSettings().value(STEAM_PATH_KEY) or None))

    def _nosteam_page(self) -> QWidget:
        page = QWidget()
        page.setAccessibleName("Steam not found")
        self.nosteam_title = QLabel(alignment=Qt.AlignCenter)
        font = self.nosteam_title.font()
        font.setPointSizeF(font.pointSizeF() * 1.6)
        font.setBold(True)
        self.nosteam_title.setFont(font)
        self.nosteam_text = QLabel(alignment=Qt.AlignCenter, wordWrap=True)
        self.nosteam_text.setFixedWidth(460)
        self.locate_button = QPushButton(self.style().standardIcon(QStyle.SP_DirOpenIcon), "Locate Steam folder…",
                                         clicked=self.locate_steam)
        layout = QVBoxLayout(page)
        layout.addStretch()
        layout.addWidget(self.nosteam_title)
        layout.addSpacing(6)
        row = QHBoxLayout()  # not addWidget(alignment=): that loses the wrapped label's height
        row.addStretch()
        row.addWidget(self.nosteam_text)
        row.addStretch()
        layout.addLayout(row)
        layout.addSpacing(12)
        layout.addWidget(self.locate_button, 0, Qt.AlignHCenter)
        layout.addStretch()
        return page

    def _use_steam(self, steam) -> bool:
        """Show the library for this Steam folder, or the not-found page. True if it has accounts."""
        self.steam = steam
        self.accounts = list_accounts(steam) if steam else []
        if not self.accounts:
            if steam:
                self.nosteam_title.setText("No Steam accounts found")
                self.nosteam_text.setText(f"Steam at {steam} has no signed-in accounts. Sign in to Steam once, "
                                          "or pick a different Steam folder.")
            else:
                self.nosteam_title.setText("Steam not found")
                self.nosteam_text.setText("Steam Art Customiser couldn't find your Steam folder. If Steam is "
                                          "installed somewhere unusual, show the app where it is.")
            self.stack.setCurrentWidget(self.nosteam_page)
            self.bar.setVisible(False)  # nothing in it works without a library
            return False
        self.bar.setVisible(True)
        self.account_box.blockSignals(True)  # one reload below, not one per added account
        self.account_box.clear()
        for a in self.accounts:
            self.account_box.addItem(a.name, a)
        self.account_box.blockSignals(False)
        self.stack.setCurrentWidget(self.view)
        self.reload()
        return True

    def locate_steam(self):
        folder = QFileDialog.getExistingDirectory(self, "Locate Steam folder")
        if not folder:
            return
        path = Path(folder)
        if not looks_like_steam(path):
            self._warn("Locate Steam folder", f"{path} doesn't look like a Steam folder: it has no "
                       "steamapps or userdata folder inside.")
            return
        QSettings().setValue(STEAM_PATH_KEY, str(path))
        self._use_steam(path.resolve())

    def _open_current(self):
        if (i := self.view.currentIndex()).isValid():
            self.game_activated.emit(i.data(Qt.UserRole))

    def current_account(self):
        return self.account_box.currentData()

    def _refilter(self):
        self.search_timer.stop()  # a pending debounce would only repeat this
        self.proxy.set_filters(self.search.text(), self.missing.isChecked(), self.kind_box.currentData())
        shown, total = self.proxy.rowCount(), self.model.rowCount()
        self.count.setText(f"{total} games" if shown == total else f"{shown} of {total} games")
        if self.stack.currentWidget() is not self.nosteam_page:
            self.empty.setText("No games match your search" if total else "No games found for this account")
            self.stack.setCurrentWidget(self.view if shown else self.empty)

    def reload(self, force=False):
        acct = self.current_account()
        if not self.steam or not acct:
            return
        self.statusBar().showMessage("Loading library…")
        self.statusBar().repaint()  # reading the library blocks the UI thread, so paint the message first
        self.model.clear_art_cache()  # art may have changed on disk since last time
        self.model.beginResetModel()
        self.model.steam, self.model.grid = self.steam, acct.grid_dir
        self.model.games = sorted(installed_games(self.steam) + read_shortcuts(acct.path),
                                  key=lambda g: g.name.lower())
        self.model.refresh_custom()
        self.model.endResetModel()
        self._refilter()
        self.statusBar().showMessage(f"Loaded {self.model.rowCount()} games", 5000)
        self._fetch_owned(acct, force)

    def _fetch_owned(self, acct, force=False):
        """If the user saved a Web API key, list owned games in the background."""
        self.owned_token += 1
        key = secrets.get_key(name="steamwebapi")
        self.refresh_action.setEnabled(bool(key))
        if key:
            self.http = self.http or httpx.Client(timeout=30)
            steamid64 = int(acct.id3) + STEAMID64_BASE
            cache_dir = self._appdata() / "cache" / "owned"
            self.pool.start(_OwnedTask(self.owned_signals, (self.owned_token, acct.id3), key, steamid64,
                                       self.http, cache_dir, force))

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

    def open_settings(self):
        """One window for both API keys; the keys go to the OS keychain only."""
        acct = self.current_account()
        dlg = SettingsDialog(self, cache_dir=self._appdata() / "cache",
                             steamid64=int(acct.id3) + STEAMID64_BASE if acct else None, http=self.http)
        dlg.keys_changed.connect(self._keys_changed)
        dlg.exec()
        dlg.deleteLater()

    def _keys_changed(self):
        self.client = None  # rebuilt with the new key on next use
        if self.current_account():
            self.reload()  # shows or drops owned games right away

    def check_updates(self, manual=False):
        """Ask GitHub for a newer release in the background (every start; one small request)."""
        if not manual and os.environ.get("STEAMART_NO_UPDATE_CHECK"):
            return
        self.http = self.http or httpx.Client(timeout=30)
        self.pool.start(_UpdateTask(self.update_signals, manual, updates.check, self.http))

    def _update_found(self, manual, update):
        if update is None:
            if manual:
                QMessageBox.information(self, "Updates", f"You have the latest version ({__version__}).")
            return
        if not manual and QSettings().value("updates/skip") == update.version:
            return
        can_install = bool(update.asset_url and update.sha256) and updates.installed_windows_copy()
        box = QMessageBox(QMessageBox.Information, "Update available",
                          f"Steam Art Customiser {update.version} is available (you have {__version__}).", parent=self)
        box.setTextFormat(Qt.PlainText)
        box.setInformativeText("Update now downloads and runs the installer, then closes this app." if can_install
                               else "Download opens the release page in your browser.")
        go = box.addButton("Update now" if can_install else "Download…", QMessageBox.AcceptRole)
        skip = box.addButton("Skip this version", QMessageBox.RejectRole)
        box.addButton("Later", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        if clicked is skip:
            QSettings().setValue("updates/skip", update.version)
        elif clicked is go and can_install:
            self._install_update(update)
        elif clicked is go:
            QDesktopServices.openUrl(QUrl(update.page))

    def _install_update(self, update):
        self.update_progress = QProgressDialog("Downloading the update…", None, 0, update.asset_size, self)
        self.update_progress.setWindowTitle("Updating")
        self.update_progress.setMinimumDuration(0)
        dest = Path(QStandardPaths.writableLocation(QStandardPaths.TempLocation)) / "steamart-update"
        self.pool.start(_UpdateTask(self.update_signals, True, updates.download, update, self.http, dest,
                                    self.update_signals.progress.emit))

    def _update_downloaded(self, path):
        self.update_progress.close()
        subprocess.Popen([str(path)])  # the verified Setup.exe; it replaces this copy once the app has closed
        QApplication.quit()

    def _update_failed(self, manual, message):
        if getattr(self, "update_progress", None):
            self.update_progress.close()
        if manual:
            self._warn("Updates", message)
        else:
            self.statusBar().showMessage(message, 15000)  # automatic checks must not fail silently

    def restart_steam(self):
        question = "Restart Steam now? Unsaved Steam state such as downloads will pause."
        if QMessageBox.question(self, "Restart Steam", question) != QMessageBox.Yes:
            return
        self.restart_action.setEnabled(False)  # one restart at a time
        self.statusBar().showMessage("Restarting Steam…")
        self.pool.start(_RestartTask(self.restart_signals))

    def _restart_done(self, ok: bool):
        self.restart_action.setEnabled(True)
        if ok:
            self.statusBar().showMessage("Steam restarted", 10000)
        else:
            self.statusBar().clearMessage()
            self._warn("Restart Steam", "Steam did not shut down in time.")

    def _warn(self, title: str, text: str):
        """Warning box whose text is shown literally: it may hold file or network text that looks like HTML."""
        box = QMessageBox(QMessageBox.Warning, title, text, QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.exec()

    def _client(self):
        if self.client is None:
            key = secrets.get_key()
            if key is None:
                self.open_settings()
                key = secrets.get_key()
            if key is None:
                return None
            self.client = sgdb.Client(key, self._appdata() / "cache")
            self.http = self.http or httpx.Client(timeout=30)
        return self.client

    def _appdata(self) -> Path:
        return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))

    def _store(self) -> BackupStore:
        """The backup store for the current account; needs no API key."""
        acct = self.current_account()
        return self.stores.setdefault(acct.id3, BackupStore(self._appdata() / "backups" / acct.id3))

    def _art_setup(self):
        """What both art dialogs need: (client, backup store), or None if there's no SteamGridDB key."""
        client = self._client()
        if client is None:
            return None
        return client, self._store()

    def open_browser(self, game):
        from .art_browser import ArtBrowser  # lazy: keeps this window usable on its own

        setup = self._art_setup()
        if setup is None:
            return
        dialog = ArtBrowser(game, self.current_account().grid_dir, setup[0], self.http, setup[1],
                            process.steam_running, self, steam=self.steam)
        dialog.applied.connect(self.refresh_art)
        dialog.exec()
        dialog.deleteLater()  # parented to this window, so it would otherwise live until exit

    def open_fill_missing(self):
        self.open_bulk(only_missing=True)

    def open_bulk(self, only_missing=False):
        from .bulk_dialog import BulkDialog  # lazy: separate module, only needed here

        setup = self._art_setup()
        if setup is None:
            return
        dialog = BulkDialog(list(self.model.games), self.current_account().grid_dir, setup[0], self.http,
                            setup[1], process.steam_running, self, steam=self.steam, only_missing=only_missing)
        dialog.applied.connect(self.refresh_art)
        dialog.exec()
        dialog.deleteLater()  # parented to this window, so it would otherwise live until exit

    def export_pack(self):
        from .. import artpack  # lazy, like the dialogs
        from .art_browser import _Task

        path, _ = QFileDialog.getSaveFileName(self, "Export art pack", "steamart-pack.zip", "Art pack (*.zip)")
        if not path:
            return
        path = Path(path).with_suffix(".zip")  # the pack is always a zip
        grid, games = self.current_account().grid_dir, list(self.model.games)
        self._export_box = QProgressDialog("Exporting art pack…", None, 0, 0, self)  # no cancel button
        self._export_box.setWindowModality(Qt.WindowModal)
        self._export_box.setMinimumDuration(0)
        task = _Task(lambda: artpack.export_pack(path, grid, games, self.export_progress.changed.emit), 0, "export")
        task.signals.done.connect(self._export_done)  # bound methods, so Qt delivers them on the UI thread
        task.signals.failed.connect(self._export_failed)
        self.pool.start(task)

    def _export_progress(self, done, total):
        self._export_box.setMaximum(total)
        self._export_box.setValue(done)

    def _export_done(self, _token, _kind, count):
        self._export_box.close()
        self.statusBar().showMessage(f"Exported {count} images", 10000)

    def _export_failed(self, _token, _kind, exc):
        from .art_browser import warn

        self._export_box.close()
        warn(self, "Export art pack", str(exc))

    def import_pack(self):
        from .artpack_dialog import ArtPackDialog  # lazy: separate module, only needed here

        path, _ = QFileDialog.getOpenFileName(self, "Import art pack", "", "Art pack (*.zip)")
        if not path:
            return
        dialog = ArtPackDialog(Path(path), self.current_account().grid_dir, self._store(), list(self.model.games),
                               process.steam_running, self)
        dialog.applied.connect(self.refresh_art)
        dialog.exec()
        dialog.deleteLater()  # parented to this window, so it would otherwise live until exit

    def revert_all(self):
        store = self._store()
        count = len(store.games())
        if not count:
            QMessageBox.information(self, "Revert all",
                                    "Nothing to revert — the app hasn't changed any art for this account.")
            return
        text = (f"Restore the original art for {count} games? Art the app applied will be removed "
                "and your previous files put back.")
        if process.steam_running():
            text += " Steam is running and may need a restart to show the change."
        if QMessageBox.question(self, "Revert all", text, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            store.revert_all(self.current_account().grid_dir)
        except OSError as exc:
            self._warn("Revert all", f"Couldn't restore all the art: {exc}")  # includes BackupError
            self.refresh_art()  # some games may have been restored before the error
            return
        self.statusBar().showMessage(f"Reverted {count} games", 10000)
        self.refresh_art()

    def refresh_art(self):
        self.model.clear_art_cache()
        self.model.beginResetModel()
        self.model.refresh_custom()
        self.model.endResetModel()
        self._refilter()
