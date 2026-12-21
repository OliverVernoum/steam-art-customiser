"""Browse SteamGridDB artwork for one game, preview it, and apply or revert it.

Every network call runs in a worker thread (QThreadPool) so the window never freezes.
Results come back through Qt signals, which are delivered on the UI thread.
"""
import functools
import html
import time
from datetime import date
from pathlib import Path
from typing import Callable

import httpx
from PySide6.QtCore import (QBuffer, QByteArray, QObject, QRunnable, QSettings, QSize, Qt, QThreadPool, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QFrame, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from steamart import apply, bulk, presets, sgdb
from steamart.artnames import LIBRARY_ARTS, Art, existing, steam_default
from steamart.backup import BackupStore
from steamart.steam.library import Game
from steamart.ui import steam_preview
from steamart.ui.theme import primary

TABS = [("Capsule", Art.CAPSULE, sgdb.GRID_STYLES, sgdb.GRID_DIMENSIONS),
        ("Wide", Art.WIDE, sgdb.GRID_STYLES, sgdb.GRID_DIMENSIONS),
        ("Hero", Art.HERO, sgdb.HERO_STYLES, sgdb.HERO_DIMENSIONS),
        ("Logo", Art.LOGO, sgdb.LOGO_STYLES, ()),
        ("Icon", Art.ICON, sgdb.ICON_STYLES, ())]
# Mimes per art type come from bulk.py: SteamGridDB rejects (400) a mime its endpoint doesn't list (logos: no JPEG).
# Thumbnails show the first frame only. Animated art's thumbnail is a .webm video: with "Animate tiles" on, only the
# tiles in view download it (once, cached) and at most MAX_PLAYING of them play; otherwise the tile is text only.
PREVIEW = 220  # preview pane size; thumbnails are decoded no bigger than this
ANIMATED_TEXT = "▶ Animated"  # animated tile label; the clip plays in the tile (if enabled) and the preview pane
VIDEO_LOADING_TEXT = "Loading preview…"
VIDEO_TIMEOUT_MS = 15000  # no frame by then: give up and say so
VIDEO_FAILED_TEXT = "Animated — preview unavailable"
NO_PREVIEW_TEXT = "No preview"
BANNER_KEY = "browser/first_load_banner_dismissed"
ANIMATE_KEY = "browser/animate_tiles"
ANIMATE_TIP = ("Play animated artwork in the result tiles. Each animated tile in view downloads a ~2 MB preview "
               "once (then it's cached).")
MAX_PLAYING = 6  # grid videos decoding at once; the other animated tiles in view show a still frame
TILE_FPS = 15  # tile icon updates per second per tile: smooth enough, and keeps the UI thread free
BANNER_TEXT = ("First load downloads previews from SteamGridDB — this can take a few seconds. "
               "After that they're cached and load instantly.")


class _Signals(QObject):
    done = Signal(object, str, object)  # token, kind, result
    failed = Signal(object, str, object)  # token, kind, exception


class _Task(QRunnable):
    """Run fn() off the UI thread and report the result or the exception."""

    def __init__(self, fn, token, kind, current=lambda: True):
        super().__init__()
        self.fn, self.token, self.kind, self.current = fn, token, kind, current
        self.signals = _Signals()  # owned by the task, so it outlives the dialog safely

    def run(self):
        if not self.current():  # skip work for a page the user already left
            return
        try:
            result = self.fn()
        except Exception as exc:  # shown to the user, never raised in a thread
            outcome = (self.signals.failed, exc)
        else:
            outcome = (self.signals.done, result)
        try:
            outcome[0].emit(self.token, self.kind, outcome[1])
        except RuntimeError:  # the window was closed while we worked: nobody to tell
            pass


def _box(parent, icon, title, text, buttons):
    box = QMessageBox(icon, title, text, buttons, parent)
    box.setTextFormat(Qt.PlainText)  # game names and errors come from the network or disk: never render them as HTML
    return box


def ask(parent, title, text) -> bool:
    """Yes/No question shown as plain text."""
    return _box(parent, QMessageBox.Question, title, text, QMessageBox.Yes | QMessageBox.No).exec() == QMessageBox.Yes


def warn(parent, title, text):
    """Warning shown as plain text."""
    _box(parent, QMessageBox.Warning, title, text, QMessageBox.Ok).exec()


def _settings() -> QSettings:
    return QSettings("steamart", "steamart")


def _placeholder(size=150) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(QColor("#1e2638"))
    return pix


def _decode(data: bytes, box=PREVIEW) -> QImage:
    """First frame of an image, shrunk to fit box. Runs in a worker: QImage is safe off the UI thread, QPixmap isn't."""
    buf = QBuffer()
    buf.setData(QByteArray(data))
    reader = QImageReader(buf)
    size = reader.size()
    if size.isValid() and (size.width() > box or size.height() > box):
        reader.setScaledSize(size.scaled(box, box, Qt.KeepAspectRatio))
    return reader.read()  # animated WebP/APNG: frame 0 only


@functools.cache
def _media():
    """(QMediaPlayer, QVideoSink), or None when video can't play here. Imported late so the app starts without it.

    QtMultimedia can import fine yet have no working backend (seen on Windows 11): such a player never reports an
    error, so previews would sit on "Loading…" forever. Checked once per run.
    """
    try:
        from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
    except ImportError:
        return None
    probe = QMediaPlayer()
    ok = probe.isAvailable()
    probe.deleteLater()
    return (QMediaPlayer, QVideoSink) if ok else None


def _year(stamp) -> str:
    try:
        return f" ({date.fromtimestamp(stamp).year})"
    except (TypeError, OSError, OverflowError, ValueError):  # missing or odd dates; Windows rejects negative ones
        return ""


def describe(exc: Exception) -> str:
    """Friendly text for an error."""
    if isinstance(exc, sgdb.InvalidKeyError):
        return "Your SteamGridDB API key was rejected. Set a new one with the API key button."
    if isinstance(exc, sgdb.OfflineError):
        return "Can't reach SteamGridDB — check your connection."
    if isinstance(exc, httpx.HTTPError):
        return f"Download failed: {exc}"
    return str(exc) or exc.__class__.__name__


class _Filters(QWidget):
    """Filter controls for one tab."""

    def __init__(self, name, art, styles, dimensions, preset_list):
        super().__init__()
        self.art, self.presets = art, preset_list
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.preset = self._combo(f"{name} preset", ["Custom", *(p.name for p in preset_list)], row, "Preset")
        self.style = self._combo(f"{name} style", ["Any", *styles], row, "Style")
        self.dims = self._combo(f"{name} dimensions", ["Default", *dimensions], row, "Size") if dimensions else None
        self.kind = self._combo(f"{name} type", ["Static", "Animated", "Both"], row, "Type")
        self.nsfw = QCheckBox("Allow NSFW")
        self.humor = QCheckBox("Allow humor")
        self.humor.setChecked(True)
        for box in (self.nsfw, self.humor):
            box.setAccessibleName(f"{name}: {box.text()}")
            row.addWidget(box)
        row.addStretch()

    @staticmethod
    def _combo(name, items, row, label):
        combo = QComboBox()
        combo.addItems(items)
        combo.setAccessibleName(name)
        row.addWidget(QLabel(label))
        row.addWidget(combo)
        return combo

    def _controls(self):
        return [w for w in (self.style, self.dims, self.kind, self.nsfw, self.humor) if w]

    def changed(self, slot):
        for w in self._controls():
            signal = w.currentIndexChanged if isinstance(w, QComboBox) else w.toggled
            signal.connect(slot)
            signal.connect(self._to_custom)  # a hand change leaves the preset
        self.preset.currentIndexChanged.connect(lambda i: self._apply_preset(i) or slot())

    def _to_custom(self, *_):
        self.preset.blockSignals(True)
        self.preset.setCurrentIndex(0)
        self.preset.blockSignals(False)

    def _apply_preset(self, index):
        if index == 0:
            return
        p = self.presets[index - 1]
        controls = self._controls()
        for w in controls:
            w.blockSignals(True)  # no reload or flip to Custom per control: the caller reloads once
        self.style.setCurrentIndex(max(0, self.style.findText(p.styles.get(self.art, ""))))
        if self.dims:
            self.dims.setCurrentIndex(max(0, self.dims.findText(p.dimensions.get(self.art, ""))))
        self.kind.setCurrentIndex(presets.KINDS.index(p.types))
        self.nsfw.setChecked(p.nsfw)
        self.humor.setChecked(p.humor)
        for w in controls:
            w.blockSignals(False)

    def query(self) -> dict:
        pick = lambda c: () if c is None or c.currentIndex() == 0 else (c.currentText(),)  # noqa: E731
        kind = self.kind.currentText().lower()
        # "any" = include NSFW too; SteamGridDB's "true" would mean NSFW *only*
        mimes = (bulk.DEFAULT_MIMES if kind == "static" else bulk.ANIMATED_MIMES)[self.art]
        return dict(styles=pick(self.style), dimensions=pick(self.dims), mimes=mimes,
                    types=sgdb.TYPES if kind == "both" else (kind,),
                    nsfw="any" if self.nsfw.isChecked() else "false",
                    humor="any" if self.humor.isChecked() else "false")


class ArtBrowser(QDialog):
    applied = Signal()  # after any successful apply or revert, so the main window can reload thumbnails

    def __init__(self, game: Game, grid: Path, client: sgdb.Client, http: httpx.Client, store: BackupStore,
                 steam_running: Callable[[], bool], parent=None, presets_path=None, steam=None):
        super().__init__(parent)
        self.steam = steam  # Steam folder, for its own art in the "See it in Steam" mock-up
        self.presets = presets.load(presets_path or presets.default_path())
        self.game, self.grid, self.client, self.http = game, grid, client, http
        self.store, self.steam_running = store, steam_running
        self.pool = QThreadPool.globalInstance()
        # Own pool for thumbnails so ~50 downloads never queue ahead of search/assets/apply tasks.
        self.thumb_pool = QThreadPool(self)  # parented so it goes away with the dialog
        self.thumb_pool.setMaxThreadCount(6)
        self.page = 0
        self._token = 0  # bumped on every load; results from older loads are ignored
        self._pix: dict[int, QPixmap] = {}
        self._applying = False  # Apply stays disabled until the running apply reports back
        self._closed = False  # results that arrive after the window closed are ignored
        self._player = None  # created on the first animated preview
        self._video_token = 0  # bumped whenever the preview video stops; older downloads are ignored
        self._video_playing = False
        # Grid tile videos, all for the current page and _tile_token (bumped to drop them):
        self._tile_token = 0
        self._anim: dict[int, QListWidgetItem] = {}  # animated tiles of this page, in list order
        self._tile_files: dict[int, Path | None] = {}  # downloaded clip; None while downloading or if it failed
        self._tile_players: dict[int, tuple] = {}  # asset id -> (QMediaPlayer, QVideoSink)
        self._posters: set[int] = set()  # tiles whose icon already shows a video frame
        self._frame_at: dict[int, float] = {}  # last icon update per tile, for the TILE_FPS throttle
        self._sync_timer = QTimer(self, singleShot=True, interval=100, timeout=self._sync_tiles)  # debounce
        self.art = TABS[0][1]
        self.setWindowTitle(f"Artwork — {game.name}")
        self.resize(900, 650)
        self._build()
        self._refresh_revert()
        if game.kind == "shortcut":
            self._status("Searching SteamGridDB…")
            self._run(lambda: self.client.search(game.name), self._token, "search")
        else:
            self._load()

    # --- layout ---
    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 16)
        self.banner = self._make_banner()
        layout.addWidget(self.banner)
        self.match = QComboBox()
        self.match.setAccessibleName("SteamGridDB match")
        self.match.currentIndexChanged.connect(lambda _: self._load(reset=True))
        if self.game.kind == "shortcut":
            row = QHBoxLayout()
            row.addWidget(QLabel("Match"))
            row.addWidget(self.match, 1)
            layout.addLayout(row)

        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Artwork type")
        self.filters = []
        for name, art, styles, dims in TABS:
            f = _Filters(name, art, styles, dims, self.presets)
            if art in sgdb.DEFAULT_DIMENSIONS:
                f.dims.setToolTip("Default uses the standard sizes for this art type")
            f.changed(lambda *_: self._load(reset=True))
            self.filters.append(f)
            self.tabs.addTab(f, name)
        self.tabs.currentChanged.connect(lambda _: self._load(reset=True))
        self.animate = QCheckBox("Animate tiles")
        self.animate.setToolTip(ANIMATE_TIP)
        self.animate.setAccessibleName("Animate tiles")
        self.animate.setChecked(_settings().value(ANIMATE_KEY, True, type=bool))
        self.animate.toggled.connect(self._toggle_animate)
        self.tabs.setCornerWidget(self.animate)  # one switch for every tab, beside the tab names
        layout.addWidget(self.tabs)

        self.results = QListWidget()
        self.results.setViewMode(QListWidget.IconMode)
        self.results.setResizeMode(QListWidget.Adjust)
        self.results.setMovement(QListWidget.Static)
        self.results.setIconSize(QSize(150, 150))
        self.results.setSpacing(6)
        self.results.setWordWrap(True)
        self.results.setAccessibleName("Artwork results")
        self.results.currentItemChanged.connect(self._select)
        self.results.verticalScrollBar().valueChanged.connect(lambda _: self._sync_timer.start())
        layout.addWidget(self.results, 1)

        pager = QHBoxLayout()
        self.prev = QPushButton("Prev")
        self.next = QPushButton("Next")
        self.prev.setAccessibleName("Previous page")
        self.next.setAccessibleName("Next page")
        self.page_label = QLabel("Page 1")
        self.prev.clicked.connect(lambda: self._go(-1))
        self.next.clicked.connect(lambda: self._go(1))
        for w in (self.prev, self.page_label, self.next):
            pager.addWidget(w)
        pager.addStretch()
        layout.addLayout(pager)

        preview = QHBoxLayout()
        self.preview = QLabel("Select artwork to preview it")
        self.preview.setAccessibleName("Preview")
        self.preview.setFixedSize(PREVIEW, PREVIEW)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("border: 1px solid #2e3a52; border-radius: 6px;")
        info = QVBoxLayout()
        self.details = QLabel("")
        self.details.setTextFormat(Qt.PlainText)  # author/style come from SteamGridDB users: show them literally
        self.details.setAccessibleName("Artwork details")
        self.link = QLabel("")
        self.link.setTextFormat(Qt.RichText)  # only ever holds our own link, built in _select
        self.link.setOpenExternalLinks(True)  # SteamGridDB requires attribution
        self.link.setAccessibleName("View on SteamGridDB link")
        info.addWidget(self.details)
        info.addWidget(self.link)
        info.addStretch()
        preview.addWidget(self.preview)
        preview.addLayout(info, 1)
        layout.addLayout(preview)

        buttons = QHBoxLayout()
        self.apply_btn = primary(QPushButton("Apply to Steam"))
        self.apply_btn.setAccessibleName("Apply selected artwork")
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._apply)
        self.mock_btn = QPushButton("See it in Steam")
        self.mock_btn.setAccessibleName("Preview the selected artwork on a mock Steam library page")
        self.mock_btn.setToolTip("Preview the selected artwork beside this game's other art. Nothing is changed.")
        self.mock_btn.clicked.connect(self._mock)
        self.revert_btn = QPushButton("Revert this game")
        self.revert_btn.setAccessibleName("Revert this game to its original artwork")
        self.revert_btn.clicked.connect(self._revert)
        self.status = QLabel("")
        self.status.setTextFormat(Qt.PlainText)  # error text can quote server data
        self.status.setAccessibleName("Status")
        self.status.setWordWrap(True)
        buttons.addWidget(self.apply_btn)
        buttons.addWidget(self.mock_btn)
        buttons.addWidget(self.revert_btn)
        buttons.addSpacing(8)
        buttons.addWidget(self.status, 1)
        layout.addLayout(buttons)

    def _make_banner(self) -> QFrame:
        """Info bar shown until dismissed, but only while no thumbnail has been downloaded yet."""
        banner = QFrame()
        banner.setObjectName("banner")
        row = QHBoxLayout(banner)
        text = QLabel(BANNER_TEXT)
        text.setWordWrap(True)
        close = QPushButton("Got it")
        close.setAccessibleName("Dismiss info")
        close.clicked.connect(self._dismiss_banner)
        row.addWidget(text, 1)
        row.addWidget(close)
        cache = Path(getattr(self.client, "_dir", "")) / "thumbs"
        first_time = not (cache.is_dir() and any(cache.iterdir()))
        banner.setVisible(first_time and not _settings().value(BANNER_KEY, False, type=bool))
        return banner

    def _dismiss_banner(self):
        _settings().setValue(BANNER_KEY, True)
        self.banner.hide()

    # --- threading ---
    def _run(self, fn, token, kind, current=lambda: True, pool=None):
        task = _Task(fn, token, kind, current)
        task.signals.done.connect(self._on_done)
        task.signals.failed.connect(self._on_failed)
        (pool or self.pool).start(task)

    def _status(self, text):
        self.status.setText(text)

    # --- loading a page ---
    def _go(self, step):
        self.page = max(0, self.page + step)
        self._load()

    def _load(self, reset=False):
        if reset:
            self.page = 0
        if self.game.kind == "shortcut" and self.match.currentData() is None:
            return  # still waiting for the search
        self._token += 1
        token = self._token
        self._stop_video()
        self._stop_tiles()
        self._anim.clear()
        self.thumb_pool.clear()  # drop queued thumbnails of the old page
        index = self.tabs.currentIndex()
        art = TABS[index][1]
        query = self.filters[index].query()
        ids = {"game_id": self.match.currentData()} if self.game.kind == "shortcut" else {"steam_appid": self.game.appid}
        self.results.clear()
        self._pix.clear()
        self.apply_btn.setEnabled(False)
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.page_label.setText(f"Page {self.page + 1}")
        self._status("Loading artwork…")
        page = self.page
        self._run(lambda: (art, *self.client.assets_page(art, **ids, **query, page=page)), token, "assets",
                  lambda: token == self._token)

    def _on_done(self, token, kind, result):
        if self._closed:  # no popups after close, but the main window still needs to show applied art
            if kind == "apply":
                self.applied.emit()
            return
        if kind == "search":
            return self._on_search(result)
        if kind == "apply":
            return self._on_applied(result)
        if kind == "mock":
            self._mock_finished("")
            return steam_preview.show(self, self.game.name, *result)
        if kind == "video":
            return self._play(result) if token == self._video_token else None
        if kind == "tile":
            return self._tile_downloaded(*result) if token == self._tile_token else None
        if token != self._token:
            return  # stale: the user changed filters or page since this was requested
        if kind == "assets":
            self._show_assets(*result)
        elif kind == "thumb":
            self._set_thumb(*result)

    def _on_failed(self, token, kind, exc):
        if self._closed:
            return
        if kind == "apply":
            return self._apply_failed(exc)
        if kind == "mock":
            return self._mock_finished(describe(exc))
        if kind == "video":
            return self._video_failed() if token == self._video_token else None
        if kind == "thumb" or token != self._token:
            return  # a bad thumbnail just keeps its placeholder
        self.prev.setEnabled(self.page > 0)
        self._status(describe(exc))

    def _on_search(self, games):
        self.match.blockSignals(True)
        try:  # finally: a bad entry must never leave the combo box deaf to the user
            for g in games if isinstance(games, list) else []:
                if isinstance(g, dict) and isinstance(g.get("id"), int):
                    self.match.addItem(f"{g.get('name', '?')}{_year(g.get('release_date'))}", g["id"])
        finally:
            self.match.blockSignals(False)
        if self.match.count():
            self._load(reset=True)
        else:
            self._status("No artwork matches these filters.")

    def _show_assets(self, art, assets, raw_count):
        self.art = art
        self.prev.setEnabled(self.page > 0)
        self.next.setEnabled(raw_count >= sgdb.PAGE_SIZE)  # raw count: filtered-out entries still fill a page
        if not assets:
            self._status("No artwork matches these filters.")
            return
        self._status(f"{len(assets)} artworks — click one to preview it")
        placeholder = QIcon(_placeholder())
        for asset in assets:
            video = sgdb.is_video(asset["thumb"])
            item = QListWidgetItem(placeholder, ANIMATED_TEXT if video else "Loading…")
            item.setData(Qt.UserRole, asset)
            self.results.addItem(item)
            if video:
                self._anim[asset["id"]] = item
            else:
                self._run(lambda a=asset: self._fetch_thumb(a), self._token, "thumb",
                          lambda t=self._token: t == self._token,
                          self.thumb_pool)  # list order = visible order, and the pool starts tasks FIFO
        self._sync_timer.start()

    def _fetch_thumb(self, asset):
        """Worker thread: download and decode one thumbnail. (id, None) when there's nothing to show."""
        try:
            image = _decode(self.client.thumbnail(asset["thumb"]))
        except Exception:  # offline, oversize or not an image: the tile says "No preview" instead of loading forever
            image = None
        return asset["id"], None if image is None or image.isNull() else image

    def _set_thumb(self, asset_id, image):
        pix = None if image is None else QPixmap.fromImage(image)
        if pix:
            self._pix[asset_id] = pix
        for i in range(self.results.count()):
            item = self.results.item(i)
            if item.data(Qt.UserRole)["id"] == asset_id:
                if pix:
                    item.setIcon(QIcon(pix))
                item.setText("" if pix else NO_PREVIEW_TEXT)
                if item is self.results.currentItem():
                    self._select(item)

    # --- preview ---
    def _select(self, item, _previous=None):
        self._stop_video()
        asset = item.data(Qt.UserRole) if item else None
        self.apply_btn.setEnabled(isinstance(asset, dict) and not self._applying)
        if not isinstance(asset, dict):
            return
        pix = self._pix.get(asset.get("id"))
        if pix:
            self.preview.setPixmap(pix.scaled(self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        elif sgdb.is_video(asset.get("thumb")):
            self._load_video(asset["thumb"])
        else:
            self.preview.setText(item.text())  # the tile's own "Loading…" or why there's no preview
        author = asset.get("author")
        author = (author.get("name") if isinstance(author, dict) else None) or "unknown"
        self.details.setText(f"{asset.get('width', '?')} × {asset.get('height', '?')} px\n"
                             f"Style: {asset.get('style', '?')}\nScore: {asset.get('score', 0)}\nBy: {author}")
        asset_id = asset.get("id")
        if isinstance(asset_id, int) and not isinstance(asset_id, bool):
            # Only our own URL with an int id goes into this clickable label; escape it anyway.
            url = html.escape(sgdb.asset_page(self.art, asset_id), quote=True)
            self.link.setText(f'<a href="{url}">View on SteamGridDB</a>')
        else:
            self.link.clear()

    def _load_video(self, url):
        if self._ensure_player() is None:
            return self._video_failed()
        self.preview.setText(VIDEO_LOADING_TEXT)
        token = self._video_token
        self._run(lambda: self.client.preview_video(url), token, "video", lambda: token == self._video_token)

    def _ensure_player(self):
        if self._player is None and (media := _media()):
            player_cls, sink_cls = media
            # No QAudioOutput is ever attached, so previews are always silent.
            self._player, self._sink = player_cls(self), sink_cls(self)
            self._player.setVideoSink(self._sink)
            self._player.setLoops(player_cls.Loops.Infinite)
            self._player.errorOccurred.connect(lambda *_: self._video_playing and self._video_failed())
            self._sink.videoFrameChanged.connect(self._on_frame)
        return self._player

    def _play(self, path):
        self._video_playing = True
        self._got_frame = False
        token = self._video_token
        # Catch any other silent failure: no frame in time means it isn't going to play.
        QTimer.singleShot(VIDEO_TIMEOUT_MS, self, lambda: token == self._video_token and self._video_playing
                          and not self._got_frame and self._video_failed())
        self._player.setSource(QUrl.fromLocalFile(str(path)))  # the vetted cached file, never the network URL
        self._player.play()

    def _on_frame(self, frame):
        if not self._video_playing or not frame.isValid():
            return
        self._got_frame = True
        image = frame.toImage()
        if not image.isNull():
            self.preview.setPixmap(QPixmap.fromImage(image.scaled(self.preview.size(), Qt.KeepAspectRatio,
                                                                  Qt.SmoothTransformation)))

    def _video_failed(self):
        self._stop_video()
        self.preview.setText(VIDEO_FAILED_TEXT)

    def _stop_video(self):
        self._video_token += 1
        self._video_playing = False
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())  # release the file and the decoder

    # --- animated grid tiles ---
    def _toggle_animate(self, on):
        _settings().setValue(ANIMATE_KEY, on)
        if on:
            return self._sync_timer.start()
        self._stop_tiles()
        placeholder = QIcon(_placeholder())
        for item in self._anim.values():
            item.setIcon(placeholder)  # back to the v1.3.0 text tile

    def _visible_tiles(self) -> list[int]:
        if not self.results.isVisible():
            return []
        view = self.results.viewport().rect()
        return [aid for aid, item in self._anim.items() if self.results.visualItemRect(item).intersects(view)]

    def _sync_tiles(self):
        """Download the clips of animated tiles in view and play up to MAX_PLAYING of them; stop the rest."""
        if self._closed or not self.animate.isChecked() or not self._anim or _media() is None:
            return
        visible = self._visible_tiles()
        for aid in visible:
            if aid not in self._tile_files:
                self._tile_files[aid] = None
                url, token = self._anim[aid].data(Qt.UserRole)["thumb"], self._tile_token
                self._run(lambda a=aid, u=url: self._fetch_video(a, u), token, "tile",
                          lambda t=token: t == self._tile_token, self.thumb_pool)
        ready = [aid for aid in visible if self._tile_files.get(aid)]
        # Tiles without a still frame yet go first, so every tile in view gets one; then the first ones keep playing.
        want = ([a for a in ready if a not in self._posters] + [a for a in ready if a in self._posters])[:MAX_PLAYING]
        for aid in [a for a in self._tile_players if a not in want]:
            self._stop_tile(aid)  # its icon keeps the last frame
        for aid in want:
            if aid not in self._tile_players:
                self._start_tile(aid)

    def _fetch_video(self, aid, url):
        """Worker thread: the tile's clip through the same checks and cache as the preview pane."""
        try:
            return aid, self.client.preview_video(url)
        except Exception:  # offline, too big, not a video: the tile stays a text tile
            return aid, None

    def _tile_downloaded(self, aid, path):
        if aid in self._anim:
            self._tile_files[aid] = path
            self._sync_timer.start()

    def _start_tile(self, aid):
        player_cls, sink_cls = _media()
        player, sink = player_cls(self), sink_cls(self)  # no QAudioOutput: always silent
        player.setVideoSink(sink)
        player.setLoops(player_cls.Loops.Infinite)
        sink.videoFrameChanged.connect(lambda frame: self._on_tile_frame(aid, sink, frame))
        player.errorOccurred.connect(lambda *_: self._tile_failed(aid, player))
        self._tile_players[aid] = player, sink
        player.setSource(QUrl.fromLocalFile(str(self._tile_files[aid])))  # the vetted cached file
        player.play()

    def _on_tile_frame(self, aid, sink, frame):
        if self._tile_players.get(aid, (None, None))[1] is not sink or not frame.isValid():
            return  # a late frame from a stopped tile
        now = time.monotonic()
        if now - self._frame_at.get(aid, 0) < 1 / TILE_FPS:
            return  # skipped before the costly conversion
        image = frame.toImage()
        if image.isNull():
            return
        self._frame_at[aid] = now
        size = self.results.iconSize()
        self._anim[aid].setIcon(QIcon(QPixmap.fromImage(image.scaled(size, Qt.KeepAspectRatio,
                                                                     Qt.SmoothTransformation))))
        if aid not in self._posters:
            self._posters.add(aid)
            self._sync_timer.start()  # a waiting tile may now take this slot

    def _tile_failed(self, aid, player):
        if self._tile_players.get(aid, (None,))[0] is player:
            self._stop_tile(aid)
            self._tile_files[aid] = None  # don't retry this page
            self._sync_timer.start()

    def _stop_tile(self, aid):
        player, sink = self._tile_players.pop(aid)
        player.stop()
        player.setSource(QUrl())  # release the file and the decoder
        player.deleteLater()
        sink.deleteLater()

    def _stop_tiles(self):
        self._tile_token += 1  # queued downloads for these tiles are skipped
        self._sync_timer.stop()
        for aid in list(self._tile_players):
            self._stop_tile(aid)
        self._tile_files.clear()
        self._posters.clear()
        self._frame_at.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer.start()

    # --- "See it in Steam" mock-up ---
    def _mock(self):
        item, art = self.results.currentItem(), self.art
        asset = item.data(Qt.UserRole) if item and art in LIBRARY_ARTS else None

        def current(slot):
            path = next(iter(existing(self.grid, self.game.appid, slot)), None) or (
                self.steam and steam_default(self.steam, self.game.appid, slot))
            try:
                return _decode(path.read_bytes(), steam_preview.WIDTH) if path else None
            except OSError:  # removed or locked meanwhile: drawn as an empty slot
                return None

        def work():
            images = {slot: current(slot) for slot in LIBRARY_ARTS if not (asset and slot is art)}
            if asset:
                images[art] = _decode(apply.download(asset["url"], self.http), steam_preview.WIDTH)
            return images, art if asset else None

        self.mock_btn.setEnabled(False)
        self._status("Building the Steam preview…")
        self._run(work, None, "mock")

    def _mock_finished(self, text):
        self.mock_btn.setEnabled(True)
        self._status(text)

    # --- apply / revert ---
    def _apply(self):
        item = self.results.currentItem()
        if self._applying or not item:
            return
        asset, art = item.data(Qt.UserRole), self.art  # captured now: the user may click another image meanwhile
        # Ask before downloading, so the image is downloaded once and is the one the user clicked.
        if self.steam_running() and not ask(self, "Steam is running", "Steam is running. Changes may not show "
                                            "until Steam restarts. Apply anyway?"):
            return self._status("Not applied.")

        def work():
            data = apply.download(asset["url"], self.http)
            # force: Steam was checked (and the user agreed) above; don't ask twice
            apply.apply_image(self.grid, self.game.appid, art, data, self.store, self.steam_running, force=True)
            return art

        self._applying = True
        self.apply_btn.setEnabled(False)
        self._status("Applying…")
        self._run(work, None, "apply")

    def _apply_finished(self):
        self._applying = False
        self.apply_btn.setEnabled(self.results.currentItem() is not None)

    def _on_applied(self, art):
        self._apply_finished()
        self._status(f"Done! New {art.name.lower()} art applied. Restart Steam if you don't see it yet.")
        self._refresh_revert()
        self.applied.emit()

    def _apply_failed(self, exc):
        self._apply_finished()
        self._status(describe(exc))
        warn(self, "Couldn't apply artwork", describe(exc))

    def _revert(self):
        if not ask(self, "Revert this game", f"Restore the original artwork for {self.game.name}?"):
            return
        try:
            self.store.revert(self.grid, self.game.appid)
        except OSError as exc:  # includes backup.BackupError (damaged manifest)
            self._status(f"Revert failed: {exc}")
            return
        self._status("Reverted to the original artwork.")
        self._refresh_revert()
        self.applied.emit()

    def _refresh_revert(self):
        try:
            self.revert_btn.setEnabled(self.game.appid in self.store.games())
        except OSError as exc:  # backup.BackupError: a damaged manifest must not crash the dialog
            self.revert_btn.setEnabled(False)
            self._status(f"Backups unreadable: {exc}")

    # --- closing ---
    def done(self, result):
        # accept, reject, Esc and the close button all end up here
        self._closed = True
        self.thumb_pool.clear()  # queued thumbnails are no longer wanted
        self._stop_video()
        self._stop_tiles()
        super().done(result)
