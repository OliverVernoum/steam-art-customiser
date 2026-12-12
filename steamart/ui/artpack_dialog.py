"""Import an art pack (zip): preview which images match your library, then apply the ticked ones.

Reading and importing run in worker threads (same QThreadPool pattern as the bulk dialog).
Pack data is untrusted: everything is shown as plain table items / plain-text labels.
"""
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from steamart import artnames
from steamart.backup import BackupError
from steamart.steam.library import Game
from steamart.ui.art_browser import _Task, ask, warn
from steamart.ui.theme import primary

COLUMNS = ["Game (pack)", "Type", "Art type", "Matches", "Replaces existing art?", "Status"]
STATUS = 5  # column number
ART_LABEL = {art: art.name.capitalize() for art in artnames.Art}


class _Progress(QObject):
    changed = Signal(int, int)  # emitted from the worker; Qt queues it onto the UI thread


class ArtPackDialog(QDialog):
    applied = Signal()  # after a run that imported at least one image

    def __init__(self, path: Path, grid: Path, store, games: list[Game], steam_running: Callable[[], bool],
                 parent=None):
        super().__init__(parent)
        self.path, self.grid, self.store, self.games, self.steam_running = path, grid, store, games, steam_running
        self.pool = QThreadPool.globalInstance()
        self.rows = []  # (entry, game or None), one per table row
        self._cancel = threading.Event()
        self._progress = _Progress()
        self._progress.changed.connect(self._on_progress)
        self._names: list[str] = []  # game name per import step, for the progress text
        self._closed = False  # results that arrive after the window closed are ignored
        self.setWindowTitle("Import art pack")
        self.resize(820, 520)
        self._build()
        self._start(self._load, "load")

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 16)
        self.summary = QLabel("Reading pack…")
        self.summary.setTextFormat(Qt.PlainText)  # error text can quote pack data
        self.summary.setWordWrap(True)
        self.summary.setAccessibleName("Summary")
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setAccessibleName("Pack contents")
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.table, 1)
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Progress")
        self.bar.setTextVisible(False)  # the summary line says "12 of 40 — Portal 2"
        layout.addWidget(self.bar)
        buttons = QHBoxLayout()
        self.import_btn = primary(QPushButton("Import"))
        self.cancel_btn = QPushButton("Cancel")
        self.close_btn = QPushButton("Close")
        self.import_btn.clicked.connect(lambda: self.start_import())  # lambda: drop the clicked(bool) argument
        self.cancel_btn.clicked.connect(self._cancel.set)
        self.close_btn.clicked.connect(self.reject)
        for b in (self.import_btn, self.cancel_btn, self.close_btn):
            b.setAccessibleName(b.text())
            buttons.addWidget(b)
        buttons.insertStretch(0)
        layout.addLayout(buttons)
        self._set_busy(True)

    def _set_busy(self, busy):
        self._busy = busy
        self.import_btn.setEnabled(not busy and bool(self._checked()))
        self.cancel_btn.setEnabled(busy)

    # --- worker plumbing ---
    def _start(self, fn, kind):
        self._cancel.clear()
        task = _Task(fn, 0, kind)
        task.signals.done.connect(self._done)
        task.signals.failed.connect(self._failed)
        self.pool.start(task)

    def _on_progress(self, done, total):
        self.bar.setMaximum(total)
        self.bar.setValue(done)
        names = self._names
        self.summary.setText(f"{done} of {total}" + (f" — {names[done - 1]}" if 0 < done <= len(names) else ""))

    def _load(self):
        from steamart import artpack  # lazy: only needed once a pack is opened

        pairs = artpack.match(artpack.read_pack(self.path), self.games)
        # Checking the disk for every row can be slow: do it here, not on the UI thread.
        return [(e, g, bool(g and artnames.existing(self.grid, g.appid, e.art))) for e, g in pairs]

    def _fill_table(self, loaded):
        self.rows = [(e, g) for e, g, _ in loaded]
        self.table.setRowCount(len(loaded))
        for row, (entry, game, replaces) in enumerate(loaded):
            kind = "Non-Steam" if entry.kind == "shortcut" else "Steam"
            cells = [entry.name, kind, ART_LABEL.get(entry.art, str(entry.art)),
                     game.name if game else "Not in your library",
                     ("yes" if replaces else "no") if game else "", ""]
            for col, text in enumerate(cells):  # plain items never render HTML
                self.table.setItem(row, col, QTableWidgetItem(text))
            first = self.table.item(row, 0)
            if game:
                first.setFlags(first.flags() | Qt.ItemIsUserCheckable)
                first.setCheckState(Qt.Checked)
            else:
                for col in range(len(COLUMNS)):
                    self.table.item(row, col).setFlags(Qt.NoItemFlags)  # unmatched rows can't be ticked
        self.table.itemChanged.connect(lambda _item: self._set_busy(self._busy))  # re-check the Import button
        matched = sum(1 for _, g in self.rows if g)
        self.summary.setText(f"{matched} of {len(self.rows)} images match games in your library")

    def _checked(self) -> list[int]:
        return [r for r in range(len(self.rows))
                if self.rows[r][1] and self.table.item(r, 0).checkState() == Qt.Checked]

    # --- import ---
    def start_import(self, force=False):
        if not force and self.steam_running() and not ask(
                self, "Steam is running", "Steam is running. New art may not show until Steam restarts. "
                                          "Apply anyway?"):
            return
        picked = self._checked()
        pairs = [self.rows[r] for r in picked]
        self._rows_of = {id(e): r for r, (e, _) in zip(picked, pairs)}
        for r in picked:
            self.table.item(r, STATUS).setText("")
        self.summary.setText("Importing…")
        self._names = [g.name for _, g in pairs]
        self._set_busy(True)
        report = self._progress.changed.emit
        from steamart import artpack  # lazy, see _load

        self._start(lambda: artpack.import_pack(self.path, pairs, self.grid, self.store, self._cancel.is_set,
                                                report), "import")

    def _done(self, _token, kind, result):
        if self._closed:  # no updates after close, but the main window still needs to show applied art
            if kind == "import" and any(err is None for _, _, err in result):
                self.applied.emit()
            return
        if kind == "load":
            self._fill_table(result)
            self._set_busy(False)
            return
        ok = 0
        for entry, _game, err in result:
            self.table.item(self._rows_of[id(entry)], STATUS).setText("imported" if err is None else err)
            ok += err is None
        self._set_busy(False)
        self.summary.setText(f"Done! Imported {ok} of {len(self._rows_of)} images."
                             + (" (cancelled)" if self._cancel.is_set() else "")
                             + (" Restart Steam to see them." if ok else ""))
        if ok:
            self.applied.emit()

    def _failed(self, _token, kind, exc):
        if self._closed:
            return
        self._set_busy(False)
        if isinstance(exc, BackupError):
            self.summary.setText("Stopped: the backup failed.")
            warn(self, "Import art pack", str(exc))
            return
        self.summary.setText(str(exc) or exc.__class__.__name__)

    # --- closing ---
    def done(self, result):
        # accept, reject, Esc and the close button all end up here
        self._closed = True
        self._cancel.set()
        self.pool.waitForDone(3000)
        super().done(result)
