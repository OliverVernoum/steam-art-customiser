"""Animated grid tiles: only tiles in view download, at most MAX_PLAYING play, everything stops on leave."""
import time
from pathlib import Path

import httpx
import pytest
import shiboken6
from PySide6.QtCore import QSettings

from steamart.steam.library import Game
from steamart.ui import art_browser
from tests.test_art_browser import (CDN, TINY_WEBM, FakeFrame, app, fake_media, make, settle,  # noqa: F401
                                    video_assets, videos)

MAX = art_browser.MAX_PLAYING


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(art_browser, "_settings", lambda: QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))


def fifty(r):
    if r.url.path.startswith("/api/v2/grids/"):
        return httpx.Response(200, json={"success": True, "data": [
            {"id": i, "score": i, "url": f"{CDN}/grid/{i}.webp", "thumb": f"{CDN}/thumb/{i}.webm"}
            for i in range(1, 51)]})
    if r.url.path.startswith("/thumb/"):
        return httpx.Response(200, content=TINY_WEBM, headers={"Content-Type": "video/webm"})


def sync(dlg):
    """Let the debounce timer fire and the downloads it starts report back."""
    for _ in range(3):
        deadline = time.monotonic() + 2
        while dlg._sync_timer.isActive() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        settle(dlg)


def shown(tmp_path, handler=fifty, size=(900, 650)):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), handler)
    dlg.resize(*size)
    dlg.show()
    sync(dlg)
    return dlg


def frames(dlg):
    """One frame to every playing tile (each tile's first frame is never throttled)."""
    for _, sink in list(dlg._tile_players.values()):
        sink.videoFrameChanged.emit(FakeFrame(64, 32))
    sync(dlg)


def downloaded(dlg):
    return {int(u.rsplit("/", 1)[1].split(".")[0]) for u in videos(dlg)}


def red(item):
    return item.icon().pixmap(150, 150).toImage().pixelColor(20, 60).red() > 200


def test_only_tiles_in_view_download(tmp_path, fake_media):
    dlg = shown(tmp_path)
    visible = dlg._visible_tiles()
    assert 0 < len(visible) < 50
    assert downloaded(dlg) == set(visible) and len(videos(dlg)) == len(visible)  # once each


def test_hidden_dialog_downloads_nothing(tmp_path, fake_media):
    dlg, *_ = make(tmp_path, Game(620, "Portal 2"), fifty)
    sync(dlg)
    assert videos(dlg) == []


def test_player_cap_and_poster_for_every_tile_in_view(tmp_path, fake_media):
    dlg = shown(tmp_path, size=(900, 900))  # more animated tiles in view than MAX
    visible = dlg._visible_tiles()
    assert len(visible) > MAX
    assert list(dlg._tile_players) == visible[:MAX]
    for _ in range(-(-len(visible) // MAX)):  # one round per MAX tiles; how many fit in view depends on fonts/DPI
        frames(dlg)
        assert len(dlg._tile_players) <= MAX
    assert dlg._posters == set(visible)  # tiles over the cap got a still frame too
    assert all(red(dlg._anim[a]) for a in visible)
    assert list(dlg._tile_players) == visible[:MAX]  # then the first ones keep playing
    log = next(iter(dlg._tile_players.values()))[0].log
    assert ("loops", -1) in log and "audio" not in log and log[-1] == "play"  # looping, silent
    assert Path(dlg._tile_players[visible[0]][0].log[-2][1]).is_relative_to(tmp_path / "cache")  # the cached file


def test_scrolling_stops_and_starts_players(tmp_path, fake_media):
    dlg = shown(tmp_path)
    for _ in range(3):
        frames(dlg)
    first, seen = dict(dlg._tile_players), dlg._visible_tiles()
    dlg.results.verticalScrollBar().setValue(dlg.results.verticalScrollBar().maximum())
    sync(dlg)
    now = dlg._visible_tiles()
    assert now and not set(now) & set(first)
    assert set(dlg._tile_players) <= set(now) and dlg._tile_players
    for aid, (player, sink) in first.items():
        assert player.log[-2:] == ["stop", ("source", "")]  # file released
        assert red(dlg._anim[aid])  # scrolled-out tile keeps its last frame
        assert not shiboken6.isValid(player) and not shiboken6.isValid(sink)  # deleted, no leak
    assert downloaded(dlg) == set(seen) | set(now)  # the tiles skipped over were never fetched


def test_icon_updates_are_throttled(tmp_path, fake_media):
    dlg = shown(tmp_path)
    aid, (_, sink) = next(iter(dlg._tile_players.items()))
    sink.videoFrameChanged.emit(FakeFrame(64, 32))
    key = dlg._anim[aid].icon().cacheKey()
    sink.videoFrameChanged.emit(FakeFrame(64, 32))
    assert dlg._anim[aid].icon().cacheKey() == key
    time.sleep(2 / art_browser.TILE_FPS)  # Windows' clock ticks every ~15.6 ms, so leave margin
    sink.videoFrameChanged.emit(FakeFrame(64, 32))
    assert dlg._anim[aid].icon().cacheKey() != key


def test_toggle_off_means_no_video_downloads(tmp_path, fake_media):
    art_browser._settings().setValue(art_browser.ANIMATE_KEY, False)
    dlg = shown(tmp_path)
    assert not dlg.animate.isChecked() and videos(dlg) == [] and not dlg._tile_players
    assert dlg.results.item(0).text() == art_browser.ANIMATED_TEXT


def test_toggling_stops_players_and_is_remembered(tmp_path, fake_media):
    dlg = shown(tmp_path)
    frames(dlg)
    players = [p for p, _ in dlg._tile_players.values()]
    dlg.animate.setChecked(False)
    assert art_browser._settings().value(art_browser.ANIMATE_KEY, type=bool) is False
    assert not dlg._tile_players and all(p.log[-2:] == ["stop", ("source", "")] for p in players)
    assert not any(red(dlg._anim[a]) for a in dlg._visible_tiles())  # back to the plain tile
    count = len(videos(dlg))
    dlg.results.verticalScrollBar().setValue(dlg.results.verticalScrollBar().maximum())
    sync(dlg)
    assert len(videos(dlg)) == count
    dlg.animate.setChecked(True)
    sync(dlg)
    assert dlg._tile_players


def test_close_and_page_change_stop_everything(tmp_path, fake_media):
    dlg = shown(tmp_path)
    for leave in (lambda: dlg.tabs.setCurrentIndex(1), dlg.reject):
        sync(dlg)
        players = [p for p, _ in dlg._tile_players.values()]
        sinks = [(a, s) for a, (_, s) in dlg._tile_players.items()]
        assert players
        leave()
        assert not dlg._tile_players and not dlg._sync_timer.isActive()
        for aid, sink in sinks:  # a frame already on its way when the player stopped is dropped
            before = dlg._anim[aid].icon().cacheKey() if aid in dlg._anim else None
            sink.videoFrameChanged.emit(FakeFrame(64, 32))
            assert (dlg._anim[aid].icon().cacheKey() if aid in dlg._anim else None) == before
        assert all(p.log[-2:] == ["stop", ("source", "")] for p in players)
    dlg._sync_timer.start()  # nothing restarts after close
    sync(dlg)
    assert not dlg._tile_players


def test_no_multimedia_keeps_text_tiles(tmp_path, monkeypatch):
    monkeypatch.setattr(art_browser, "_media", lambda: None)
    dlg = shown(tmp_path)
    assert videos(dlg) == [] and dlg.results.item(0).text() == art_browser.ANIMATED_TEXT


def test_bad_clip_leaves_text_tile(tmp_path, fake_media):
    dlg = shown(tmp_path, lambda r: fifty(r) if r.url.path.startswith("/api/") else None)  # .webm answers a PNG
    assert videos(dlg) and not dlg._tile_players
    sync(dlg)
    assert len(videos(dlg)) == len(dlg._visible_tiles())  # not retried


def test_selected_tile_preview_reuses_the_cached_clip(tmp_path, fake_media):
    dlg = shown(tmp_path)
    count = len(videos(dlg))
    dlg.results.setCurrentRow(0)
    settle(dlg)
    assert dlg._player.log[-1] == "play" and len(videos(dlg)) == count


@pytest.mark.skipif(art_browser._media() is None, reason="QtMultimedia missing")
def test_real_webm_plays_in_tile(tmp_path):
    dlg = shown(tmp_path, video_assets)
    deadline = time.monotonic() + 10
    while 1 not in dlg._posters and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert dlg.results.item(0).icon().pixmap(150, 150).toImage().pixelColor(30, 30).red() > 200  # the clip is red
    dlg.reject()
    assert not dlg._tile_players
