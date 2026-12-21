"""Bulk apply: fill every empty art slot with SteamGridDB's top-rated image.

Two steps so nothing surprising is written: Preview (dry run) shows the plan, Apply performs it.
Both run in a worker thread (same QThreadPool pattern as the art browser) with a Cancel button.
"""
import threading
from typing import Callable

import httpx
from PySide6.QtCore import QObject, QThreadPool, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from steamart import apply, bulk, presets, sgdb
from steamart.artnames import Art
from steamart.backup import BackupStore
from steamart.steam.library import Game
from steamart.ui.art_browser import _Task, ask, warn
from steamart.ui.theme import primary

ROWS = [("Capsule", Art.CAPSULE, sgdb.GRID_STYLES, True), ("Wide", Art.WIDE, sgdb.GRID_STYLES, True),
        ("Hero", Art.HERO, sgdb.HERO_STYLES, True), ("Logo", Art.LOGO, sgdb.LOGO_STYLES, True),
        ("Icon", Art.ICON, sgdb.ICON_STYLES, False)]
LABEL = {art: name for name, art, _, _ in ROWS}
COLUMNS = ["Game", "Art type", "Score", "Status", "SteamGridDB"]
STATUS, VIEW = 3, 4  # column numbers


def describe(exc: Exception) -> str:
    if isinstance(exc, sgdb.InvalidKeyError):
        return "Your SteamGridDB API key was rejected. Set a new one with the API key button."
    if isinstance(exc, sgdb.OfflineError):
        return "Can't reach SteamGridDB — check your connection."
    return str(exc) or exc.__class__.__name__


def _score(asset) -> str:
    score = asset.get("score")
    # The score comes from the server: only show it if it really is a number.
    return f"{score:g}" if isinstance(score, (int, float)) and not isinstance(score, bool) else "?"


class _Progress(QObject):
    changed = Signal(int, int)  # emitted from the worker; Qt queues it onto the UI thread


class BulkDialog(QDialog):
    applied = Signal()  # after a run that applied at least one image

    def __init__(self, games: list[Game], grid, client: sgdb.Client, http: httpx.Client, store: BackupStore,
                 steam_running: Callable[[], bool], parent=None, presets_path=None,
                 steam=None, only_missing=False):
        super().__init__(parent)
        self.steam = steam  # Steam folder, to tell "no art at all" from "no custom art"
        self.presets_path = presets_path or presets.default_path()
        self.dimensions: dict = {}  # from the chosen preset; there are no controls for them
        self.games, self.grid, self.client, self.http = games, grid, client, http
        self.store, self.steam_running = store, steam_running
        self.pool = QThreadPool.globalInstance()
        self.jobs: list[bulk.Job] = []
        self._cancel = threading.Event()
        self._progress = _Progress()
        self._progress.changed.connect(self._on_progress)
        self._busy = False
        self._names: list[str] = []  # game name per progress step, for the progress text
        self._closed = False  # results that arrive after the window closed are ignored
        self.setWindowTitle("Fill missing art" if only_missing else "Bulk apply missing art")
        self.resize(820, 560)
        self._build()
        self.no_art.setChecked(only_missing and steam is not None)
        self.no_art.setEnabled(steam is not None)
        if only_missing:
            QTimer.singleShot(0, self.preview)  # look up straight away; Apply stays a deliberate click

    # --- layout ---
    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 16)
        top = QHBoxLayout()
        self.preset = self._combo("Preset", [])
        self.save_btn = self._button("Save preset…", self._save_preset)
        self.delete_btn = self._button("Delete preset", self._delete_preset)
        self.sizes = QLabel("")
        self.sizes.setTextFormat(Qt.PlainText)
        self.sizes.setAccessibleName("Preset sizes")
        for w in (QLabel("Preset"), self.preset, self.save_btn, self.delete_btn, self.sizes):
            top.addWidget(w)
        top.addStretch()
        layout.addLayout(top)
        intro = QLabel("Finds games in your library with no custom art and picks SteamGridDB's top-rated image. "
                       "Untick \"Installed games only\" to include owned games that aren't installed. "
                       "Nothing is written until you press Apply.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        grid = QGridLayout()
        self.checks, self.styles = {}, {}
        for r, (name, art, styles, default) in enumerate(ROWS):
            self.checks[art] = QCheckBox(name)
            self.checks[art].setChecked(default)
            self.checks[art].setAccessibleName(f"Include {name}")
            self.styles[art] = self._combo(f"{name} style", ["Any", *styles])
            grid.addWidget(self.checks[art], r, 0)
            grid.addWidget(QLabel("Style"), r, 1)
            grid.addWidget(self.styles[art], r, 2)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)
        opts = QHBoxLayout()
        self.kind = self._combo("Image type", ["Static", "Animated", "Both"])
        self.nsfw = QCheckBox("Allow NSFW")
        self.humor = QCheckBox("Allow humor")
        self.humor.setChecked(True)
        self.installed_only = QCheckBox("Installed games only")
        self.no_art = QCheckBox("Only items with no art at all")
        self.no_art.setToolTip("Also skip items that already show Steam's own art")
        self.installed_only.setChecked(True)  # owned-but-not-installed libraries can be thousands of games
        for box in (self.nsfw, self.humor, self.installed_only, self.no_art):
            box.setAccessibleName(box.text())
        for w in (QLabel("Type"), self.kind, self.nsfw, self.humor, self.installed_only, self.no_art):
            opts.addWidget(w)
        opts.addStretch()
        layout.addLayout(opts)
        self._load_presets("Default")
        self._applying = False  # True while a preset fills the controls, so that isn't a manual change
        for box in (*self.checks.values(), self.nsfw, self.humor, self.installed_only):
            box.toggled.connect(self._edited)
        for combo in (*self.styles.values(), self.kind):
            combo.currentIndexChanged.connect(self._edited)
        self.preset.currentIndexChanged.connect(self._preset_chosen)

        buttons = QHBoxLayout()
        self.preview_btn = self._button("Preview (dry run)", self.preview)
        self.apply_btn = primary(self._button("Apply", lambda: self.apply()))  # lambda: clicked(bool) must not become force
        self.apply_btn.setEnabled(False)
        self.cancel_btn = self._button("Cancel", self._cancel.set)
        self.cancel_btn.setEnabled(False)
        for b in (self.preview_btn, self.apply_btn, self.cancel_btn):
            buttons.addWidget(b)
        buttons.addStretch()
        layout.addLayout(buttons)

        self.bar = QProgressBar()
        self.bar.setAccessibleName("Progress")
        self.bar.setTextVisible(False)  # the summary line below says "12 of 40 — Portal 2"
        layout.addWidget(self.bar)
        self.summary = QLabel("")
        self.summary.setTextFormat(Qt.PlainText)  # error text can quote server data
        self.summary.setAccessibleName("Summary")
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setAccessibleName("Bulk results")
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.cellActivated.connect(self._open_page)  # double-click or Enter on a "View" cell
        layout.addWidget(self.table, 1)

    @staticmethod
    def _combo(name, items):
        combo = QComboBox()
        combo.addItems(items)
        combo.setAccessibleName(name)
        return combo

    @staticmethod
    def _button(text, slot):
        button = QPushButton(text)
        button.setAccessibleName(text)
        button.clicked.connect(slot)
        return button

    # --- presets ---
    def _current(self, name="Custom") -> presets.Preset:
        """The controls as a Preset."""
        return presets.Preset(
            name, tuple(a for a, box in self.checks.items() if box.isChecked()),
            {a: c.currentText() for a, c in self.styles.items() if c.currentIndex() > 0}, dict(self.dimensions),
            self.kind.currentText().lower(), self.nsfw.isChecked(), self.humor.isChecked(),
            self.installed_only.isChecked())

    def _load_presets(self, select):
        self.presets = presets.load(self.presets_path)
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItems([p.name for p in self.presets] + ["Custom"])  # plain text, even for hand-edited names
        names = [p.name for p in self.presets]
        self.preset.setCurrentIndex(names.index(select) if select in names else len(names))
        self.preset.blockSignals(False)
        self._show_preset_state()

    def _selected(self):
        i = self.preset.currentIndex()
        return self.presets[i] if i < len(self.presets) else None  # None = "Custom"

    def _show_preset_state(self):
        chosen = self._selected()
        self.delete_btn.setEnabled(chosen is not None and not chosen.builtin)
        self.sizes.setText("Sizes: " + ", ".join(f"{LABEL[a]} {d}" for a, d in self.dimensions.items())
                           if self.dimensions else "")

    def _preset_chosen(self):
        p = self._selected()
        if p:
            self._applying = True
            for art, box in self.checks.items():
                box.setChecked(art in p.arts)
            for art, combo in self.styles.items():
                combo.setCurrentIndex(combo.findText(p.styles.get(art, "Any")))
            self.kind.setCurrentIndex(presets.KINDS.index(p.types))
            self.nsfw.setChecked(p.nsfw)
            self.humor.setChecked(p.humor)
            self.installed_only.setChecked(p.installed_only)
            self.dimensions = dict(p.dimensions)
            self._applying = False
        self._show_preset_state()

    def _edited(self, *_):
        if not self._applying and self._selected():  # a hand change leaves the preset: show "Custom"
            self.preset.blockSignals(True)
            self.preset.setCurrentIndex(len(self.presets))
            self.preset.blockSignals(False)
            self._show_preset_state()

    def _save_preset(self):
        name, ok = QInputDialog.getText(self, "Save preset", "Preset name:")
        name = name.strip()
        if not ok:
            return
        if not name or len(name) > presets.MAX_NAME:
            return warn(self, "Save preset", f"Give the preset a name of 1 to {presets.MAX_NAME} characters.")
        if name == "Custom" or any(p.name == name and p.builtin for p in self.presets):
            return warn(self, "Save preset", "That name is reserved. Pick another name.")
        if not any(self.checks[a].isChecked() for a in self.checks):
            return warn(self, "Save preset", "Tick at least one art type first.")
        if any(p.name == name for p in self.presets) and not ask(self, "Save preset", f"Replace preset \"{name}\"?"):
            return
        mine = [p for p in self.presets if not p.builtin and p.name != name]
        try:
            presets.save(self.presets_path, [*mine, self._current(name)])
        except OSError as exc:
            return warn(self, "Save preset", f"Couldn't save the preset: {exc}")
        self._load_presets(name)

    def _delete_preset(self):
        p = self._selected()
        if not p or p.builtin or not ask(self, "Delete preset", f"Delete preset \"{p.name}\"?"):
            return
        try:
            presets.delete(self.presets_path, p.name)
        except OSError as exc:
            return warn(self, "Delete preset", f"Couldn't delete the preset: {exc}")
        self._load_presets("Custom")

    # --- options ---
    def filters(self) -> dict:
        current = self._current()
        return {art: presets.filters_for(current, art) for art in self.styles}

    # --- worker plumbing ---
    def _start(self, fn, kind):
        self._cancel.clear()
        self._set_busy(True)
        task = _Task(fn, 0, kind)
        task.signals.done.connect(self._done)
        task.signals.failed.connect(self._failed)
        self.pool.start(task)

    def _set_busy(self, busy):
        self._busy = busy
        self.preview_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        self.apply_btn.setEnabled(not busy and any(j.asset and not j.done for j in self.jobs))

    def _on_progress(self, done, total):
        self.bar.setMaximum(total)
        self.bar.setValue(done)
        names = self._names
        self.summary.setText(f"{done} of {total}" + (f" — {names[done - 1]}" if 0 < done <= len(names) else ""))

    def _report(self):
        return self._progress.changed.emit

    # --- preview ---
    def preview(self):
        arts = [a for a, box in self.checks.items() if box.isChecked()]
        games = [g for g in self.games if g.installed or not self.installed_only.isChecked()]
        self.jobs = []
        self.table.setRowCount(0)
        self.summary.setText("Looking up art…")
        steam = self.steam if self.no_art.isChecked() else None
        grid, filters, cancelled, report = self.grid, self.filters(), self._cancel.is_set, self._report()
        # missing() checks the disk for every game: do it in the worker so the window stays responsive.
        def work():
            jobs = bulk.missing(games, grid, arts, steam)
            self._names = [j.game.name for j in jobs]
            return bulk.plan(jobs, self.client, filters, cancelled, report)

        self._start(work, "plan")

    def _fill_table(self):
        self.table.setRowCount(len(self.jobs))
        for row, job in enumerate(self.jobs):
            # Plain items only: they never render HTML, and 20,000 of them stay fast.
            self.table.setItem(row, 0, QTableWidgetItem(job.game.name))
            self.table.setItem(row, 1, QTableWidgetItem(LABEL[job.art]))
            self.table.setItem(row, 2, QTableWidgetItem(_score(job.asset) if job.asset else ""))
            self.table.setItem(row, STATUS, QTableWidgetItem(self._status(job)))
            self.table.setItem(row, VIEW, QTableWidgetItem("View" if job.asset else ""))

    def _update_status(self):
        # After a run only the status changes: update the cells instead of rebuilding the table.
        for row, job in enumerate(self.jobs):
            self.table.item(row, STATUS).setText(self._status(job))

    def _open_page(self, row, column):
        job = self.jobs[row] if column == VIEW and row < len(self.jobs) else None
        if job and job.asset:
            # The URL is built from our own template and the int id, never from server text.
            QDesktopServices.openUrl(QUrl(sgdb.asset_page(job.art, int(job.asset["id"]))))

    @staticmethod
    def _status(job):
        if job.done:
            return "applied"
        if job.error:
            return job.error
        return "ready" if job.asset else "no art"

    # --- apply ---
    def apply(self, force=False):
        jobs, check = self.jobs, (lambda: False) if force else self.steam_running
        self.summary.setText("Applying…")
        self._names = [j.game.name for j in jobs if j.asset and not j.done]  # same filter as bulk.run
        self._start(lambda: bulk.run(jobs, self.http, self.grid, self.store, self._cancel.is_set,
                                     self._report(), check), "run")

    def _done(self, _token, kind, result):
        if self._closed:  # no updates after close, but the main window still needs to show applied art
            if kind == "run" and any(j.done for j in result):
                self.applied.emit()
            return
        if kind == "plan":
            self.jobs = result
            self._fill_table()
        else:
            self._update_status()
        self._set_busy(False)
        ready = sum(1 for j in self.jobs if j.asset)
        if kind == "plan":
            self.summary.setText(f"{ready} of {len(self.jobs)} slots have art to apply" if self.jobs else
                                 "Nothing is missing: every selected item already has art.")
        else:
            n = sum(j.done for j in self.jobs)
            self.summary.setText(f"Done! Applied {n} of {ready} images."
                                 + (" Restart Steam to see them." if n else ""))
            if n:
                self.applied.emit()

    def _failed(self, _token, kind, exc):
        if self._closed:
            return
        self._set_busy(False)
        if isinstance(exc, apply.SteamRunningError):  # raised by bulk.run before anything was downloaded
            if ask(self, "Steam is running", "Steam is running. New art may not show until Steam restarts. "
                                             "Apply anyway?"):
                self.apply(force=True)  # done jobs are skipped by bulk.run
            else:
                self.summary.setText("Nothing applied: Steam is running.")
            return
        if kind == "run":
            self._update_status()  # a run can fail part-way: show which jobs did finish
        self.summary.setText(describe(exc))

    # --- closing ---
    def done(self, result):
        # accept, reject, Esc and the close button all end up here
        self._closed = True
        self._cancel.set()
        self.pool.waitForDone(3000)
        super().done(result)
