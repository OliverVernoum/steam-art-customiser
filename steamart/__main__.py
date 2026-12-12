import sys

from PySide6.QtWidgets import QApplication

from .ui.main_window import MainWindow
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
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
