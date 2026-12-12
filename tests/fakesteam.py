"""Builds a fake Steam install in a temp folder for tests."""
import base64
import struct
from pathlib import Path

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _acf(appid: int, name: str) -> str:
    return f'"AppState"\n{{\n\t"appid"\t"{appid}"\n\t"name"\t"{name}"\n}}\n'


def _shortcuts_vdf() -> bytes:
    def s(k, v):
        return b"\x01" + k + b"\0" + v + b"\0"

    first = b"\x02appid\0" + struct.pack("<i", -1293947931) + s(b"appname", b"My Emu Game")
    second = s(b"appname", b"Retro Thing") + s(b"exe", b'"C:\\Emu\\emu.exe"')
    entries = b"\x00" + b"0\0" + first + b"\x08" + b"\x00" + b"1\0" + second + b"\x08"
    return b"\x00shortcuts\0" + entries + b"\x08\x08"


def make_fake_steam(root: Path) -> Path:
    steam = root / "Steam"
    lib2 = root / "Library2"
    (steam / "steamapps").mkdir(parents=True)
    (lib2 / "steamapps").mkdir(parents=True)

    def esc(p: Path) -> str:
        return str(p).replace("\\", "\\\\")

    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n'
        f'\t"0"\n\t{{\n\t\t"path"\t"{esc(steam)}"\n\t}}\n'
        f'\t"1"\n\t{{\n\t\t"path"\t"{esc(lib2)}"\n\t}}\n}}\n'
    )
    (steam / "steamapps" / "appmanifest_620.acf").write_text(_acf(620, "Portal 2"))
    (lib2 / "steamapps" / "appmanifest_400.acf").write_text(_acf(400, "Portal"))
    (lib2 / "steamapps" / "appmanifest_70.acf").write_text(_acf(70, "Half-Life"))
    (lib2 / "steamapps" / "appmanifest_999.acf").write_text('"AppState" { "appid" ')  # corrupt

    (steam / "config").mkdir()
    (steam / "config" / "loginusers.vdf").write_text(
        '"users"\n{\n\t"76561197960287930"\n\t{\n\t\t"AccountName"\t"gabe"\n'
        '\t\t"PersonaName"\t"Gabe"\n\t\t"MostRecent"\t"1"\n\t}\n}\n'
    )
    grid = steam / "userdata" / "22202" / "config" / "grid"
    grid.mkdir(parents=True)
    (grid / "620p.png").write_bytes(PNG_1X1)
    (grid.parent / "shortcuts.vdf").write_bytes(_shortcuts_vdf())
    (steam / "userdata" / "0").mkdir()
    (steam / "userdata" / "notanumber").mkdir()
    cache = steam / "appcache" / "librarycache"
    cache.mkdir(parents=True)
    (cache / "400_library_600x900.jpg").write_bytes(PNG_1X1)
    return steam
