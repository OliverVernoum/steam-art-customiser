import pytest

from steamart.artnames import Art, existing, filename, steam_default
from tests.fakesteam import PNG_1X1, make_fake_steam


@pytest.mark.parametrize("art,expected", [
    (Art.CAPSULE, "620p.png"), (Art.WIDE, "620.png"), (Art.HERO, "620_hero.png"),
    (Art.LOGO, "620_logo.png"), (Art.ICON, "620_icon.png")])
def test_filename(art, expected):
    assert filename(620, art) == expected


@pytest.mark.parametrize("appid,ext", [(0, ".png"), (0x100000000, ".png"), (620, ".exe")])
def test_rejects(appid, ext):
    with pytest.raises(ValueError):
        filename(appid, Art.CAPSULE, ext)


def test_existing_and_defaults(tmp_path):
    steam = make_fake_steam(tmp_path)
    grid = steam / "userdata" / "22202" / "config" / "grid"
    assert existing(grid, 620, Art.CAPSULE) == [grid / "620p.png"]
    assert existing(grid, 400, Art.CAPSULE) == []
    assert steam_default(steam, 400).name == "400_library_600x900.jpg"
    assert steam_default(steam, 620) is None
    sub = steam / "appcache" / "librarycache" / "70"
    sub.mkdir()
    (sub / "library_600x900.jpg").write_bytes(PNG_1X1)
    assert steam_default(steam, 70) == sub / "library_600x900.jpg"


def test_existing_skips_links(tmp_path):
    (tmp_path / "999p.png").write_bytes(b"other game")
    (tmp_path / "123p.png").symlink_to(tmp_path / "999p.png")
    assert existing(tmp_path, 123, Art.CAPSULE) == []


def test_steam_default_newer_cache_names(tmp_path):
    steam = tmp_path
    sub = steam / "appcache" / "librarycache" / "1091500" / "abc123"
    sub.mkdir(parents=True)
    (sub / "library_capsule.jpg").write_bytes(PNG_1X1)
    (sub / "library_header.jpg").write_bytes(PNG_1X1)
    assert steam_default(steam, 1091500) == sub / "library_capsule.jpg"
    assert steam_default(steam, 1091500, Art.WIDE) == sub / "library_header.jpg"
    (sub / "library_600x900.jpg").write_bytes(PNG_1X1)
    assert steam_default(steam, 1091500) == sub / "library_600x900.jpg"  # the classic name still comes first


def test_steam_default_finds_old_style_png_logo(tmp_path):
    cache = tmp_path / "appcache" / "librarycache"
    cache.mkdir(parents=True)
    (cache / "620_logo.png").write_bytes(b"x")
    assert steam_default(tmp_path, 620, Art.LOGO) == cache / "620_logo.png"
