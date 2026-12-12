import binascii
import struct

from steamart.steam.shortcuts import long_id, read_shortcuts, shortcut_id, to_signed, to_unsigned

EXE = '"C:\\Games\\game.exe"'


def test_shortcut_id_matches_crc():
    expected = (binascii.crc32((EXE + "My Game").encode("utf-8")) & 0xFFFFFFFF) | 0x80000000
    assert shortcut_id(EXE, "My Game") == expected
    assert shortcut_id(EXE, "My Game") & 0x80000000


def test_long_id():
    s = shortcut_id(EXE, "My Game")
    assert long_id(s) >> 32 == s
    assert long_id(s) & 0xFFFFFFFF == 0x02000000


def test_signed_unsigned():
    assert to_unsigned(-1293947931) == 0xB2DFEBE5 == 3001019365
    assert to_signed(0xB2DFEBE5) == -1293947931


def _s(k, v):
    return b"\x01" + k + b"\x00" + v + b"\x00"


def _i(k, v):
    return b"\x02" + k + b"\x00" + struct.pack("<i", v)


def _build():
    e0 = b"\x00" + b"0\x00" + _i(b"appid", -1293947931) + _s(b"appname", b"A") + _s(b"exe", b"a.exe") + b"\x08"
    e1 = b"\x00" + b"1\x00" + _s(b"appname", b"My Game") + _s(b"exe", EXE.encode()) + b"\x08"
    return b"\x00shortcuts\x00" + e0 + e1 + b"\x08\x08"


def test_read_shortcuts(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "shortcuts.vdf").write_bytes(_build())
    games = read_shortcuts(tmp_path)
    assert [g.appid for g in games] == [3001019365, shortcut_id(EXE, "My Game")]
    assert games[0].name == "A" and games[0].kind == "shortcut" and games[0].installed


def test_missing_and_corrupt(tmp_path):
    assert read_shortcuts(tmp_path) == []
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "shortcuts.vdf").write_bytes(b"\x00shortcuts\x00\x01garbage")
    assert read_shortcuts(tmp_path) == []


def test_long_appname_capped_but_id_uses_full_name(tmp_path):
    name = "n" * 1000
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "shortcuts.vdf").write_bytes(
        b"\x00shortcuts\x00\x000\x00" + _s(b"AppName", name.encode()) + _s(b"Exe", EXE.encode()) + b"\x08\x08\x08")
    g = read_shortcuts(tmp_path)[0]
    assert len(g.name) == 300 and g.appid == shortcut_id(EXE, name)
