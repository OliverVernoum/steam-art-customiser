import json

from steamart.apply import apply_image
from steamart.artnames import Art
from steamart.backup import BackupStore

PNG = b"\x89PNG\r\n\x1a\n" + b"new"
APP = 440


def setup(tmp_path):
    grid = tmp_path / "grid"
    grid.mkdir()
    return grid, BackupStore(tmp_path / "backups")


def test_backup_keeps_first_original_only(tmp_path):
    grid, store = setup(tmp_path)
    (grid / "440p.jpg").write_bytes(b"original")
    apply_image(grid, APP, Art.CAPSULE, PNG, store)
    apply_image(grid, APP, Art.CAPSULE, PNG + b"2", store)
    assert (tmp_path / "backups" / "440" / "440p.jpg").read_bytes() == b"original"


def test_revert_restores_original_and_deletes_written(tmp_path):
    grid, store = setup(tmp_path)
    (grid / "440p.jpg").write_bytes(b"original")
    apply_image(grid, APP, Art.CAPSULE, PNG, store)
    apply_image(grid, APP, Art.HERO, PNG, store)
    store.revert(grid, APP)
    assert sorted(p.name for p in grid.iterdir()) == ["440p.jpg"]
    assert (grid / "440p.jpg").read_bytes() == b"original"
    assert store.games() == []


def test_revert_all(tmp_path):
    grid, store = setup(tmp_path)
    apply_image(grid, 1, Art.WIDE, PNG, store)
    apply_image(grid, 2, Art.ICON, PNG, store)
    assert store.games() == [1, 2]
    store.revert_all(grid)
    assert list(grid.iterdir()) == [] and store.games() == []


def test_logo_json_backed_up_and_restored(tmp_path):
    grid, store = setup(tmp_path)
    (grid / "440.json").write_text("{}")
    apply_image(grid, APP, Art.LOGO, PNG, store)
    (grid / "440.json").write_text('{"moved": 1}')
    store.revert(grid, APP)
    assert (grid / "440.json").read_text() == "{}"
    assert not (grid / "440_logo.png").exists()


def test_malicious_manifest_names_ignored(tmp_path):
    grid, store = setup(tmp_path)
    victim = tmp_path / "evil.png"
    victim.write_bytes(b"keep")
    (grid / "441p.png").write_bytes(b"other game")
    store.root.mkdir()
    store.manifest_path.write_text(json.dumps(
        {"440": {"CAPSULE": {"originals": ["../../evil.png"],
                             "written": ["../evil.png", "441p.png", "/etc/passwd"]}}}))
    assert store.revert(grid, APP) == []
    assert victim.read_bytes() == b"keep" and (grid / "441p.png").exists()


def test_hand_added_file_backed_up_before_delete(tmp_path):
    grid, store = setup(tmp_path)
    (grid / "440p.jpg").write_bytes(b"original")
    apply_image(grid, APP, Art.CAPSULE, PNG, store)
    (grid / "440p.jpg").write_bytes(b"hand")
    apply_image(grid, APP, Art.CAPSULE, PNG + b"2", store)
    assert (tmp_path / "backups" / "440" / "extra" / "440p.jpg").read_bytes() == b"hand"
    store.revert(grid, APP)
    assert (grid / "440p.jpg").read_bytes() == b"original"
