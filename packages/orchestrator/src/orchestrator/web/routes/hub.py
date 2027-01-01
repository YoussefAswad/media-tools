"""The other services on these pages: downloads, what airs next, who is watching, and app links."""

from __future__ import annotations

import datetime as _dt
import logging
import re
import shutil
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse

from orchestrator.hub import APPS, Download, Release, Upcoming, picture_url
from orchestrator.library import resolve_roots
from orchestrator.links import ids_of, links
from orchestrator.services import Services
from orchestrator.util import human_bytes
from orchestrator.web.deps import back, page, partial, require_ui_auth, services_of
from orchestrator.web.localtime import viewer_zone
from orchestrator.web.plan import iec_of, plan_view, usage, window

log = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_ui_auth)])

_GOING = ("running", "stalled", "waiting")
_PAUSED_SHOWN = 6
_SOON_SHOWN = 3
_NAMES = {"sonarr": "Sonarr", "radarr": "Radarr"}
#: stands in for a title without a poster, so the row keeps its shape
_BLANK = b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="3"/>'


def _silence(apps: list[str]) -> str:
    return f"{' and '.join(_NAMES[a] for a in apps)} {'is' if len(apps) == 1 else 'are'} not answering."


def time_left(seconds: int) -> str:
    """'4 min', '2 h 5 min': no seconds, which would only make the page twitch."""
    hours, minutes = divmod(max(1, round(seconds / 60)), 60)
    if hours >= 48:
        return f"{round(hours / 24)} days"
    return " ".join(p for p in (f"{hours} h" if hours else "", f"{minutes} min" if minutes else "") if p)


def _row(d: Download, iec: bool) -> dict:
    left = time_left(d.eta_s) if d.eta_s and d.state == "running" else ""
    words = {
        "running": f"{left} left" if left else "Downloading",
        "stalled": "Waiting for someone to share it", "waiting": "Waiting its turn",
        "done": "Downloaded, being imported", "stuck": "Downloaded, but not imported",
    }.get(d.state, "")
    if d.speed and d.state == "running":
        words += f", {human_bytes(d.speed, iec=iec)}/s"
    return {"d": d, "brief": _brief(d, iec), "picture": picture_url(d.app, d.item_id), "words": words,
            "kind": "Movie" if d.app == "radarr" else
            "1 episode" if d.episodes == 1 else f"{d.episodes} episodes"}


def _wanted(services: Services, q: str | None, app: str | None) -> list[Download]:
    return [d for d in services.hub.downloads()
            if (app not in APPS or d.app == app) and (not q or q.lower() in d.title.lower())]


@router.get("/ui/queue", response_class=HTMLResponse)
def ui_queue(request: Request, q: str | None = None, app: str | None = None) -> HTMLResponse:
    services = services_of(request)
    silent, iec = services.hub.silent(), iec_of(request)
    return partial(request, "_queue.html", {
        "iec": iec, "rows": [_row(d, iec) for d in _wanted(services, q, app) if d.state != "paused"],
        "silence": _silence(silent) if silent else "", "narrowed": bool(q or app),
    })


@router.get("/ui/queue-paused", response_class=HTMLResponse)
def ui_queue_paused(request: Request, q: str | None = None, app: str | None = None) -> HTMLResponse:
    """Apart from what is running, because this list hardly changes and can be long."""
    services = services_of(request)
    paused = [d for d in _wanted(services, q, app) if d.state == "paused"]
    iec = iec_of(request)  # one unit, to compare with what is left
    plan = _plan_left(request) if paused else None
    rows = [_row(d, iec) for d in paused]
    return partial(request, "_queue_paused.html", {
        "iec": iec,
        "rows": rows[:_PAUSED_SHOWN], "rest": rows[_PAUSED_SHOWN:], "total": sum(d.left for d in paused),
        "left": plan, "free": _room(services) if paused else None,
        "plan": human_bytes(plan, iec=iec) if plan and plan > 0 else None,
        "narrowed": bool(q or app),
    })


def _plan_left(request: Request) -> int | None:
    services = services_of(request)
    win = window(services)
    return plan_view(services, win, usage(services, win), viewer_zone(request))["left"] if win.period is not None else None


def _room(services: Services) -> int | None:
    """Bytes free where the library is, which is where downloads land."""
    for root, _ in resolve_roots(services.config):
        try:
            return shutil.disk_usage(root).free
        except OSError:
            continue
    return None


@router.get("/ui/speed")
def ui_speed(request: Request) -> dict:
    """Which of its two speeds qBittorrent is using. Only for the app."""
    qbit = services_of(request).qbit
    if qbit is None:
        return {"enabled": False}
    if (now := qbit.speed()) is None:
        return {"enabled": True, "text": "qBittorrent is not answering."}
    iec = iec_of(request)
    limits = [f"{human_bytes(n, iec=iec).replace('.00 ', ' ')}/s {way}" for n, way in ((now["down"], "down"), (now["up"], "up")) if n]
    text = f"Up to {' and '.join(limits)}." if limits else "No limit."
    if now["until"]:
        text += f" {'Full' if now['slow'] else 'Slow'} again from {now['until']}."
    return {"enabled": True, "slow": now["slow"], "text": text}


@router.post("/speed")
def set_speed(request: Request, slow: bool = Form(...)) -> Response:
    """Until qBittorrent's own schedule changes it the next time."""
    qbit = services_of(request).qbit
    if qbit is None or not qbit.set_slow(slow):
        return _refused(request, "qBittorrent did not accept it, so the speed stays as it was.")
    return back(request, "/jobs")


@router.get("/ui/ov-downloading", response_class=HTMLResponse)
def ui_ov_downloading(request: Request) -> HTMLResponse:
    downloads = services_of(request).hub.downloads()
    return partial(request, "_ov_downloading.html", {
        "running": [d for d in downloads if d.state in _GOING], "briefs": _briefs(request),
        "paused": sum(d.state == "paused" for d in downloads),
    })


@router.get("/ui/queue-stuck", response_class=HTMLResponse)
def ui_queue_stuck(request: Request) -> HTMLResponse:
    """Finished downloads the arr would not import. Nothing at all when there are none."""
    services = services_of(request)
    links = {a.name.lower(): a.url for a in services.config.apps}
    return partial(request, "_queue_stuck.html", {"rows": [
        {"d": d, "app": _NAMES[d.app], "url": links.get(d.app)}
        for d in services.hub.downloads() if d.state == "stuck"]})


def _refused(request: Request, text: str) -> HTMLResponse:
    return page(request, "refused.html", {"text": text}, status_code=502)


def _switch(request: Request, infohash: str, action: Literal["start", "stop"]) -> Response:
    """Only what the arrs are waiting for can be changed here, not any torrent there is. One that
    has left the queue meanwhile needs nothing: the page shows how things stand."""
    services = services_of(request)
    d = services.hub.find(infohash)
    if d is not None:
        done = services.qbit is not None and getattr(services.qbit, action)(d.hash)
        services.hub.refresh()
        if not done:
            return _refused(request, "qBittorrent did not accept it, so nothing was changed.")
    return back(request, "/jobs")


@router.post("/queue/stop-all")
def queue_stop_all(request: Request) -> Response:
    """Everything the arrs are downloading now. There is no opposite: that could use up the plan."""
    services = services_of(request)
    services.hub.refresh()  # one may have started since the page was drawn
    going = [d.hash for d in services.hub.downloads() if d.state in _GOING]
    done = not going or (services.qbit is not None and services.qbit.stop("|".join(going)))
    services.hub.refresh()
    if not done:
        return _refused(request, "qBittorrent did not accept it, so nothing was paused.")
    return back(request, "/jobs")


@router.post("/queue/{infohash}/start")
def queue_start(request: Request, infohash: str) -> Response:
    return _switch(request, infohash, "start")


@router.post("/queue/{infohash}/stop")
def queue_stop(request: Request, infohash: str) -> Response:
    return _switch(request, infohash, "stop")


@router.post("/queue/{infohash}/replace")
def queue_replace(request: Request, infohash: str) -> Response:
    """Delete a download that cannot be imported and have another release looked for."""
    hub = services_of(request).hub
    hub.refresh()  # it may have been imported since the page was drawn
    d = hub.find(infohash)
    if d is not None and d.state == "stuck":
        try:
            hub.replace(d)
        except Exception as exc:
            log.warning("replacing %s: %s", d.title, exc)
            return _refused(request, f"{_NAMES[d.app]} did not accept it. Look at its queue before trying again.")
    return back(request, "/")


# --- coming up -------------------------------------------------------------------------
def _links(services: Services, row: Upcoming | Release) -> list[tuple[str, str]]:
    return links(row.app, row.ids, _home(services, row.app))


def _home(services: Services, app: str) -> str | None:
    return next((a.url for a in services.config.apps if a.name.lower() == app), None)


@router.get("/ui/title/{app}/{item_id}")
def ui_title(request: Request, app: Literal["sonarr", "radarr"], item_id: int, season: int | None = None,
             episode: int | None = None) -> dict:
    """What its details say about a show or a movie: how much of it is here, what is being
    downloaded, and its pages elsewhere, those of one episode if asked. Only for the app."""
    services, iec = services_of(request), iec_of(request)
    item = services.hub.title(app, item_id)
    ids = ids_of(item) if item else {}
    if episode is not None and services.numbering.on:  # files have TMDb's numbers only then
        ids["number"] = (season or 0, episode)
    downloads = [d for d in services.hub.downloads() if (d.app, d.item_id) == (app, item_id)]
    plan = _plan_left(request) if any(d.state == "paused" for d in downloads) else None
    return {
        "iec": iec, "here": _here(app, item) if item else None,
        "links": links(app, ids, _home(services, app)) if item else [],
        "downloads": [_brief(d, iec) for d in downloads],
        "plan": human_bytes(plan, iec=iec) if plan and plan > 0 else None,
    }


def _here(app: str, item: dict) -> dict:
    """How much of it is in the library, in words."""
    if app == "radarr":
        have = bool(item.get("hasFile"))
        return {"all": have, "text": "In your library" if have else
                "Not in your library" if item.get("isAvailable") else "Not out yet"}
    stats = item.get("statistics") or {}
    have, out = stats.get("episodeFileCount") or 0, stats.get("episodeCount") or 0
    if not out:
        return {"all": False, "text": "Nothing out yet"}
    if not have:
        return {"all": False, "text": "Not in your library"}
    if have >= out:
        return {"all": True, "text": "In your library, 1 episode so far" if out == 1 else f"All {out} released episodes are in your library"}
    return {"all": False, "text": f"{have} of {out} released episodes are in your library"}


def _briefs(request: Request) -> dict[str, list[dict]]:
    """The downloads of each title, by its app and id as in ``sonarr/7``. Rows carry theirs, so that
    their details open at once as tall as they stay."""
    found: dict[str, list[dict]] = {}
    for d in services_of(request).hub.downloads():
        found.setdefault(f"{d.app}/{d.item_id}", []).append(_brief(d, iec_of(request)))
    return found


def _brief(d: Download, iec: bool) -> dict:
    """A download in the details of its title."""
    return {"hash": d.hash, "title": d.title, "state": d.state, "pct": d.pct, "left": d.left,
            "going": d.state in _GOING, "text": _standing(d, iec)}


def away(days: int) -> str:
    if days <= 1:
        return ("today", "tomorrow")[max(0, days)]
    if days <= 30:
        return f"in {days} days"
    if days < 90:
        return f"in {round(days / 7)} weeks"
    return f"in {round(days / 30.4)} months"


def _coming_row(u: Upcoming, tz: ZoneInfo, now: _dt.datetime) -> dict | None:
    """None once its day has passed: from then on it is a download, or missing."""
    row = {"title": u.title, "picture": picture_url(u.app, u.item_id),
           "banner": picture_url(u.app, u.item_id, "banner"), "what": u.what, "away": "", "when": "", "day": ""}
    if u.when is None:
        return row
    when = u.when.astimezone(tz) if u.timed else u.when
    today = now.astimezone(tz).date()
    days = (when.date() - today).days
    if days < 0:
        return None
    label = f"{when:%a} {when.day} {when:%b}" + (f" {when.year}" if when.year != today.year else "")
    if u.timed and days <= 30:
        label += f", {when:%H:%M}"
    return row | {"day": when.date().isoformat(), "away": away(days), "when": f"{u.what}, {label}" if u.what else label}


def _coming(request: Request, app: str | None = None) -> tuple[list[dict], list[dict]]:
    tz, now = viewer_zone(request), _dt.datetime.now(_dt.UTC)
    services = services_of(request)
    briefs = _briefs(request)
    rows = [r | {"links": _links(services, u), "downloads": briefs.get(f"{u.app}/{u.item_id}", [])} for u in services.hub.upcoming() if app not in APPS or u.app == app
            if (r := _coming_row(u, tz, now))]
    return [r for r in rows if r["when"]], [r for r in rows if not r["when"]]


@router.get("/upcoming", response_class=HTMLResponse)
def upcoming_page(request: Request) -> HTMLResponse:
    return page(request, "upcoming.html")


@router.get("/ui/upcoming", response_class=HTMLResponse)
def ui_upcoming(request: Request, app: str | None = None) -> HTMLResponse:
    dated, undated = _coming(request, app)
    silent = services_of(request).hub.upcoming_silent()
    return partial(request, "_upcoming.html", {
        "dated": dated, "undated": undated, "silence": _silence(silent) if silent else ""})


@router.get("/ui/missing")
def ui_missing(request: Request) -> dict:
    """What is out and wanted but not here, and what is being done about it. Episodes of one show are
    one line. Only for the app."""
    services, tz = services_of(request), viewer_zone(request)
    today = _dt.datetime.now(tz).date()
    groups: dict[tuple[str, int], list[Release]] = {}
    for r in services.hub.missing():
        groups.setdefault((r.app, r.item_id), []).append(r)
    iec = iec_of(request)
    queue: dict[tuple[str, int | None], list[Download]] = {}
    for d in services.hub.downloads():
        queue.setdefault((d.app, d.item_id), []).append(d)
    rows = []
    for key, found in groups.items():
        r, waits = found[0], queue.get(key, [])
        day = (r.when.astimezone(tz) if r.timed else r.when).date()
        rows.append({
            "title": r.title, "picture": picture_url(r.app, r.item_id), "banner": picture_url(r.app, r.item_id, "banner"),
            "when": " ".join(filter(None, [f"{day:%a} {day.day} {day:%b}", str(day.year) if day.year != today.year else ""])),
            "more": len(found) - 1, "links": _links(services, r), "day": day.isoformat(), "state": _standing(waits[0] if waits else None, iec),
            "downloads": [_brief(d, iec) for d in waits],
        })
    return {"rows": rows}


def _standing(d: Download | None, iec: bool) -> str:
    """Where a title that is not in the library is, in words."""
    if d is None:
        return "Not found yet"
    if d.state == "paused":
        if not d.left:  # how large it is shows only once it starts
            return "Paused"
        return f"Paused, {human_bytes(d.left, iec=iec).replace('.00 ', ' ')} left"
    return {"running": f"Downloading, {d.pct:.0f}%", "stuck": "Downloaded, but not imported",
            "done": "Downloaded, being imported"}.get(d.state, "In the download queue")


@router.get("/ui/ov-upcoming", response_class=HTMLResponse)
def ui_ov_upcoming(request: Request) -> HTMLResponse:
    dated, undated = _coming(request)
    silent = services_of(request).hub.upcoming_silent()
    return partial(request, "_ov_upcoming.html", {
        "rows": dated[:_SOON_SHOWN], "undated": len(undated), "silence": _silence(silent) if silent else ""})


_WEEK = {"monday": 0, "saturday": 5, "sunday": 6}
#: how many weeks the calendar goes back and ahead
_WEEKS = 53
_MONTHS = 12


def _asked_week(text: str | None, today: _dt.date, first_day: int) -> tuple[_dt.date, int]:
    """The first day of the week to show and how far it is from this one, kept within reach: every
    week is a question to Sonarr and Radarr."""
    this = today - _dt.timedelta(days=(today.weekday() - first_day) % 7)
    try:
        away = (_dt.date.fromisoformat(text or "") - this).days // 7
    except ValueError:
        away = 0
    away = min(max(away, -_WEEKS), _WEEKS)
    return this + _dt.timedelta(weeks=away), away


def _asked_month(text: str | None, today: _dt.date) -> tuple[_dt.date, int]:
    """Likewise for a month, named by any of its days."""
    this = today.replace(day=1)
    try:
        asked = _dt.date.fromisoformat(text or "")
        away = (asked.year - this.year) * 12 + asked.month - this.month
    except ValueError:
        away = 0
    away = min(max(away, -_MONTHS), _MONTHS)
    return _months_on(this, away), away


def _months_on(first: _dt.date, n: int) -> _dt.date:
    years, month = divmod(first.month - 1 + n, 12)
    return _dt.date(first.year + years, month + 1, 1)


def _day_cell(day: _dt.date, releases: list[Release], today: _dt.date) -> dict:
    """Two titles share the square, and a number stands for what does not fit."""
    pictures = list(dict.fromkeys(picture_url(r.app, r.item_id) for r in releases))[:2]
    n = len(releases)
    return {
        "date": day.isoformat(), "number": day.day, "count": n, "today": day == today, "pictures": pictures,
        "badge": "" if n <= len(pictures) else f"+{n - 2}" if len(pictures) == 2 else str(n),
        "label": f"{day.day} {day:%B}, {n or 'no'} release{'' if n == 1 else 's'}",
    }


@router.get("/ui/calendar", response_class=HTMLResponse)
def ui_calendar(
    request: Request, week: str | None = None, app: str | None = None, month: str | None = None,
) -> HTMLResponse:
    """One week, or with ``month`` the six weeks a month can lie in, so that every month is as tall."""
    services, tz = services_of(request), viewer_zone(request)
    now = _dt.datetime.now(_dt.UTC)
    today = now.astimezone(tz).date()
    start = _WEEK[services.config.web.week_start]
    if month is None:
        at, place = _asked_week(week, today, start)
        first, length, reach = at, 7, _WEEKS
        earlier, later = at - _dt.timedelta(weeks=1), at + _dt.timedelta(weeks=1)
    else:
        at, place = _asked_month(month, today)
        first, length, reach = at - _dt.timedelta(days=(at.weekday() - start) % 7), 42, _MONTHS
        earlier, later = _months_on(at, -1), _months_on(at, 1)
    days: dict[_dt.date, list[Release]] = {first + _dt.timedelta(days=n): [] for n in range(length)}
    for r in services.hub.releases(first, length):
        day = (r.when.astimezone(tz) if r.timed else r.when).date()
        if day in days and (app not in APPS or r.app == app):
            days[day].append(r)
    last, briefs = first + _dt.timedelta(days=6), _briefs(request)
    silent = services.hub.releases_silent(first, length)
    inside = {d: rows for d, rows in days.items() if month is None or d.month == at.month}
    return partial(request, "_calendar.html", {
        "at": at.isoformat(),
        "title": f"{at:%B %Y}" if month is not None else f"{first.day} {first:%b} to {last.day} {last:%b}"
                 + (f" {last.year}" if last.year != today.year else ""),
        "silence": _silence(silent) if silent else "",
        "names": [f"{d:%a}" for d in list(days)[:7]],
        "cells": [_day_cell(d, rows, today) | {"outside": d not in inside} for d, rows in days.items()],
        "chosen": (next((d for d, rows in inside.items() if rows), at) if place else today).isoformat(),
        "earlier": None if place <= -reach else earlier.isoformat(),
        "later": None if place >= reach else later.isoformat(),
        "lists": [{"date": d.isoformat(), "heading": f"{d:%A} {d.day} {d:%B}", "rows": [{
            "title": r.title, "picture": picture_url(r.app, r.item_id),
            "time": f"{r.when.astimezone(tz):%H:%M}" if r.timed else "", "have": r.have, "what": r.what,
            "links": _links(services, r), "downloads": briefs.get(f"{r.app}/{r.item_id}", []),
            "state": "In your library" if r.have else
            "Not out yet" if (r.when > now if r.timed else d > today) else "Not in your library",
        } for r in rows]} for d, rows in days.items()],
    })


# --- watching, apps and pictures ---------------------------------------------------------
@router.get("/ui/ov-watching", response_class=HTMLResponse)
def ui_ov_watching(request: Request) -> HTMLResponse:
    """Nothing at all when nobody is watching."""
    briefs = _briefs(request)
    return partial(request, "_ov_watching.html", {"rows": [
        {"w": w, "left": time_left(w.left_s), "downloads": briefs.get(w.at or "", [])}
        for w in services_of(request).hub.watching()]})


@router.get("/ui/ov-apps", response_class=HTMLResponse)
def ui_ov_apps(request: Request) -> HTMLResponse:
    services = services_of(request)
    snap = services.snapshot("docker")
    up = {c.name: c for c in snap.rows} if services.source_enabled("docker") and snap.ok else {}
    folder = services.config_path.parent / "icons"
    rows = []
    for a in services.config.apps:
        tone = None
        if a.container and up:
            c = up.get(a.container)
            tone = "fail" if c is None or not c.up else "warn" if c.health == "unhealthy" else "ok"
        rows.append({
            "name": a.name, "url": a.url, "tone": tone,
            "state": {"ok": "running", "warn": "not healthy", "fail": "not running"}.get(tone or "", ""),
            "icon": a.icon_name if (folder / f"{a.icon_name}.png").is_file() else None,
            "dark": (folder / f"{a.icon_name}-dark.png").is_file(),
        })
    return partial(request, "_ov_apps.html", {"rows": rows})


@router.get("/app-icon/{name}.png")
def app_icon(request: Request, name: str) -> Response:
    path = services_of(request).config_path.parent / "icons" / f"{name}.png"
    if not re.fullmatch(r"[\w-]+", name) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/picture/{source}/{item_id}/{kind}")
def picture(
    request: Request, source: Literal["sonarr", "radarr", "jellyfin"], item_id: str,
    kind: Literal["poster", "banner"],
) -> Response:
    if not re.fullmatch(r"[0-9a-fA-F]{1,36}" if source == "jellyfin" else r"[0-9]{1,10}", item_id):
        raise HTTPException(404)
    data = services_of(request).hub.picture(source, item_id, kind)
    if data is None:  # asked again soon: the service may only be restarting
        return Response(_BLANK, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=300"})
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800"})
