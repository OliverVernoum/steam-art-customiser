import json
import zipfile

import pytest

from steamart import artpack
from steamart.artnames import Art
from steamart.artpack import ArtPackError, export_pack, import_pack, match, read_pack
from steamart.backup import BackupError, BackupStore
from steamart.steam.library import Game
from tests.animated_images import ANIMATED_WEBP, APNG

PNG = b"\x89PNG\r\n\x1a\n" + b"png data"
JPG = b"\xff\xd8\xff\xe0" + b"jpg data"
WEBP = b"RIFF\0\0\0\0WEBPVP8 "


def load(pack):
    with zipfile.ZipFile(pack) as zf:
        files = {i.filename: zf.read(i) for i in zf.infolist()}
    return json.loads(files.pop("manifest.json")), files


def save(pack, manifest, files):
    with zipfile.ZipFile(pack, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        zf.writestr("manifest.json", manifest if isinstance(manifest, bytes) else json.dumps(manifest))


def snapshot(root):
    return {p for p in root.rglob("*")}


@pytest.fixture
def pack(tmp_path):
    """A valid one-image pack: 440's capsule as art/0.png."""
    grid = tmp_path / "src"
    grid.mkdir()
    (grid / "440p.png").write_bytes(PNG)
    path = tmp_path / "pack.zip"
    assert export_pack(path, grid, [Game(440, "Team Fortress 2")]) == 1
    return path


def test_round_trip(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "440p.png").write_bytes(PNG)
    (src / "440_hero.jpg").write_bytes(JPG)
    (src / "440_icon.webp").write_bytes(WEBP)  # skipped: damaged WebP
    (src / "440.png").write_bytes(b"not an image")  # skipped: sniffed, not trusted by name
    (tmp_path / "secret.png").write_bytes(PNG)
    (src / "440_logo.png").symlink_to(tmp_path / "secret.png")  # skipped: links are never followed
    (src / "3000000001_logo.png").write_bytes(PNG)
    (src / "3000000001.json").write_text("{}")  # logo position: per-user, not exported
    exporter = [Game(440, "Team Fortress 2"), Game(3000000001, "My Emulator", "shortcut")]
    path = tmp_path / "pack.zip"
    seen = []
    assert export_pack(path, src, exporter, progress=lambda d, t: seen.append((d, t))) == 3
    assert seen[-1] == (2, 2)
    with zipfile.ZipFile(path) as zf:
        assert sorted(zf.namelist()) == ["art/0.png", "art/1.jpg", "art/2.png", "manifest.json"]

    entries = read_pack(path)
    assert {(e.appid, e.art, e.kind) for e in entries} == {
        (440, Art.CAPSULE, "steam"), (440, Art.HERO, "steam"), (3000000001, Art.LOGO, "shortcut")}

    # Importer: the same Steam game, and the shortcut under a different id (different exe path).
    importer = [Game(440, "TF2"), Game(3555555555, "  my emulator ", "shortcut"), Game(570, "Dota 2")]
    pairs = match(entries, importer)
    assert {(e.art, g.appid) for e, g in pairs} == {
        (Art.CAPSULE, 440), (Art.HERO, 440), (Art.LOGO, 3555555555)}

    grid = tmp_path / "grid"
    grid.mkdir()
    (grid / "440p.jpg").write_bytes(b"theirs")
    store = BackupStore(tmp_path / "backups")
    results = import_pack(path, pairs, grid, store)
    assert [err for _, _, err in results] == [None, None, None]
    assert (grid / "440p.png").read_bytes() == PNG and not (grid / "440p.jpg").exists()
    assert (grid / "440_hero.jpg").read_bytes() == JPG
    assert (grid / "3555555555_logo.png").read_bytes() == PNG
    assert (tmp_path / "backups" / "440" / "440p.jpg").read_bytes() == b"theirs"
    assert store.games() == [440, 3555555555]


def test_match_unknown_and_ambiguous(pack):
    shortcut = artpack.PackEntry(1, "Emu", "shortcut", Art.ICON, "art/9.png", 5)
    entries = read_pack(pack) + [shortcut]
    games = [Game(2, "emu", "shortcut"), Game(3, "EMU", "shortcut"), Game(440, "TF2", "shortcut")]
    # 440 is a shortcut here, not the Steam game; two shortcuts are called "emu": don't guess.
    assert [g for _, g in match(entries, games)] == [None, None]


def test_nothing_to_export(tmp_path):
    (tmp_path / "grid").mkdir()
    with pytest.raises(ArtPackError):
        export_pack(tmp_path / "pack.zip", tmp_path / "grid", [Game(440, "TF2")])
    assert list(tmp_path.iterdir()) == [tmp_path / "grid"]  # no pack, no temp file left


def test_export_refuses_symlink_destination(tmp_path):
    grid = tmp_path / "grid"
    grid.mkdir()
    (grid / "440p.png").write_bytes(PNG)
    dest = tmp_path / "pack.zip"
    dest.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ArtPackError):
        export_pack(dest, grid, [Game(440, "TF2")])
    assert not (tmp_path / "elsewhere").exists()


def entry_edit(key, value):
    def edit(m, files):
        m["entries"][0][key] = value
    return edit


def add_member(name):
    def edit(m, files):
        m["entries"][0]["member"] = name
        files[name] = files["art/0.png"]  # really in the zip, so only the name check can stop it
    return edit


def duplicate_slot(m, files):
    m["entries"].append(dict(m["entries"][0], member="art/1.png"))
    files["art/1.png"] = files["art/0.png"]


BAD_MANIFESTS = {
    "path traversal": add_member("../../evil.png"),
    "absolute member": add_member("/tmp/evil.png"),
    "member with newline": add_member("art/0.png\n"),
    "member not in zip": entry_edit("member", "art/7.png"),
    "header size mismatch": entry_edit("size", len(PNG) - 1),
    "size zero": entry_edit("size", 0),
    "size over image limit": entry_edit("size", 20 * 1024 * 1024 + 1),
    "appid bool": entry_edit("appid", True),
    "appid zero": entry_edit("appid", 0),
    "appid too big": entry_edit("appid", 2**32),
    "appid string": entry_edit("appid", "440"),
    "name too long": entry_edit("name", "x" * 301),
    "bad kind": entry_edit("kind", "dlc"),
    "unhashable kind": entry_edit("kind", ["steam"]),
    "bad art": entry_edit("art", "BANNER"),
    "bad sha256": entry_edit("sha256", "abc"),
    "extra key": entry_edit("path", "x"),
    "entry not a dict": lambda m, f: m.update(entries=["x"]),
    "entries not a list": lambda m, f: m.update(entries={}),
    "wrong version": lambda m, f: m.update(version=2),
    "version bool": lambda m, f: m.update(version=True),
    "wrong format": lambda m, f: m.update(format="other"),
    "duplicate entries": lambda m, f: m["entries"].append(m["entries"][0]),
    "duplicate slot": duplicate_slot,
}


@pytest.mark.parametrize("edit", BAD_MANIFESTS.values(), ids=BAD_MANIFESTS.keys())
def test_bad_manifest_rejected(pack, edit):
    m, files = load(pack)
    edit(m, files)
    save(pack, m, files)
    with pytest.raises(ArtPackError):
        read_pack(pack)


@pytest.mark.parametrize("raw", [b"{not json", b"\xff\xfe\x00", b"[" * 100000, b"[]"])
def test_bad_json(pack, raw):
    _, files = load(pack)
    save(pack, raw, files)
    with pytest.raises(ArtPackError):
        read_pack(pack)


def test_not_a_zip_and_no_manifest(tmp_path):
    path = tmp_path / "pack.zip"
    path.write_bytes(b"hello")
    with pytest.raises(ArtPackError, match="not a zip"):
        read_pack(path)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("art/0.png", PNG)
    with pytest.raises(ArtPackError, match="no manifest"):
        read_pack(path)


@pytest.mark.parametrize("limit, value", [("MAX_PACK_BYTES", 10), ("MAX_ENTRIES", 0),
                                          ("MAX_TOTAL_UNCOMPRESSED", len(PNG) - 1), ("MAX_MANIFEST_BYTES", 10)])
def test_limits(pack, monkeypatch, limit, value):
    monkeypatch.setattr(artpack, limit, value)  # the real limits are too big to build in a test
    with pytest.raises(ArtPackError):
        read_pack(pack)


def test_encrypted_member_rejected(pack):
    m, files = load(pack)
    with zipfile.ZipFile(pack, "w") as zf:
        zf.writestr("art/0.png", files["art/0.png"])
        zf.getinfo("art/0.png").flag_bits |= 0x1  # written into the central directory on close
        zf.writestr("manifest.json", json.dumps(m))
    with pytest.raises(ArtPackError, match="encrypted"):
        read_pack(pack)


def import_one(tmp_path, pack):
    grid = tmp_path / "grid"
    return import_pack(pack, match(read_pack(pack), [Game(440, "TF2")]), grid, BackupStore(tmp_path / "b")), grid


@pytest.mark.parametrize("data", [b"garbage", WEBP])
def test_non_image_recorded_and_skipped(tmp_path, pack, data):
    import hashlib
    m, files = load(pack)
    files["art/0.png"] = data
    m["entries"][0].update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    save(pack, m, files)
    [(_, _, err)], grid = import_one(tmp_path, pack)
    assert err and not grid.exists()


def test_sha256_mismatch(tmp_path, pack):
    m, files = load(pack)
    m["entries"][0]["sha256"] = "0" * 64
    save(pack, m, files)
    [(_, _, err)], grid = import_one(tmp_path, pack)
    assert "checksum" in err and not grid.exists()


def test_zip_bomb_lying_header(tmp_path, pack):
    """The zip header and manifest both claim 10 bytes, but the member really holds much more."""
    m, files = load(pack)
    big = PNG + b"\0" * 100_000
    m["entries"][0].update(size=10)
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("art/0.png", big)
        zf.getinfo("art/0.png").file_size = 10  # the lie goes into the central directory on close
        zf.writestr("manifest.json", json.dumps(m))
    [(_, _, err)], grid = import_one(tmp_path, pack)
    assert err and not grid.exists()


def test_import_writes_only_inside_grid_and_backups(tmp_path, pack):
    m, files = load(pack)
    files["../../evil.png"] = PNG  # members the manifest doesn't list are ignored, never extracted
    files["/tmp/evil.png"] = PNG
    save(pack, m, files)
    before = snapshot(tmp_path)
    [(_, _, err)], grid = import_one(tmp_path, pack)
    assert err is None
    new = snapshot(tmp_path) - before
    assert new and all(p.is_relative_to(grid) or p.is_relative_to(tmp_path / "b") for p in new)
    assert not (tmp_path.parent / "evil.png").exists()


def test_import_stops_on_backup_error(tmp_path, pack):
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "manifest.json").write_text("garbage")
    with pytest.raises(BackupError):
        import_one(tmp_path, pack)


def test_import_cancel_and_unmatched(tmp_path, pack):
    entries = read_pack(pack)
    grid = tmp_path / "grid"
    store = BackupStore(tmp_path / "b")
    assert import_pack(pack, [(entries[0], None)], grid, store) == []
    assert import_pack(pack, match(entries, [Game(440, "TF2")]), grid, store, cancelled=lambda: True) == []
    assert not grid.exists()


def test_round_trip_animated(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "440p.png").write_bytes(ANIMATED_WEBP)  # how apply (and SteamGridDB's tools) store WebP
    (src / "440_hero.webp").write_bytes(ANIMATED_WEBP)  # a hand-placed .webp is exported as .png too
    (src / "440_logo.png").write_bytes(APNG)
    path = tmp_path / "pack.zip"
    assert export_pack(path, src, [Game(440, "Team Fortress 2")]) == 3
    with zipfile.ZipFile(path) as zf:
        assert sorted(zf.namelist()) == ["art/0.png", "art/1.png", "art/2.png", "manifest.json"]
    grid = tmp_path / "grid"
    results = import_pack(path, match(read_pack(path), [Game(440, "TF2")]), grid, BackupStore(tmp_path / "b"))
    assert [err for _, _, err in results] == [None, None, None]
    assert sorted(p.name for p in grid.iterdir()) == ["440_hero.png", "440_logo.png", "440p.png"]
    assert (grid / "440p.png").read_bytes() == ANIMATED_WEBP and (grid / "440_logo.png").read_bytes() == APNG
    assert (grid / "440_hero.png").read_bytes() == ANIMATED_WEBP
