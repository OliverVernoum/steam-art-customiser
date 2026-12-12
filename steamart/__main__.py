import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .ui.main_window import MainWindow
from .ui.settings_dialog import maybe_show_welcome
from .ui.theme import app_icon, apply_theme


def main() -> int:
    app = QApplication(sys.argv)
    # Fixed names keep the app data folder (backups, cache) in the same place however the app is started.
    app.setOrganizationName("steamart")
    app.setApplicationName("Steam Art Customiser")
    apply_theme(app)
    app.setWindowIcon(app_icon())
    window = MainWindow()
    window.show()
    # After the window is up: first-run welcome (only with no SteamGridDB key), then the daily update check.
    QTimer.singleShot(0, lambda: maybe_show_welcome(window, cache_dir=window._appdata() / "cache"))
    QTimer.singleShot(2000, window.check_updates)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
