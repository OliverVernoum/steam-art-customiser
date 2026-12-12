import sys
import types
from pathlib import Path

import pytest

from steamart.steam import paths
from tests.fakesteam import make_fake_steam


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("STEAMART_STEAM_PATH", raising=False)


def test_env_override(tmp_path, monkeypatch):
    steam = make_fake_steam(tmp_path)
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(steam))
    assert paths.find_steam() == steam.resolve()


def test_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert paths.find_steam() is None
    (tmp_path / ".local" / "share" / "Steam" / "steamapps").mkdir(parents=True)
    assert paths.find_steam() == (tmp_path / ".local" / "share" / "Steam").resolve()


def test_darwin(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    s = tmp_path / "Library" / "Application Support" / "Steam"
    (s / "userdata").mkdir(parents=True)
    assert paths.find_steam() == s.resolve()


def _fake_winreg(monkeypatch, value=None):
    class Key:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    mod = types.ModuleType("winreg")
    mod.HKEY_CURRENT_USER = 1

    def open_key(*a):
        if value is None:
            raise OSError("no key")
        return Key()

    mod.OpenKey = open_key
    mod.QueryValueEx = lambda key, name: (value, 1)
    monkeypatch.setitem(sys.modules, "winreg", mod)
    monkeypatch.setattr(sys, "platform", "win32")


def test_windows_registry(tmp_path, monkeypatch):
    steam = make_fake_steam(tmp_path)
    _fake_winreg(monkeypatch, str(steam))
    assert paths.find_steam() == steam.resolve()


def test_windows_oserror_fallback(tmp_path, monkeypatch):
    _fake_winreg(monkeypatch, None)
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    assert paths.find_steam() is None
    (tmp_path / "Steam" / "steamapps").mkdir(parents=True)
    assert paths.find_steam() == (tmp_path / "Steam").resolve()


def test_list_accounts(tmp_path):
    steam = make_fake_steam(tmp_path)
    (steam / "userdata" / "5").mkdir()
    accts = paths.list_accounts(steam)
    assert [(a.id3, a.name) for a in accts] == [("22202", "Gabe"), ("5", "Unknown account 5")]
    assert accts[0].grid_dir == steam / "userdata" / "22202" / "config" / "grid"


def test_list_accounts_no_loginusers(tmp_path):
    (tmp_path / "userdata" / "7").mkdir(parents=True)
    assert [a.id3 for a in paths.list_accounts(tmp_path)] == ["7"]


def test_linux_snap(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    snap = tmp_path / "snap" / "steam" / "common" / ".local" / "share" / "Steam"
    (snap / "steamapps").mkdir(parents=True)
    assert paths.find_steam() == snap.resolve()


def test_steamos_flatpak_and_symlink(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    fp = tmp_path / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam"
    (fp / "userdata").mkdir(parents=True)
    assert paths.find_steam() == fp.resolve()
    native = tmp_path / ".local" / "share" / "Steam"
    (native / "steamapps").mkdir(parents=True)
    (tmp_path / ".steam").mkdir()
    (tmp_path / ".steam" / "steam").symlink_to(native)  # SteamOS: ~/.steam/steam -> native install
    assert paths.find_steam() == native.resolve()


def test_remembered_path_after_env(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(paths.sys, "platform", "linux")  # not the real registry / Program Files Steam on a Windows PC
    picked = make_fake_steam(tmp_path / "picked")
    assert paths.find_steam(picked) == picked.resolve()
    assert paths.find_steam(str(tmp_path / "nothing-here")) is None  # a stale remembered path is skipped
    env = make_fake_steam(tmp_path / "env")
    monkeypatch.setenv("STEAMART_STEAM_PATH", str(env))
    assert paths.find_steam(picked) == env.resolve()  # the env var still wins


def test_looks_like_steam(tmp_path):
    assert not paths.looks_like_steam(tmp_path)
    (tmp_path / "userdata").mkdir()
    assert paths.looks_like_steam(tmp_path)
