"""Build a self-contained app folder with PyInstaller, then pack it for this OS.

Run from the repo root inside a venv that has the app, pyinstaller installed:
    python packaging/build.py
Output goes to dist/: a zip (Windows, macOS) or tar.gz (Linux). PyInstaller can't cross-compile,
so each OS builds its own (the GitHub release workflow does all three).
"""
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "SteamArtCustomiser"


def main() -> Path:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    icon = {"Windows": "icon.ico", "Darwin": "icon.icns"}.get(platform.system())  # Linux has no exe icon
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
         *(["--icon", str(ROOT / "packaging" / icon)] if icon else []),
         "--add-data", f"{ROOT / 'steamart' / 'ui' / 'assets'}{os.pathsep}steamart/ui/assets",
         "--paths", str(ROOT), "--collect-submodules", "keyring",  # keyring finds its OS backends at runtime
         "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
         str(ROOT / "packaging" / "launch.py")],
        check=True,
    )
    dist = ROOT / "dist"
    system = platform.system()
    if system == "Windows":
        return Path(shutil.make_archive(str(dist / f"{NAME}-{version}-Windows-portable"), "zip", dist, NAME))
    if system == "Darwin":
        out = dist / f"{NAME}-{version}-macOS-{platform.machine()}.zip"
        # ditto keeps the .app's symlinks and permissions; shutil's zip would break the bundle.
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(dist / f"{NAME}.app"), str(out)], check=True)
        return out
    shutil.copy2(ROOT / "packaging" / "install-bundle.sh", dist / NAME / "install.sh")
    return Path(shutil.make_archive(str(dist / f"{NAME}-{version}-Linux-x86_64"), "gztar", dist, NAME))


if __name__ == "__main__":
    print(main())
