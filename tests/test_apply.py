import json
import sys
import threading

import httpx
import pytest

from steamart.apply import (MAX_IMAGE_BYTES, SteamRunningError, UnsupportedImage,
                            apply_image, download, sniff)
from steamart.artnames import Art, existing
from steamart.backup import BackupStore
from tests.animated_images import ANIMATED_WEBP, APNG, webp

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


def test_sniff_animated_and_webp():
    assert sniff(APNG) == ".png"
    # WebP is saved under a .png name, as SteamGridDB, Steam ROM Manager and SGDBoop do
    assert sniff(ANIMATED_WEBP) == ".png"
    assert sniff(webp(b"VP8L", b"\x2f" + b"\x00" * 4)) == ".png"  # static lossless
    assert sniff(ANIMATED_WEBP + b"\x00") == ".png"  # trailing padding is fine


@pytest.mark.parametrize("bad", [
    b"GIF89a\x01\x00\x01\x00",  # SteamGridDB doesn't take GIFs; Steam support unverified
    ANIMATED_WEBP[:-1],  # truncated: RIFF size says more than we have
    ANIMATED_WEBP[:15],
    b"RIFF" + ANIMATED_WEBP[4:8] + b"AVI " + ANIMATED_WEBP[12:],  # some other RIFF file
    webp(b"JUNK"),  # not a WebP bitstream chunk
    b"RIFF\x04\x00\x00\x00WEBPVP8X\x00\x00\x00\x00",  # RIFF size too small
])
def test_sniff_refuses_bad_and_unsupported(bad):
    with pytest.raises(UnsupportedImage):
        sniff(bad)


def test_apply_animated_webp_replaces_other_extensions(tmp_path):
    grid = tmp_path / "grid"
    grid.mkdir()
    (grid / "440p.jpg").write_bytes(b"old jpg")
    (grid / "440p.webp").write_bytes(b"old webp")
    store = BackupStore(tmp_path / "b")
    path = apply_image(grid, 440, Art.CAPSULE, ANIMATED_WEBP, store)
    assert path == grid / "440p.png" and path.read_bytes() == ANIMATED_WEBP
    assert [p.name for p in existing(grid, 440, Art.CAPSULE)] == ["440p.png"]
    assert (tmp_path / "b" / "440" / "440p.jpg").read_bytes() == b"old jpg"
    assert (tmp_path / "b" / "440" / "440p.webp").read_bytes() == b"old webp"
    store.revert(grid, 440)
    assert sorted(p.name for p in grid.iterdir()) == ["440p.jpg", "440p.webp"]


def test_apply_apng(tmp_path):
    path = apply_image(tmp_path / "grid", 440, Art.HERO, APNG, BackupStore(tmp_path / "b"))
    assert path.name == "440_hero.png" and path.read_bytes() == APNG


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
    with pytest.raises(ValueError) as err:
        download(url, client())
    assert url not in str(err.value) and "x.png" not in str(err.value)  # never echo the URL into the UI


def test_download_rejects_big_and_non_image():
    with pytest.raises(UnsupportedImage):
        download(URL, client(body=PNG + b"x" * MAX_IMAGE_BYTES))
    with pytest.raises(UnsupportedImage):
        download(URL, client(ctype="text/html"))


@pytest.mark.parametrize("name,points_at", [("440p.png", "999p.png"), ("440p.jpg", "../secret")])
def test_link_in_slot_refused_before_any_change(tmp_path, name, points_at):
    grid = tmp_path / "grid"
    grid.mkdir()
    (grid / "999p.png").write_bytes(b"other game")
    (tmp_path / "secret").write_bytes(b"private key")
    (grid / name).symlink_to(points_at)
    store = BackupStore(tmp_path / "b")
    with pytest.raises(ValueError):
        apply_image(grid, 440, Art.CAPSULE, PNG, store)
    assert sorted(p.name for p in grid.iterdir()) == sorted(["999p.png", name])
    assert (grid / "999p.png").read_bytes() == b"other game"
    assert (tmp_path / "secret").read_bytes() == b"private key"
    assert not (tmp_path / "b").exists()  # nothing backed up, nothing recorded


def test_concurrent_applies_keep_every_record(tmp_path):
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # switch threads very often, so a missing lock shows up
    try:
        race(tmp_path)
    finally:
        sys.setswitchinterval(old)


def race(tmp_path):
    for trial in range(50):
        grid = tmp_path / str(trial) / "grid"
        grid.mkdir(parents=True)
        (grid / "620p.png").write_bytes(b"orig capsule")
        (grid / "620_hero.png").write_bytes(b"orig hero")
        store = BackupStore(grid.parent / "b")
        start = threading.Barrier(3)

        def go(art, data):
            start.wait()
            apply_image(grid, 620, art, data, store)

        jobs = [(Art.CAPSULE, PNG), (Art.CAPSULE, b"\xff\xd8\xff" + b"jpg"), (Art.HERO, PNG)]
        threads = [threading.Thread(target=go, args=job) for job in jobs]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert set(json.loads(store.manifest_path.read_text())["620"]) == {"CAPSULE", "HERO"}
        assert len(existing(grid, 620, Art.CAPSULE)) == 1  # one capsule left, not two or none
        store.revert(grid, 620)
        assert sorted(p.name for p in grid.iterdir()) == ["620_hero.png", "620p.png"]
        assert (grid / "620p.png").read_bytes() == b"orig capsule"
        assert (grid / "620_hero.png").read_bytes() == b"orig hero"
