from steamart.steam.library import installed_games, library_folders
from tests.fakesteam import make_fake_steam


def test_installed_games(tmp_path):
    steam = make_fake_steam(tmp_path)
    games = installed_games(steam)
    assert [g.name for g in games] == ["Half-Life", "Portal", "Portal 2"]
    assert [g.appid for g in games] == [70, 400, 620]


def test_library_folders(tmp_path):
    steam = make_fake_steam(tmp_path)
    assert library_folders(steam) == [steam, tmp_path / "Library2"]


def test_skips_relative_and_missing(tmp_path):
    (tmp_path / "steamapps").mkdir()
    (tmp_path / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders" { "0" { "path" "relative" } "1" { "path" "/nonexistent/x" } }')
    assert library_folders(tmp_path) == [tmp_path]


def test_old_format(tmp_path):
    extra = tmp_path / "extra"
    extra.mkdir()
    (tmp_path / "steamapps").mkdir()
    (tmp_path / "steamapps" / "libraryfolders.vdf").write_text(
        f'"LibraryFolders" {{ "TimeNextStatsReport" "1234567" "ContentStatsID" "-99" "1" "{str(extra).replace(chr(92), chr(92) * 2)}" }}')  # VDF escapes backslashes, like Steam writes Windows paths
    assert library_folders(tmp_path) == [tmp_path, extra]


def test_skips_unc_paths(tmp_path):
    (tmp_path / "steamapps").mkdir()
    (tmp_path / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders" { "0" { "path" "\\\\\\\\evil\\\\share" } "1" { "path" "//evil/share" } }')
    assert library_folders(tmp_path) == [tmp_path]


def test_long_name_capped(tmp_path):
    (tmp_path / "steamapps").mkdir()
    (tmp_path / "steamapps" / "appmanifest_5.acf").write_text('"AppState" { "appid" "5" "name" "%s" }' % ("x" * 1000))
    assert len(installed_games(tmp_path)[0].name) == 300
