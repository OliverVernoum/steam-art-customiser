import httpx
import pytest

from steamart.apply import (MAX_IMAGE_BYTES, SteamRunningError, UnsupportedImage,
                            apply_image, download, sniff)
from steamart.artnames import Art
from steamart.backup import BackupStore

PNG = b"\x89PNG\r\n\x1a\n" + b"data"
URL = "https://cdn2.steamgriddb.com/grid/x.png"


def test_apply_replaces_jpg_with_png_and_backs_it_up(tmp_path):
    grid = tmp_path / "grid"
    grid.mkdir()
    (grid / "440_hero.jpg").write_bytes(b"old")
    store = BackupStore(tmp_path / "b")
    path = apply_image(grid, 440, Art.HERO, PNG, store)
    assert path.name == "440_hero.png" and path.read_bytes() == PNG
    assert not (grid / "440_hero.jpg").exists()
    assert (tmp_path / "b" / "440" / "440_hero.jpg").read_bytes() == b"old"


def test_sniff():
    assert sniff(PNG) == ".png"
    assert sniff(b"\xff\xd8\xff\xe0") == ".jpg"
    for bad in (b"garbage", b"RIFF\0\0\0\0WEBPVP8 "):
        with pytest.raises(UnsupportedImage):
            sniff(bad)


def test_steam_running_raises_unless_forced(tmp_path):
    store = BackupStore(tmp_path / "b")
    with pytest.raises(SteamRunningError):
        apply_image(tmp_path / "grid", 440, Art.ICON, PNG, store, steam_running=lambda: True)
    apply_image(tmp_path / "grid", 440, Art.ICON, PNG, store, steam_running=lambda: True, force=True)
    assert (tmp_path / "grid" / "440_icon.png").exists()


def client(body=PNG, ctype="image/png"):
    return httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, content=body, headers={"content-type": ctype})))


def test_download_ok():
    assert download(URL, client()) == PNG


@pytest.mark.parametrize("url", ["http://cdn2.steamgriddb.com/x.png", "https://evil.com/x.png",
                                 "https://steamgriddb.com.evil.com/x.png"])
def test_download_rejects_bad_urls(url):
    with pytest.raises(ValueError):
        download(url, client())


def test_download_rejects_big_and_non_image():
    with pytest.raises(UnsupportedImage):
        download(URL, client(body=PNG + b"x" * MAX_IMAGE_BYTES))
    with pytest.raises(UnsupportedImage):
        download(URL, client(ctype="text/html"))
