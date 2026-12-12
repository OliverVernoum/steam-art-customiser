"""Dark theme (deep blue-grey, one accent) and app icon. Set STEAMART_THEME=system to keep the OS look."""
import os
import sys
from pathlib import Path

from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#4c9bff"
BG, BASE, PANEL, BORDER = "#141a26", "#0f141e", "#1e2638", "#2e3a52"
TEXT, MUTED, DIM = "#e8ecf4", "#9aa6bf", "#6b7791"  # MUTED is secondary text; DIM is disabled only
ON_ACCENT = "#0a1222"

STYLE = f"""
QPushButton {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ background: {BG}; color: {DIM}; border-color: {PANEL}; }}
QPushButton[primary="true"] {{ background: {ACCENT}; color: {ON_ACCENT}; border: none; font-weight: bold;
    padding: 9px 26px; font-size: 11pt; }}
QPushButton[primary="true"]:hover {{ background: #74b0ff; }}
QPushButton[primary="true"]:disabled {{ background: {PANEL}; color: {DIM}; }}
QLineEdit, QComboBox, QSpinBox {{ background: {BASE}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 8px; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {DIM}; }}
QComboBox QAbstractItemView {{ background: {BASE}; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 16px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QToolBar {{ background: {BG}; border: none; border-bottom: 1px solid {BORDER}; spacing: 6px; padding: 4px; }}
QToolButton {{ border-radius: 6px; padding: 5px 9px; }}
QToolButton:hover {{ background: {PANEL}; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle {{ background: {BORDER}; border-radius: 5px; min-height: 30px; min-width: 30px; margin: 2px; }}
QScrollBar::handle:hover {{ background: {MUTED}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {ACCENT}; padding: 4px; }}
QProgressBar {{ background: {BASE}; border: 1px solid {BORDER}; border-radius: 6px; text-align: center; height: 18px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; padding: 5px; }}
QListWidget, QTableWidget {{ border: 1px solid {BORDER}; border-radius: 6px; }}
QCheckBox::indicator, QAbstractItemView::indicator {{ width: 14px; height: 14px; border: 1px solid {MUTED};
    border-radius: 3px; background: {BASE}; }}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QCheckBox::indicator:disabled {{ border-color: {DIM}; }}
QListWidget::item:selected {{ background: transparent; border: 2px solid {ACCENT}; border-radius: 6px; color: {TEXT}; }}
QFrame#banner {{ background: {PANEL}; border: 1px solid {ACCENT}; border-radius: 6px; }}
"""


def palette() -> QPalette:
    p = QPalette()
    roles = {QPalette.Window: BG, QPalette.WindowText: TEXT, QPalette.Base: BASE, QPalette.AlternateBase: BG,
             QPalette.Text: TEXT, QPalette.Button: PANEL, QPalette.ButtonText: TEXT, QPalette.ToolTipBase: PANEL,
             QPalette.ToolTipText: TEXT, QPalette.Highlight: ACCENT, QPalette.HighlightedText: ON_ACCENT,
             QPalette.Link: ACCENT, QPalette.PlaceholderText: MUTED}
    for role, colour in roles.items():
        p.setColor(role, QColor(colour))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(DIM))
    return p


def apply_theme(app: QApplication) -> bool:
    """Apply the dark theme; returns False when STEAMART_THEME=system asked us to leave the OS look alone."""
    if os.environ.get("STEAMART_THEME", "").lower() == "system":
        return False
    app.setStyle("Fusion")
    app.setPalette(palette())
    # A tick, so checked boxes aren't told apart by colour alone. as_posix: Qt style sheets want / even on Windows.
    tick = asset_path("check.svg").as_posix()
    app.setStyleSheet(STYLE + f'QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{ image: url("{tick}"); }}\n')
    return True


def primary(button):
    """Mark a button as the dialog's main action (big accent button)."""
    button.setProperty("primary", True)
    button.setMinimumHeight(38)
    return button


def asset_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", "")) / "steamart" / "ui" / "assets" if hasattr(sys, "_MEIPASS") \
        else Path(__file__).resolve().parent / "assets"
    return base / name


def app_icon() -> QIcon:
    return QIcon(str(asset_path("icon.png")))
