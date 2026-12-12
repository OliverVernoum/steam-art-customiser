import json

import pytest

from steamart import backup
from steamart.apply import apply_image
from steamart.artnames import Art
from steamart.backup import BackupError, BackupStore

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


@pytest.mark.parametrize("text", ["", "{not json", "[]", '{"440": {"CAPSULE": "x"}}', '{"abc": {}}',
                                  '{"440": {"NOPE": {}}}', '{"440": {"CAPSULE": {"written": "440p.png"}}}',
                                  '{"440": {"CAPSULE": {"written": [1]}}}', '{"440": {"CAPSULE": {"x": []}}}'])
def test_damaged_manifest_refused_before_any_change(tmp_path, text):
    grid, store = setup(tmp_path)
    (grid / "440p.jpg").write_bytes(b"user's own")
    store.root.mkdir()
    store.manifest_path.write_text(text)
    for action in (lambda: apply_image(grid, APP, Art.CAPSULE, PNG, store), store.games,
                   lambda: store.revert(grid, APP), lambda: store.revert_all(grid)):
        with pytest.raises(BackupError, match="damaged"):
            action()
    assert issubclass(BackupError, OSError)  # so `except OSError` in the UI shows it
    assert [p.name for p in grid.iterdir()] == ["440p.jpg"]
    assert store.manifest_path.read_text() == text  # never replaced by an empty manifest
    assert [p.name for p in store.root.iterdir()] == ["manifest.json"]


def test_huge_manifest_refused(tmp_path, monkeypatch):
    grid, store = setup(tmp_path)
    store.root.mkdir()
    store.manifest_path.write_text("{}" + " " * 100)
    monkeypatch.setattr(backup, "MAX_MANIFEST_BYTES", 50)
    with pytest.raises(BackupError):
        store.games()


def test_revert_never_deletes_through_a_link(tmp_path):
    grid, store = setup(tmp_path)
    apply_image(grid, APP, Art.CAPSULE, PNG, store)
    (grid / "999p.png").write_bytes(b"other game")
    (grid / "440p.png").unlink()
    (grid / "440p.png").symlink_to("999p.png")
    store.revert(grid, APP)
    assert (grid / "999p.png").read_bytes() == b"other game"


def test_backup_replaces_link_planted_in_backup_folder(tmp_path):
    grid, store = setup(tmp_path)
    victim = tmp_path / "victim.txt"
    victim.write_text("precious")
    (grid / "440p.jpg").write_bytes(b"original")
    (store.root / "440").mkdir(parents=True)
    (store.root / "440" / "440p.jpg").symlink_to(victim)
    apply_image(grid, APP, Art.CAPSULE, PNG, store)
    assert victim.read_text() == "precious"
    assert (store.root / "440" / "440p.jpg").read_bytes() == b"original"


def test_hand_added_file_restored_on_revert(tmp_path):
    grid, store = setup(tmp_path)
    apply_image(grid, APP, Art.CAPSULE, PNG, store)  # no original
    (grid / "440p.jpg").write_bytes(b"hand")  # the user adds their own art later
    apply_image(grid, APP, Art.CAPSULE, PNG + b"2", store)  # removes it, keeping a copy in extra/
    assert not (grid / "440p.jpg").exists()
    store.revert(grid, APP)
    assert [p.name for p in grid.iterdir()] == ["440p.jpg"]
    assert (grid / "440p.jpg").read_bytes() == b"hand"
    assert not (store.root / "440" / "extra" / "440p.jpg").exists()  # copy dropped once restored


def test_revert_all_loads_and_saves_once(tmp_path, monkeypatch):
    grid, store = setup(tmp_path)
    for appid in (1, 2, 3):
        apply_image(grid, appid, Art.WIDE, PNG, store)
    calls = []
    for name in ("_load", "_save"):
        real = getattr(BackupStore, name)
        monkeypatch.setattr(BackupStore, name, lambda self, *a, real=real, name=name: calls.append(name) or real(self, *a))
    store.revert_all(grid)
    assert calls == ["_save"]  # the records were already in memory
    assert list(grid.iterdir()) == [] and store.games() == []


def test_records_reread_after_change_on_disk(tmp_path):
    grid, store = setup(tmp_path)
    assert store.games() == []
    apply_image(grid, APP, Art.CAPSULE, PNG, BackupStore(store.root))  # another store, same folder
    assert store.games() == [APP]


def test_failed_backup_leaves_records_unchanged(tmp_path, monkeypatch):
    grid, store = setup(tmp_path)
    (grid / "440p.jpg").write_bytes(b"original")

    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(backup.shutil, "copy2", broken)
    with pytest.raises(OSError, match="disk full"):
        apply_image(grid, APP, Art.CAPSULE, PNG, store)
    assert store.games() == []  # the half-made record in memory was dropped
    assert (grid / "440p.jpg").read_bytes() == b"original"


def test_revert_never_copies_through_a_link_in_backups(tmp_path):
    grid, store = setup(tmp_path)
    (tmp_path / "secret").write_text("private key")
    (grid / "440p.jpg").write_bytes(b"original")
    apply_image(grid, APP, Art.CAPSULE, PNG, store)
    (store.root / "440" / "440p.jpg").unlink()
    (store.root / "440" / "440p.jpg").symlink_to(tmp_path / "secret")
    store.revert(grid, APP)
    assert list(grid.iterdir()) == []  # the link was skipped, the secret not copied into grid
