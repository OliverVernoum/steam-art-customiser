"""Detect, stop and start the Steam client.

steam://exit is Steam's own clean shutdown, preferable to killing the process.
The UI must confirm with the user before calling shutdown_steam/restart_steam.
"""
import os
import subprocess
import sys
import time

import psutil

# Main client only: Windows, Linux, macOS.
_NAMES = {"steam.exe", "steam", "steam_osx"}


def steam_running() -> bool:
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info.get("name") or "").lower() in _NAMES:
                return True
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return False


def _open(url: str) -> None:
    if sys.platform == "win32":
        os.startfile(url)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", url])
    else:
        subprocess.Popen(["xdg-open", url])


def shutdown_steam() -> None:
    _open("steam://exit")


def start_steam() -> None:
    _open("steam://open/games")


def wait_for_exit(timeout: float = 30, poll: float = 0.5, now=time.monotonic, sleep=time.sleep) -> bool:
    end = now() + timeout
    while steam_running():
        if now() >= end:
            return False
        sleep(poll)
    return True


def restart_steam() -> bool:
    if not steam_running():
        start_steam()  # nothing to stop, and steam://exit would do nothing
        return True
    shutdown_steam()
    if not wait_for_exit():
        return False
    start_steam()
    return True
