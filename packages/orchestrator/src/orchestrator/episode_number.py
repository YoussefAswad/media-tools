"""Is a file's episode number the one TMDb uses for that episode?

Sonarr numbers episodes like TVDB, Jellyfin and Trakt like TMDb. Where the two disagree, a ``shows``
rule renumbers the file, and a show without a rule used to be noticed only when Jellyfin showed the
wrong episode or none. Sonarr knows which episode the file really is, so its title and air date are
looked up in TMDb's list.
"""

from __future__ import annotations

import datetime as _dt
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from mediacore.tmdb import TmdbEpisode

#: the two sites can list a late-night broadcast under different days
_DATE_SLACK = _dt.timedelta(days=1)
_SAME_TITLE = 0.85
#: placeholders, equal for every episode
_NO_TITLE = re.compile(r"(?:episode|ep|part)? ?\d*|tb[ad]")


@dataclass(frozen=True)
class SonarrEpisode:
    season: int
    number: int
    title: str
    aired: _dt.date | None


@dataclass(frozen=True)
class Mismatch:
    #: where TMDb has the episode, or None when it has nothing under the file's number either
    found: TmdbEpisode | None
    #: the ``shows`` rule that would renumber it, None when no rule can
    rule: str | None
    #: the titles did not match, only the air date: right for seasons, a guess for specials
    by_date: bool = False


def _plain(title: str) -> str:
    text = unicodedata.normalize("NFKD", title)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def _same_title(a: str, b: str) -> bool:
    a, b = _plain(a), _plain(b)
    if _NO_TITLE.fullmatch(a) or _NO_TITLE.fullmatch(b):
        return False
    # "Part 1" and "Part 2" are nearly the same text and never the same episode
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    return SequenceMatcher(None, a, b).ratio() >= _SAME_TITLE


def _same_date(a: _dt.date | None, b: _dt.date | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= _DATE_SLACK


def _only(items: list[TmdbEpisode]) -> TmdbEpisode | None:
    return items[0] if len(items) == 1 else None


def _find(want: SonarrEpisode, listed: list[TmdbEpisode], *, by_date: bool) -> TmdbEpisode | None:
    titled = [e for e in listed if _same_title(want.title, e.title)]
    if titled:
        return _only(titled) or _only([e for e in titled if _same_date(want.aired, e.aired)])
    if not by_date or want.aired is None:
        return None
    # a special often airs next to a regular episode, so look among its own kind
    same_kind = [e for e in listed if (e.season == 0) == (want.season == 0)]
    return _only([e for e in same_kind if e.aired == want.aired]) or _only(
        [e for e in same_kind if _same_date(want.aired, e.aired)]
    )


def _rule(want: SonarrEpisode, found: TmdbEpisode) -> str | None:
    if want.season == 0 and found.season == 0:
        return f"specials: {{{want.number}: {found.number}}}"
    if want.season == 0 or found.season == 0:
        return None  # a rule moves a whole season or renumbers within the specials
    return (
        f"seasons: {{{want.season}: {{season_offset: {found.season - want.season}, "
        f"episode_offset: {found.number - want.number}}}}}"
    )


def check(
    want: SonarrEpisode, number: tuple[int, int], listed: list[TmdbEpisode]
) -> Mismatch | None:
    """``number`` is the (season, episode) in the file's name. None means it looks right, or that
    nothing better is known: an alert needs either a clear match elsewhere or a missing number."""
    here = next((e for e in listed if (e.season, e.number) == number), None)
    if here and (_same_date(want.aired, here.aired) or _same_title(want.title, here.title)):
        return None
    found = _find(want, listed, by_date=here is None)
    if found is not None and found != here:
        return Mismatch(found, _rule(want, found), not _same_title(want.title, found.title))
    return Mismatch(None, None) if here is None else None
