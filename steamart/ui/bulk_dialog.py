"""Bulk apply: fill every empty art slot with SteamGridDB's top-rated image.

Two steps so nothing surprising is written: Preview (dry run) shows the plan, Apply performs it.
Both run in a worker thread (same QThreadPool pattern as the art browser) with a Cancel button.
"""
import threading
from typing import Callable

import httpx
from PySide6.QtCore import QObject, QThreadPool, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from steamart import apply, bulk, sgdb
from steamart.artnames import Art
from steamart.backup import BackupStore
from steamart.steam.library import Game
from steamart.ui.art_browser import _Task

ROWS = [("Capsule", Art.CAPSULE, sgdb.GRID_STYLES, True), ("Wide", Art.WIDE, sgdb.GRID_STYLES, True),
        ("Hero", Art.HERO, sgdb.HERO_STYLES, True), ("Logo", Art.LOGO, sgdb.LOGO_STYLES, True),
        ("Icon", Art.ICON, sgdb.ICON_STYLES, False)]
LABEL = {art: name for name, art, _, _ in ROWS}


def describe(exc: Exception) -> str:
    if isinstance(exc, sgdb.InvalidKeyError):
        return "Your SteamGridDB API key was rejected. Set a new one with the API key button."
    if isinstance(exc, sgdb.OfflineError):
        return "Can't reach SteamGridDB — check your connection."
    return str(exc) or exc.__class__.__name__


class _Progress(QObject):
    changed = Signal(int, int)  # emitted from the worker; Qt queues it onto the UI thread


class BulkDialog(QDialog):
    applied = Signal()  # after a run that applied at least one image

    def __init__(self, games: list[Game], grid, client: sgdb.Client, http: httpx.Client, store: BackupStore,
                 steam_running: Callable[[], bool], parent=None):
        super().__init__(parent)
        self.games, self.grid, self.client, self.http = games, grid, client, http
        self.store, self.steam_running = store, steam_running
        self.pool = QThreadPool.globalInstance()
        self.jobs: list[bulk.Job] = []
        self._cancel = threading.Event()
        self._progress = _Progress()
        self._progress.changed.connect(self._on_progress)
        self._busy = False
        self.setWindowTitle("Bulk apply missing art")
        self.resize(820, 560)
        self._build()

    # --- layout ---
    def _build(self):
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Finds games with no custom art and picks SteamGridDB's top-rated image. "
                                "Nothing is written until you press Apply."))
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
        layout.addLayout(grid)
        opts = QHBoxLayout()
        self.kind = self._combo("Image type", ["Static", "Animated", "Both"])
        self.nsfw = QCheckBox("Allow NSFW")
        self.humor = QCheckBox("Allow humor")
        self.humor.setChecked(True)
        for box in (self.nsfw, self.humor):
            box.setAccessibleName(box.text())
        for w in (QLabel("Type"), self.kind, self.nsfw, self.humor):
            opts.addWidget(w)
        opts.addStretch()
        layout.addLayout(opts)

        buttons = QHBoxLayout()
        self.preview_btn = self._button("Preview (dry run)", self.preview)
        self.apply_btn = self._button("Apply", self.apply)
        self.apply_btn.setEnabled(False)
        self.cancel_btn = self._button("Cancel", self._cancel.set)
        self.cancel_btn.setEnabled(False)
        for b in (self.preview_btn, self.apply_btn, self.cancel_btn):
            buttons.addWidget(b)
        buttons.addStretch()
        layout.addLayout(buttons)

        self.bar = QProgressBar()
        self.bar.setAccessibleName("Progress")
        layout.addWidget(self.bar)
        self.summary = QLabel("")
        self.summary.setAccessibleName("Summary")
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 4)
        self.table.setAccessibleName("Bulk results")
        self.table.setHorizontalHeaderLabels(["Game", "Art type", "Chosen image", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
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

    # --- options ---
    def filters(self) -> dict:
        kind = self.kind.currentText().lower()
        out = {}
        for art, combo in self.styles.items():
            f = {"nsfw": "true" if self.nsfw.isChecked() else "false",
                 "humor": "any" if self.humor.isChecked() else "false"}
            if combo.currentIndex() > 0:
                f["styles"] = (combo.currentText(),)
            if kind != "both":
                f["types"] = (kind,)
            out[art] = f
        return out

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

    def _report(self):
        return self._progress.changed.emit

    # --- preview ---
    def preview(self):
        arts = [a for a, box in self.checks.items() if box.isChecked()]
        self.jobs = bulk.missing(self.games, self.grid, arts)
        self._fill_table()
        self.summary.setText("Looking up art…")
        jobs, filters = self.jobs, self.filters()
        self._start(lambda: bulk.plan(jobs, self.client, filters, self._cancel.is_set, self._report()), "plan")

    def _fill_table(self):
        self.table.setRowCount(len(self.jobs))
        for row, job in enumerate(self.jobs):
            self.table.setItem(row, 0, QTableWidgetItem(job.game.name))
            self.table.setItem(row, 1, QTableWidgetItem(LABEL[job.art]))
            if job.asset:
                link = QLabel(f"score {job.asset.get('score', 0)} "
                              f"<a href=\"{sgdb.asset_page(job.art, job.asset['id'])}\">View</a>")
                link.setOpenExternalLinks(True)  # attribution: lets the user see the author's page
                link.setAccessibleName(f"View {job.game.name} {LABEL[job.art]} on SteamGridDB")
                self.table.setCellWidget(row, 2, link)
            else:
                self.table.removeCellWidget(row, 2)
                self.table.setItem(row, 2, QTableWidgetItem(""))
            self.table.setItem(row, 3, QTableWidgetItem(self._status(job)))

    @staticmethod
    def _status(job):
        if job.done:
            return "applied"
        if job.error:
            return job.error
        return "ready" if job.asset else "no art"

    # --- apply ---
    def apply(self, steam_running=None):
        jobs, check = self.jobs, steam_running or self.steam_running
        self.summary.setText("Applying…")
        self._start(lambda: bulk.run(jobs, self.http, self.grid, self.store, self._cancel.is_set,
                                     self._report(), check), "run")

    def _done(self, _token, kind, _result):
        self._set_busy(False)
        self._fill_table()
        ready = sum(1 for j in self.jobs if j.asset)
        if kind == "plan":
            self.summary.setText(f"{ready} of {len(self.jobs)} slots have art to apply")
        else:
            n = sum(j.done for j in self.jobs)
            self.summary.setText(f"Applied {n} of {ready} images")
            if n:
                self.applied.emit()

    def _failed(self, _token, kind, exc):
        self._set_busy(False)
        self._fill_table()
        if isinstance(exc, apply.SteamRunningError):
            ask = QMessageBox.question(self, "Steam is running",
                                       "Steam is running. New art may not show until Steam restarts. Apply anyway?")
            if ask == QMessageBox.Yes:
                self.apply(steam_running=lambda: False)  # done jobs are skipped by bulk.run
            else:
                self.summary.setText("Nothing applied: Steam is running.")
            return
        self.summary.setText(describe(exc))

    # --- closing ---
    def _stop_worker(self):
        self._cancel.set()
        self.pool.waitForDone(3000)

    def closeEvent(self, event):
        self._stop_worker()
        super().closeEvent(event)

    def reject(self):
        self._stop_worker()
        super().reject()
