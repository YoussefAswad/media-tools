"""What the other services are doing: the download queue, what airs next, and who is watching.

Nothing here is stored. Each answer is read from Sonarr, Radarr, qBittorrent or Jellyfin when a page
asks, and kept for a few seconds so several panels and phones share one request. A service that does
not answer gives ``None``, which the pages show as such, never as an empty list.
"""

from __future__ import annotations

import datetime as _dt
import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mediacore.arr.client import client_for
from mediacore.arr.events import parse_event
from mediacore.paths import to_local

from orchestrator.links import ids_of

if TYPE_CHECKING:
    from orchestrator.queue import Job
    from orchestrator.services import Services

log = logging.getLogger(__name__)

APPS = ("sonarr", "radarr")
#: a page waits for these, so a service that hangs must not hang the page for long
_TIMEOUT_S = 8.0
#: qBittorrent's way of saying it cannot tell how long a download will take
_NO_ETA = 8_640_000
#: how far back something released still counts as missing, about half a year
_PAST_DAYS = 182
#: states in which the arr gave up on a finished download, or wants a person to look at it
_STUCK = {"importBlocked", "importFailed", "failedPending", "failed"}

#: picture kind -> (the arr's file, width to keep)
PICTURES = {"poster": ("poster-250.jpg", 120), "banner": ("fanart-360.jpg", 640)}
_PICTURE_AGE_S = 30 * 86400


@dataclass(frozen=True)
class Download:
    """One torrent the arrs are waiting for. A season pack is one of these, not one per episode."""

    app: str
    item_id: int | None
    queue_id: int
    hash: str
    title: str
    episodes: int
    size: int
    left: int
    pct: float
    #: paused | running | stalled | waiting | done | stuck
    state: str
    eta_s: int | None = None
    speed: int = 0
    #: the arr's own words, when it is stuck
    reason: str = ""


@dataclass(frozen=True)
class Upcoming:
    app: str
    item_id: int
    title: str
    #: None = announced without a date
    when: _dt.datetime | None
    #: False when only the day is known, which is then the same day in every zone
    timed: bool = True
    what: str = ""
    #: what its links to other sites are made from
    ids: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Release:
    """One episode or movie on the calendar, past or future."""

    app: str
    item_id: int
    title: str
    when: _dt.datetime
    timed: bool
    what: str
    have: bool
    ids: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Watching:
    title: str
    who: str
    device: str
    pct: float
    left_s: int
    paused: bool
    converting: bool
    picture: str | None
    #: the title in its arr, as ``sonarr/7``, when the file is one of theirs
    at: str | None = None
    number: tuple[int, int] | None = None


#: ten seconds, in Jellyfin's ticks
_JUST_STARTED = 100_000_000


class _Kept:
    """The last answer, for ``ttl`` seconds. A failure is kept too: a service that is down is not
    asked again by every panel that wants it."""

    def __init__(self, ttl: float, fetch: Callable[[], Any]) -> None:
        self.ttl, self.fetch = ttl, fetch
        self._lock = threading.Lock()
        self._at: float | None = None
        self._value: Any = None

    def get(self) -> Any:
        with self._lock:
            if self._at is None or time.monotonic() - self._at > self.ttl:
                try:
                    self._value = self.fetch()
                except Exception as exc:
                    log.warning("hub: %s", exc)
                    self._value = None
                self._at = time.monotonic()
            return self._value

    def forget(self) -> None:
        with self._lock:
            self._at = None


class Hub:
    def __init__(self, services: Services) -> None:
        self.services = services
        self._queues = {a: _Kept(15, lambda a=a: self._read_queue(a)) for a in APPS}
        self._torrents = _Kept(3, self._read_torrents)
        self._playing = _Kept(5, self._read_playing)
        self._coming = {"sonarr": _Kept(900, self._read_shows), "radarr": _Kept(900, self._read_movies)}
        self._weeks: dict[tuple[str, _dt.date, int], _Kept] = {}
        self._past = {a: _Kept(900, lambda a=a: self._read_past(a)) for a in APPS}
        #: shrinking a picture starts ffmpeg, and a page can ask for forty at once
        self._shrinking = threading.Semaphore(2)

    def _configured(self, app: str) -> bool:
        return self.services.arr_instance(app) is not None

    def _client(self, app: str) -> Any:
        client = client_for(app, self.services.arr_instance(app))  # type: ignore[arg-type]
        client.timeout = _TIMEOUT_S
        return client

    def refresh(self) -> None:
        """Read the queue again on the next question, after something was changed in it."""
        for kept in (*self._queues.values(), self._torrents):
            kept.forget()

    def start_over(self) -> None:
        """Somebody asked for the newest: read everything again on the next question."""
        self.refresh()
        for kept in (*self._coming.values(), *self._past.values(), *list(self._weeks.values()), self._playing):
            kept.forget()

    # --- downloads -------------------------------------------------------------------
    def _read_queue(self, app: str) -> list[dict]:
        rows = self._client(app).queue()
        if app == "sonarr":
            self.services.numbering.put_on([r for r in rows if r.get("episode") and r.get("series")])
        return rows

    def _read_torrents(self) -> dict[str, dict] | None:
        qbit = self.services.qbit
        found = qbit.torrents() if qbit else None
        return None if found is None else {h: t for key, t in found.items() for h in (key, *_hashes(t))}

    def _hash_now(self, infohash: str) -> str:
        """The hash qBittorrent goes by. One with both kinds of hash changes from the old to the new
        once it starts, while the arrs still speak of the old one."""
        h = infohash.lower()
        return ((self._torrents.get() or {}).get(h) or {}).get("hash") or h

    def silent(self) -> list[str]:
        """The configured arrs whose queue cannot be read right now."""
        return [a for a in APPS if self._configured(a) and self._queues[a].get() is None]

    def downloads(self) -> list[Download]:
        """Every download the arrs are waiting for, one per torrent, in the order they gave."""
        torrents = self._torrents.get() or {}
        out = []
        for app in APPS:
            groups: dict[str, list[dict]] = {}
            for row in (self._queues[app].get() or []) if self._configured(app) else []:
                key = self._hash_now(row.get("downloadId") or f"row-{row['id']}")
                groups.setdefault(key, []).append(row)
            out += [_download(app, key, rows, torrents.get(key)) for key, rows in groups.items()]
        return out

    def find(self, infohash: str) -> Download | None:
        h = self._hash_now(infohash)
        return next((d for d in self.downloads() if d.hash == h), None)

    def replace(self, d: Download) -> None:
        self._client(d.app).replace_download(d.queue_id)
        self.refresh()

    def title(self, app: str, item_id: int) -> dict | None:
        """One show or movie as its arr describes it. None when it cannot say."""
        if not self._configured(app):
            return None
        try:
            return self._client(app).title(item_id)
        except Exception as exc:
            log.warning("hub: %s %s: %s", app, item_id, exc)
            return None

    # --- coming up -------------------------------------------------------------------
    def upcoming(self) -> list[Upcoming]:
        """The next episode of every show and the next release of every wanted movie, soonest first,
        then what is announced without a date."""
        found = [u for a in APPS if self._configured(a) for u in self._coming[a].get() or []]
        late = _dt.datetime.max.replace(tzinfo=_dt.UTC)
        return sorted(found, key=lambda u: (u.when or late, u.title.lower()))

    def upcoming_silent(self) -> list[str]:
        return [a for a in APPS if self._configured(a) and self._coming[a].get() is None]

    def _read_shows(self) -> list[Upcoming]:
        client, today = self._client("sonarr"), _dt.datetime.now(_dt.UTC).date()
        rows = client.calendar(
            (today - _dt.timedelta(days=1)).isoformat(), (today + _dt.timedelta(days=400)).isoformat())
        return shows_ahead(rows, client.titles(), client.episodes, self.services.numbering.put_on)

    def _read_movies(self) -> list[Upcoming]:
        return movies_ahead(self._client("radarr").titles(), _dt.datetime.now(_dt.UTC).date())

    def releases(self, start: _dt.date, days: int = 7) -> list[Release]:
        """What came or comes out in the days from ``start``, soonest first. A day more on both
        sides, because which day it is depends on the viewer's zone."""
        found = [r for a in APPS if self._configured(a) for r in self._week(a, start, days).get() or []]
        return sorted(found, key=lambda r: (r.when, r.title))

    def releases_silent(self, start: _dt.date, days: int = 7) -> list[str]:
        return [a for a in APPS if self._configured(a) and self._week(a, start, days).get() is None]

    def missing(self) -> list[Release]:
        """What can be had at home by now, is wanted and is not there. Newest first. What is only in
        cinemas is not missing, it is not out yet."""
        now = _dt.datetime.now(_dt.UTC)
        found = [r for a in APPS if self._configured(a) for r in self._past[a].get() or []]
        return sorted((r for r in found if not r.have and r.when <= now and r.what != _IN_CINEMAS),
                      key=lambda r: r.when, reverse=True)

    def _read_past(self, app: str) -> list[Release]:
        today = _dt.datetime.now(_dt.UTC).date()
        return self._read_week(app, today - _dt.timedelta(days=_PAST_DAYS), _PAST_DAYS, every=False)

    def _week(self, app: str, start: _dt.date, days: int) -> _Kept:
        return self._weeks.setdefault((app, start, days), _Kept(300, lambda: self._read_week(app, start, days)))

    def _read_week(self, app: str, start: _dt.date, days: int, every: bool = True) -> list[Release]:
        first, last = start - _dt.timedelta(days=1), start + _dt.timedelta(days=days + 1)
        rows = self._client(app).calendar(first.isoformat(), last.isoformat(), every=every)
        if not every:  # only these are worth looking a number up for
            rows = [r for r in rows if not r.get("hasFile")]
        if app == "sonarr":
            self.services.numbering.put_on([r for r in rows if r.get("series")])
        make = episode_release if app == "sonarr" else movie_release
        return [r for row in rows if (r := make(row))]

    # --- watching --------------------------------------------------------------------
    def _read_playing(self) -> list[Watching]:
        jellyfin = self.services.jellyfin
        return [_watching(s, self._title_at(s["NowPlayingItem"].get("Path")), self._place(s))
                for s in (jellyfin.playing() if jellyfin else None) or []]

    def _place(self, session: dict) -> int:
        """How far someone is, in ticks. A player that resumes says "at the start" until its first
        report a few seconds later, so until then it is where they stopped the last time."""
        at = (session.get("PlayState") or {}).get("PositionTicks") or 0
        user, item = session.get("UserId"), session["NowPlayingItem"].get("Id")
        if at < _JUST_STARTED and user and item:
            return max(at, self.services.jellyfin.resume_at(user, item))
        return at

    def _title_at(self, path: str | None) -> str | None:
        info = self.services.titles.lookup(self.services.jellyfin.local(path)) if path else None
        return f"{info.app}/{info.item_id}" if info and info.item_id else None

    def watching(self) -> list[Watching]:
        return self._playing.get() or []

    # --- pictures --------------------------------------------------------------------
    def job_picture(self, job: Job | None) -> str | None:
        """The address of the poster of the title a job works on."""
        payload = (job.payload if job else None) or {}
        if not payload.get("app") or not payload.get("payload"):
            return None
        try:
            event = parse_event(payload["app"], payload["payload"])
        except (KeyError, TypeError, ValueError):
            return None
        item_id = event.item_id
        if item_id is None and (remote := event.primary_path()):
            instance = self.services.arr_instance(event.app)
            info = self.services.titles.lookup(str(to_local(instance, remote)) if instance else remote)
            item_id = info.item_id if info else None
        return picture_url(event.app, item_id)

    def picture(self, source: str, item_id: str, kind: str) -> bytes | None:
        """A small copy of a title's picture, kept on disk. None when there is none to be had."""
        keep = self.services.config.audit.state_dir / "pictures" / f"{source}-{item_id}-{kind}.jpg"
        if _fresh(keep):
            return keep.read_bytes()
        with self._shrinking:
            if _fresh(keep):  # another request made it meanwhile
                return keep.read_bytes()
            try:
                small = _shrink(self._fetch_picture(source, item_id, kind), PICTURES[kind][1])
            except Exception as exc:
                log.warning("picture %s %s: %s", source, item_id, exc)
                small = None
            if small is None:
                return keep.read_bytes() if keep.exists() else None
            keep.parent.mkdir(parents=True, exist_ok=True)
            part = keep.with_suffix(".part")
            part.write_bytes(small)
            part.replace(keep)
            return small

    def _fetch_picture(self, source: str, item_id: str, kind: str) -> bytes | None:
        if source == "jellyfin":
            jellyfin = self.services.jellyfin
            return jellyfin.picture(item_id) if jellyfin and kind == "poster" else None
        if not self._configured(source):
            return None
        name = PICTURES[kind][0]
        client = self._client(source)
        return client.picture(int(item_id), name) or client.picture(
            int(item_id), re.sub(r"-\d+", "", name))


def picture_url(source: str, item_id: int | str | None, kind: str = "poster") -> str | None:
    return f"/picture/{source}/{item_id}/{kind}" if item_id else None


def _fresh(path: Path) -> bool:
    return path.exists() and time.time() - path.stat().st_mtime < _PICTURE_AGE_S


def _shrink(data: bytes | None, width: int) -> bytes | None:
    if not data:
        return None
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", f"scale='min({width},iw)':-2", "-frames:v", "1",
         "-q:v", "5", "-f", "mjpeg", "pipe:1"],
        input=data, capture_output=True, timeout=20, check=True,
    )
    return done.stdout or None


def _hashes(torrent: dict) -> list[str]:
    return [h.lower()[:40] for k in ("infohash_v1", "infohash_v2") if (h := torrent.get(k))]


def _download(app: str, key: str, rows: list[dict], torrent: dict | None) -> Download:
    first = rows[0]
    size = int(first.get("size") or 0)
    left = int(first.get("sizeleft") or 0)
    tracked, status = first.get("trackedDownloadState") or "", first.get("status") or ""
    warned = first.get("trackedDownloadStatus") in ("warning", "error")
    eta, speed, seen = None, 0, ""
    if torrent:
        size, left = int(torrent.get("size") or size), int(torrent.get("amount_left") or 0)
        seen, speed = torrent.get("state") or "", int(torrent.get("dlspeed") or 0)
        eta = int(torrent.get("eta") or 0)
        eta = eta if 0 < eta < _NO_ETA else None
    if tracked in _STUCK or (tracked == "importPending" and warned):
        state = "stuck"
    elif size and not left:
        state = "done"
    elif seen in ("stoppedDL", "pausedDL") or (not torrent and status == "paused"):
        state = "paused"
    elif seen in ("stalledDL", "metaDL", "forcedMetaDL") or (not torrent and status == "warning"):
        state = "stalled"
    elif seen in ("queuedDL", "checkingDL", "checkingResumeData", "allocating") or (
        not torrent and status in ("queued", "delay")
    ):
        state = "waiting"
    else:
        state = "running"
    reasons = [m for s in first.get("statusMessages") or [] for m in s.get("messages") or []]
    return Download(
        app=app, item_id=first.get("movieId") or first.get("seriesId"), queue_id=first["id"], hash=key,
        title=queue_title(app, rows), episodes=len(rows) if app == "sonarr" else 0, size=size, left=left,
        pct=100 * (size - left) / size if size else 0.0, state=state, eta_s=eta, speed=speed,
        reason=(reasons[0] if reasons else first.get("errorMessage") or ""),
    )


def queue_title(app: str, rows: list[dict]) -> str:
    first = rows[0]
    if app == "radarr":
        return _movie_title(first.get("movie") or {}) or first.get("title") or "A movie"
    name = (first.get("series") or {}).get("title")
    if not name:
        return first.get("title") or "An episode"
    numbers = sorted(_number(r) for r in rows)
    seasons = sorted({season for season, _ in numbers})
    if len(rows) == 1:
        return f"{name} {_code(numbers[0])}"
    if len(seasons) == 1 and any(_number(r)[0] != r.get("seasonNumber") for r in rows):
        # a season of TVDB inside a longer one of TMDb: the season alone would say too much
        return f"{name} {_code(numbers[0])}-E{numbers[-1][1]:02}"
    return f"{name} " + (f"S{seasons[0]:02}" if len(seasons) == 1 else f"S{seasons[0]:02}-S{seasons[-1]:02}")


def _number(row: dict) -> tuple[int, int]:
    """The number to show for an episode or a queue entry: what Numbering found, else Sonarr's."""
    episode = row.get("episode") or row
    return row.get("shown") or (row.get("seasonNumber") or 0, episode.get("episodeNumber") or 0)


def _code(number: tuple[int, int]) -> str:
    return f"S{number[0]:02}E{number[1]:02}"


def _movie_title(movie: dict) -> str:
    year = movie.get("year")
    return f"{movie.get('title') or ''}{f' ({year})' if year else ''}".strip()


def _instant(text: str | None) -> _dt.datetime | None:
    try:
        when = _dt.datetime.fromisoformat(text or "")
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=_dt.UTC)


def next_missing(calendar: list[dict]) -> list[dict]:
    """The next episode of each show that is not there yet, soonest first."""
    nearest: dict[int, dict] = {}
    for e in sorted(calendar, key=lambda e: e.get("airDateUtc") or "9"):
        if not e.get("hasFile") and _instant(e.get("airDateUtc")) is not None:
            nearest.setdefault(e["seriesId"], e)
    return list(nearest.values())


def shows_ahead(
    calendar: list[dict], series: list[dict], episodes: Callable[[int, int], list[dict]],
    put_on: Callable[[list[dict]], Any] = lambda rows: None,
) -> list[Upcoming]:
    """The next missing episode of each show, then the monitored seasons nobody has dated yet.

    Sonarr's season numbers leave out episodes that are not monitored, so an old season nobody wants
    looks undated too. The episodes themselves settle it."""
    dated = next_missing(calendar)
    undated = []
    for s in series:
        if not s.get("monitored"):
            continue
        for season in s.get("seasons") or []:
            stats = season.get("statistics") or {}
            aired = stats.get("previousAiring") or stats.get("nextAiring") or stats.get("episodeFileCount")
            number = season["seasonNumber"]
            if not number or not season.get("monitored") or not stats.get("totalEpisodeCount") or aired:
                continue
            found = episodes(s["id"], number)
            if any(e.get("monitored") for e in found) and not any(e.get("airDateUtc") for e in found):
                first = min(found, key=lambda e: e.get("episodeNumber") or 0)
                undated.append((number, first | {"series": s, "seriesId": s["id"]}))
    # all at once, so they are looked up side by side
    put_on([e for e in (*dated, *(e for _, e in undated)) if e.get("series")])
    out = [
        Upcoming("sonarr", e["seriesId"], f"{(e.get('series') or {}).get('title') or 'A show'} {_code(_number(e))}",
                 _instant(e["airDateUtc"]), ids=ids_of(e.get("series") or {}, e))
        for e in dated
    ]
    for number, e in undated:
        season, episode = e.get("shown") or (number, 1)
        text = f"S{season:02}" if episode <= 1 or season == number else _code((season, episode))
        out.append(Upcoming("sonarr", e["seriesId"], f"{e['series']['title']} {text}", None, ids=ids_of(e["series"])))
    return out


_IN_CINEMAS = "In cinemas"
_RELEASES = (("digitalRelease", "Out to stream or buy"), ("physicalRelease", "Out on disc"),
             ("inCinemas", _IN_CINEMAS))


def movies_ahead(movies: list[dict], today: _dt.date) -> list[Upcoming]:
    """The next release of each wanted movie that cannot be downloaded properly yet."""
    out = []
    for m in movies:
        if not m.get("monitored") or m.get("hasFile") or m.get("status") == "released":
            continue
        dates = [(d, what) for key, what in _RELEASES if (d := _instant(m.get(key))) and d.date() >= today]
        when, what = min(dates, default=(None, "In cinemas now" if m.get("status") == "inCinemas" else ""))
        out.append(Upcoming("radarr", m["id"], _movie_title(m), when, timed=False, what=what, ids=ids_of(m)))
    return out


def episode_release(e: dict) -> Release | None:
    """None for an episode nobody wanted and nobody has."""
    when = _instant(e.get("airDateUtc"))
    if when is None or not (e.get("hasFile") or e.get("monitored")):
        return None
    name = (e.get("series") or {}).get("title") or "A show"
    return Release("sonarr", e["seriesId"], f"{name} {_code(_number(e))}",
                   when, True, "", bool(e.get("hasFile")), ids_of(e.get("series") or {}, e))


def movie_release(m: dict) -> Release | None:
    """A movie is on the calendar once: on the day it can be had at home, if that is known."""
    dated = next(((d, what) for key, what in _RELEASES if (d := _instant(m.get(key)))), None)
    if dated is None or not (m.get("hasFile") or m.get("monitored")):
        return None
    return Release("radarr", m["id"], _movie_title(m), dated[0], False, dated[1], bool(m.get("hasFile")), ids_of(m))


def _watching(session: dict, owner: str | None, at: int) -> Watching:
    item, play = session["NowPlayingItem"], session.get("PlayState") or {}
    total = item.get("RunTimeTicks") or 0
    title = item.get("Name") or "Something"
    if item.get("SeriesName"):
        title = item["SeriesName"]
        if item.get("IndexNumber") is not None:
            title += f" S{item.get('ParentIndexNumber') or 0:02}E{item['IndexNumber']:02}"
    return Watching(
        title=title, who=session.get("UserName") or "", device=session.get("DeviceName") or "",
        pct=min(100.0, 100 * at / total) if total else 0.0, left_s=max(0, total - at) // 10_000_000,
        paused=bool(play.get("IsPaused")), converting=play.get("PlayMethod") == "Transcode",
        picture=picture_url("jellyfin", item.get("SeriesId") or item.get("Id")), at=owner,
        number=(item.get("ParentIndexNumber") or 0, item["IndexNumber"]) if item.get("IndexNumber") is not None else None,
    )
