"""Presets: filters, JSON round trip, and an untrusted presets file."""
import json

import pytest

from steamart import presets
from steamart.artnames import Art
from steamart.presets import Preset


def write(path, presets_list, version=1):
    path.write_text(json.dumps({"version": version, "presets": presets_list}))


def raw(**kw):
    return {"name": "Mine", "arts": ["CAPSULE"], "styles": {}, "dimensions": {}, "types": "static",
            "nsfw": False, "humor": True, "installed_only": True, **kw}


def test_default_path_uses_app_data():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)  # never the real app data folder
    assert presets.default_path().name == "presets.json"


def test_filters_for_each_builtin():
    by_name = {p.name: p for p in presets.BUILTIN}
    assert presets.filters_for(by_name["Default"], Art.CAPSULE) == {"nsfw": "false", "humor": "any",
                                                                    "types": ("static",)}
    clean = by_name["Clean (no logo grids)"]
    assert presets.filters_for(clean, Art.WIDE)["styles"] == ("no_logo",)
    assert presets.filters_for(clean, Art.LOGO)["styles"] == ("official",)
    assert "styles" not in presets.filters_for(clean, Art.HERO)
    assert presets.filters_for(by_name["Material"], Art.HERO)["styles"] == ("material",)
    assert presets.filters_for(by_name["Blurred heroes"], Art.HERO)["styles"] == ("blurred",)
    vertical = by_name["Vertical capsules only"]
    assert vertical.arts == (Art.CAPSULE,)
    assert presets.filters_for(vertical, Art.CAPSULE)["dimensions"] == ("600x900",)
    assert all(p.builtin for p in presets.BUILTIN)


def test_filters_for_flags():
    p = Preset("x", types="both", nsfw=True, humor=False)
    assert presets.filters_for(p, Art.HERO) == {"nsfw": "any", "humor": "false", "types": ("static", "animated")}


def test_round_trip_saves_only_user_presets(tmp_path):
    path = tmp_path / "sub" / "presets.json"
    mine = Preset("Mine", (Art.HERO, Art.LOGO), {Art.HERO: "blurred"}, {Art.HERO: "1920x620"}, "both", True, False,
                  False)
    presets.save(path, [*presets.BUILTIN, mine])
    assert len(json.loads(path.read_text())["presets"]) == 1
    assert presets.load(path) == [*presets.BUILTIN, mine]
    presets.delete(path, "Mine")
    assert presets.load(path) == presets.BUILTIN
    assert list(path.parent.iterdir()) == [path]  # no temp files left behind


def test_missing_or_garbage_file_gives_builtins(tmp_path):
    assert presets.load(tmp_path / "none.json") == presets.BUILTIN
    (tmp_path / "bad.json").write_text("{not json")
    assert presets.load(tmp_path / "bad.json") == presets.BUILTIN
    (tmp_path / "deep.json").write_text("[" * 100000)
    assert presets.load(tmp_path / "deep.json") == presets.BUILTIN


def test_huge_file_ignored(tmp_path):
    path = tmp_path / "p.json"
    write(path, [raw(name="x" * 1_100_000)])
    assert presets.load(path) == presets.BUILTIN


def test_wrong_version_or_shape_ignored(tmp_path):
    path = tmp_path / "p.json"
    write(path, [raw()], version=2)
    assert presets.load(path) == presets.BUILTIN
    path.write_text(json.dumps({"version": 1, "presets": {"a": 1}}))
    assert presets.load(path) == presets.BUILTIN
    path.write_text("[]")
    assert presets.load(path) == presets.BUILTIN


@pytest.mark.parametrize("bad", [
    raw(styles={"CAPSULE": "bogus"}), raw(styles={"HERO": "no_logo"}), raw(styles={"NOPE": "material"}),
    raw(arts=["NOPE"]), raw(arts=[]), raw(arts=["HERO", "HERO"]), raw(arts="CAPSULE"),
    raw(dimensions={"LOGO": "600x900"}), raw(dimensions={"CAPSULE": "1x1"}), raw(types="gif"),
    raw(nsfw="yes"), raw(humor=1), raw(name=""), raw(name="x" * 61), raw(name=5), "text", 7, None,
    {"name": "no other keys"}])
def test_invalid_presets_skipped_but_good_ones_kept(tmp_path, bad):
    path = tmp_path / "p.json"
    write(path, [bad, raw(name="Good")])
    assert [p.name for p in presets.load(path)[len(presets.BUILTIN):]] == ["Good"]


def test_builtin_name_clash_is_renamed(tmp_path):
    path = tmp_path / "p.json"
    write(path, [raw(name="Default"), raw(name="Default"), raw(name="Mine"), raw(name="Mine")])
    names = [p.name for p in presets.load(path)[len(presets.BUILTIN):]]
    assert names == ["Default (custom)", "Mine"]  # duplicates dropped


def test_save_refuses_symlink(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("keep")
    link = tmp_path / "presets.json"
    link.symlink_to(target)
    with pytest.raises(OSError):
        presets.save(link, [Preset("Mine")])
    assert target.read_text() == "keep"
    assert presets.load(link) == presets.BUILTIN  # and a link is never read either
