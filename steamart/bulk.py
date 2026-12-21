"""Bulk auto-apply: give every game that is missing art SteamGridDB's top-rated asset.

Two phases so the user stays in control:
  plan()  - dry run: only asks SteamGridDB what it *would* apply, writes nothing.
  run()   - downloads and applies the planned assets (backups happen inside apply_image).
Both take `cancelled()` and `progress(done, total)` callbacks so the UI can show a bar and a Cancel button.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from . import apply, artnames, sgdb
from .artnames import Art
from .backup import BackupStore
from .steam.library import Game

# Static art: plain PNG/JPEG, which Steam reads natively.
DEFAULT_MIMES = {Art.CAPSULE: ("image/png", "image/jpeg"), Art.WIDE: ("image/png", "image/jpeg"),
                 Art.HERO: ("image/png", "image/jpeg"), Art.LOGO: ("image/png",), Art.ICON: ("image/png",)}
# Animated art on SteamGridDB is mostly WebP (apply saves it as .png). Icons can't be WebP there.
ANIMATED_MIMES = {art: (*m, "image/webp") if art is not Art.ICON else m for art, m in DEFAULT_MIMES.items()}


@dataclass
class Job:
    game: Game
    art: Art
    asset: dict | None = None  # chosen by plan(); None means nothing suitable was found
    error: str = ""
    done: bool = False


def missing(games: list[Game], grid: Path, arts: list[Art], steam: Path | None = None) -> list[Job]:
    """One job per (game, art type) that has no custom art yet.

    With `steam`, slots where Steam's own cached art exists are skipped too (no art at all).
    """
    return [Job(g, a) for g in games for a in arts if not artnames.existing(grid, g.appid, a)
            and not (steam and artnames.steam_default(steam, g.appid, a))]


def plan(jobs: list[Job], client: sgdb.Client, filters: dict[Art, dict] | None = None,
         cancelled: Callable[[], bool] = lambda: False,
         progress: Callable[[int, int], None] = lambda done, total: None) -> list[Job]:
    """Dry run. `filters` maps an Art type to keyword filters for client.assets()."""
    filters = filters or {}
    game_ids: dict[str, int | None] = {}  # non-Steam name -> SGDB game id, so we search once per game
    for i, job in enumerate(jobs):
        if cancelled():
            break
        options = {"types": ("static",), **filters.get(job.art, {})}  # default: static only
        options.setdefault("mimes", (ANIMATED_MIMES if "animated" in options["types"] else DEFAULT_MIMES)[job.art])
        try:
            if job.game.kind == "steam":
                assets = client.assets(job.art, steam_appid=job.game.appid, **options)
            else:
                if job.game.name not in game_ids:
                    results = client.search(job.game.name)
                    # shortcut: trusts SGDB's first search hit; the per-game browser lets the user pick
                    game_ids[job.game.name] = results[0]["id"] if results else None
                if game_ids[job.game.name] is None:
                    job.error = "no SteamGridDB match for this name"
                    continue
                assets = client.assets(job.art, game_id=game_ids[job.game.name], **options)
            job.asset = sgdb.top(assets)
            if job.asset is None:
                job.error = "no art matches the filters"
        except sgdb.InvalidKeyError:
            raise  # every later request would fail too: stop and tell the user
        except (sgdb.SGDBError, TypeError, KeyError, ValueError) as e:  # one malformed entry must not stop the plan
            job.error = str(e) or type(e).__name__
        finally:
            progress(i + 1, len(jobs))
    return jobs


def run(jobs: list[Job], http: httpx.Client, grid: Path, store: BackupStore,
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[int, int], None] = lambda done, total: None,
        steam_running: Callable[[], bool] = lambda: False) -> list[Job]:
    """Apply every planned job. One failure is recorded on its job and the batch carries on.

    Raises SteamRunningError before any download if steam_running() is true; the UI asks the user and
    calls run() again with steam_running=lambda: False (done jobs are skipped).
    """
    todo = [j for j in jobs if j.asset and not j.done]
    if todo and steam_running():  # ask once, before anything is downloaded
        raise apply.SteamRunningError("Steam is running and may not pick up the new art")
    for i, job in enumerate(todo):
        if cancelled():
            break
        try:
            data = apply.download(job.asset["url"], http)
            apply.apply_image(grid, job.game.appid, job.art, data, store, force=True)  # Steam was checked above
            job.done = True
        except Exception as e:  # network, bad image, disk: record and continue with the next game
            job.error = f"{type(e).__name__}: {e}"
        finally:
            progress(i + 1, len(todo))
    return jobs
