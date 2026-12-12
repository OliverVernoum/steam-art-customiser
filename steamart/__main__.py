import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .ui.main_window import MainWindow
from .ui.settings_dialog import maybe_show_welcome
from .ui.theme import app_icon, apply_theme


def self_test(out: str) -> int:
    """Used by the release workflow on the built app: can it reach GitHub's release info and recognise its install?

    The app is built windowed (no console on Windows), so results go to a file.
    """
    import json

    import httpx

    from . import __version__, updates
    result = {"version": __version__, "frozen": bool(getattr(sys, "frozen", False)),
              "installed_windows_copy": updates.installed_windows_copy()}
    try:
        # Any HTTP answer proves networking and TLS certificates work in the built app; build machines share IPs,
        # so GitHub may rate-limit them (403/429) without anything being wrong.
        status = httpx.get(updates.LATEST, headers=updates.HEADERS, timeout=20).status_code
        result["github_status"] = status
        if status == 200:
            latest = updates.check(httpx.Client(), current="0.0.0")
            result.update(latest=latest.version if latest else None,
                          has_download=bool(latest and latest.asset_url and latest.sha256))
        result["update_check"] = "ok" if status in (200, 403, 429) else f"failed: HTTP {status}"
    except Exception as exc:  # report, don't crash: the workflow reads the file
        result["update_check"] = f"failed: {type(exc).__name__}: {exc}"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f)
    return 0 if result["update_check"] == "ok" else 1


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        return self_test(sys.argv[2])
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
