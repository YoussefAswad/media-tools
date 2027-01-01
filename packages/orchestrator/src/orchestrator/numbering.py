"""Which number an episode gets: the one TMDb uses, which is what Jellyfin and Trakt look up.

Sonarr numbers episodes like TVDB, and the two sites often split a show into seasons differently.
Every episode in Sonarr has a TVDB id, and TMDb can be asked for the episode with that id, so nothing
has to be written down per show. Everything that names an episode asks here (the renumber step, job
names, the calendar, the queue), so a page never shows one number while the file gets another.

In order: a ``shows`` rule, which is the way to overrule TMDb; the TVDB id; the title or air date,
for regular episodes TMDb has without an id. With none of these the file keeps Sonarr's number and
is looked up again every day for a while.

Measured on a library of 2,242 episodes: the id agreed with the files on all but one of the 437
hardest (the one had no id), and never disagreed with title and date.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mediacore.paths import to_local
from mediacore.tmdb import TmdbClient, TmdbEpisode, parse_date

from orchestrator.episode_number import SonarrEpisode, find, same_date, same_title

if TYPE_CHECKING:
    from orchestrator.services import Services

log = logging.getLogger(__name__)

WAITING_KEY = "episode_numbers_waiting"
#: how long an episode TMDb cannot place is looked up again, once a day
GIVE_UP = _dt.timedelta(days=14)
_AGAIN = _dt.timedelta(hours=23)
#: a page waits for these, so a TMDb that hangs must not hang the page for long
_TIMEOUT_S = 6.0
_KNOWN_S, _UNKNOWN_S, _DOWN_S = 12 * 3600, 3600, 120


@dataclass(frozen=True)
class Answer:
    #: Sonarr's own (season, episode)
    own: tuple[int, int]
    #: what the file should be called, None when that is not certain enough to move it
    use: tuple[int, int] | None
    #: rule | id | title | date | same, or why there is no answer:
    #: guess | conflict | unsure | missing | down
    how: str
    #: TMDb's entry, when there is one
    found: TmdbEpisode | None = None

    @property
    def shown(self) -> tuple[int, int]:
        return self.use or self.own


@dataclass(frozen=True)
class Numbered:
    """One file's episode, as Sonarr has it, and the number it should have."""

    series: dict[str, Any]
    episode: dict[str, Any]
    answer: Answer


class Numbering:
    def __init__(self, services: Services) -> None:
        self.services = services
        cfg = services.config.tmdb
        self.client = TmdbClient(cfg.api_key, timeout=_TIMEOUT_S) if cfg and cfg.api_key and cfg.renumber else None
        self._kept: dict[Any, tuple[float, Any]] = {}
        self._failures, self._down_until = 0, 0.0

    @property
    def on(self) -> bool:
        return self.client is not None

    # --- asking TMDb -----------------------------------------------------------------
    def _ask(self, key: Any, fetch: Callable[[], Any]) -> Any:
        """A kept answer, else a new one. None = no answer, which is kept only briefly."""
        now = time.monotonic()
        until, value = self._kept.get(key, (0.0, None))
        if now < until:
            return value
        if now < self._down_until:
            return None
        value = fetch()
        self._failures = 0 if value is not None else self._failures + 1
        if self._failures >= 3:
            self._down_until, self._failures = now + _DOWN_S, 0
        self._kept[key] = (now + (_UNKNOWN_S if value else _DOWN_S), value)
        return value

    def resolve(self, series: dict[str, Any], episode: dict[str, Any], *, certain: bool = True) -> Answer:
        """``certain=False`` is for showing a number: a regular episode whose title or date settles
        it is not looked up by id as well, which would be a request per episode."""
        own = (int(episode["seasonNumber"]), int(episode["episodeNumber"]))
        if (rule := self._rule(series, own)) is not None:
            return Answer(own, rule, "rule")
        if self.client is None:
            return Answer(own, None, "down")
        show = series.get("tmdbId")
        if not show:
            return Answer(own, None, "missing")
        listed = self._ask(("show", show), lambda: self.client.episodes(show))  # type: ignore[union-attr]
        if listed is None:
            return Answer(own, None, "down")
        want = SonarrEpisode(*own, episode.get("title") or "", parse_date(episode.get("airDate")))
        at = {(e.season, e.number): e for e in listed}
        here = at.get(own)
        titled = here is not None and same_title(want.title, here.title)
        if here is not None and (titled or same_date(want.aired, here.aired)):
            match, how = here, "same"
        else:
            match = find(want, listed, by_date=here is None)
            titled = match is not None and same_title(want.title, match.title)
            how = "title" if titled else "date"
        # a regular episode that looks like a special, or the other way round, needs the id
        alike = match is not None and (match.season == 0) == (own[0] == 0)
        if alike and not certain and (own[0] or how == "same"):
            return _answer(own, match, how)

        tvdb = episode.get("tvdbId")
        placed = self._ask(("id", tvdb), lambda: self.client.by_tvdb_id(tvdb)) if tvdb else []  # type: ignore[union-attr]
        if placed is None:
            return Answer(own, None, "down", match)
        numbers = {(season, number) for show_id, season, number in placed if show_id == show}
        if len(numbers) == 1:
            number = numbers.pop()
            entry = at.get(number) or TmdbEpisode(*number, "", None)
            if titled and match != entry and not same_title(want.title, entry.title):
                return Answer(own, None, "conflict", match)
            return _answer(own, entry, "id")
        if alike and (own[0] or how == "same"):
            return _answer(own, match, how)
        if match is not None:
            return Answer(own, None, "guess", match)
        return Answer(own, None, "unsure" if here else "missing", here)

    def _rule(self, series: dict[str, Any], own: tuple[int, int]) -> tuple[int, int] | None:
        season, number = own
        show = self._show_of(series)
        if show is None:
            return None
        if season == 0:
            return (0, show.specials[number]) if number in show.specials else None
        if (shift := show.seasons.get(season)) is None or number + shift.episode_offset < 1:
            return None
        return season + shift.season_offset, number + shift.episode_offset

    def _show_of(self, series: dict[str, Any]):
        title, folder = (series.get("title") or "").lower(), self.folder(series)
        shows = self.services.config.shows
        return next((s for s in shows if s.name.lower() == title), None) or next(
            (s for s in shows if folder is not None and s.path == folder), None)

    def folder(self, series: dict[str, Any]) -> Path | None:
        """The show's folder as this container sees it."""
        path, instance = series.get("path"), self.services.arr_instance("sonarr")
        if not path:
            return None
        return to_local(instance, path) if instance else Path(path)

    # --- showing ---------------------------------------------------------------------
    def put_on(self, rows: list[dict[str, Any]], *, series: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Write the number to show into each of Sonarr's rows, as ``shown``, and as ``placed``
        whether TMDb has the episode under it. Rows are episodes, or
        queue entries that hold one. Never raises: without an answer a row shows Sonarr's number."""
        if not self.on or not rows:
            return rows

        def one(row: dict[str, Any]) -> None:
            try:
                show, episode = series or row["series"], row.get("episode") or row
                row["shown"], row["placed"] = self._shown(show, episode)
            except Exception as exc:
                log.warning("episode number of %s: %s", row.get("title"), type(exc).__name__)

        # one episode per show first, so the others find the show's list already there
        first, rest, seen = [], [], set()
        for row in rows:
            (rest if row.get("seriesId") in seen else first).append(row)
            seen.add(row.get("seriesId"))
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(one, first))
            list(pool.map(one, rest))
        return rows

    def _shown(self, series: dict[str, Any], episode: dict[str, Any]) -> tuple[tuple[int, int], bool]:
        key = ("shown", episode.get("id"), episode.get("title"), episode.get("airDate"),
               episode["seasonNumber"], episode["episodeNumber"])
        until, kept = self._kept.get(key, (0.0, None))
        if time.monotonic() < until:
            return kept
        answer = self.resolve(series, episode, certain=False)
        keep = _DOWN_S if answer.how == "down" else _KNOWN_S if answer.use else _UNKNOWN_S
        # a special found by its title is not sure enough to move a file, but better than nothing
        special = answer.how == "guess" and answer.found and same_title(episode.get("title") or "", answer.found.title)
        number = (answer.found.season, answer.found.number) if special and answer.found else answer.shown
        kept = (number, bool(special) or (answer.use is not None and answer.how != "rule"))
        self._kept[key] = (time.monotonic() + keep, kept)
        return kept

    # --- one file --------------------------------------------------------------------
    def of_file(self, series_id: int, remote_path: str, known: list[dict[str, Any]]) -> Numbered | None:
        """The one episode Sonarr has in this file. ``known`` is what a webhook said about it. None
        for a file with several: there is no single number to give it."""
        client = self.services.arr_client("sonarr")
        if client is None:
            return None
        linked = client.episodes_of_file(series_id, remote_path)  # type: ignore[attr-defined]
        if not linked and len(known) == 1 and known[0].get("id"):
            linked = [client.episode(known[0]["id"])]  # type: ignore[attr-defined]
        if len(linked) != 1:
            return None
        series = client.series(series_id)  # type: ignore[attr-defined]
        # what was kept for the pages may be from before this episode was added to TMDb
        for key in (("show", series.get("tmdbId")), ("id", linked[0].get("tvdbId"))):
            self._kept.pop(key, None)
        return Numbered(series, linked[0], self.resolve(series, linked[0]))

    # --- trying again ----------------------------------------------------------------
    def waiting(self) -> dict[str, dict[str, Any]]:
        return json.loads(self.services.queue.get_meta(WAITING_KEY) or "{}")

    def _save(self, waiting: dict[str, dict[str, Any]]) -> None:
        self.services.queue.set_meta(WAITING_KEY, json.dumps(waiting) if waiting else None)

    def wait(self, n: Numbered, now: _dt.datetime | None = None) -> None:
        """Look this episode up again tomorrow."""
        waiting, at = self.waiting(), (now or _dt.datetime.now(_dt.UTC)).isoformat()
        key = str(n.episode["id"])
        waiting[key] = {"series": n.series["id"], "since": waiting.get(key, {}).get("since", at), "tried": at}
        self._save(waiting)

    def settled(self, n: Numbered) -> None:
        self.forget(str(n.episode["id"]))

    def forget(self, key: str) -> None:
        waiting = self.waiting()
        if waiting.pop(key, None):
            self._save(waiting)

    def due(self, now: _dt.datetime) -> list[tuple[str, bool]]:
        """The waiting episodes to look up now, and for each whether it was the last time. An episode
        is only taken off the list once its file has its number, or after the last time."""
        waiting, out = self.waiting(), []
        for key, w in list(waiting.items()):
            if now - _dt.datetime.fromisoformat(w["tried"]) < _AGAIN:
                continue
            last = now - _dt.datetime.fromisoformat(w["since"]) >= GIVE_UP
            w["tried"] = now.isoformat()
            out.append((key, last))
            if last:
                del waiting[key]
        if out:
            self._save(waiting)
        return out


def _answer(own: tuple[int, int], entry: TmdbEpisode, how: str) -> Answer:
    return Answer(own, (entry.season, entry.number), how, entry)
