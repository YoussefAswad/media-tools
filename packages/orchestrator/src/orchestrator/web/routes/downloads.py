"""Downloads and history: the ledger and per-device WAN usage over any date range.

Reached from the Internet tab, which answers "how much is left and who used it" for the plan.

Two measurements live here on purpose. The ledger records what qBittorrent consumed for a
download; the WAN panels record what every device in the house actually pulled from the internet.
The ledger is a subset, so the tab shows both rather than letting one stand in for the other.
"""

from __future__ import annotations

import datetime as _dt
import re
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from orchestrator.config import QuotasConfig
from orchestrator.devices import Directory
from orchestrator.ledger import MANUAL, QBITTORRENT, DownloadRow
from orchestrator.monitor.wan import PAUSE_KEY, paused_until
from orchestrator.services import Services
from orchestrator.util import human_bytes, parse_bytes, parse_moment, parse_range
from orchestrator.wan_usage import fold_identities
from orchestrator.wan_usage import subtract as wan_subtract
from orchestrator.web.deps import KINDS, back, page, partial, require_ui_auth, services_of
from orchestrator.web.localtime import UTC_ZONE, day_label, local, to_utc, viewer_zone, zone
from orchestrator.web.plan import (
    Window,
    daily,
    owner_name,
    plan_iec,
    target_key,
    target_options,
)
from orchestrator.web.presenters import pager

router = APIRouter(dependencies=[Depends(require_ui_auth)])

#: entries on one page, and as many as a range can hold.
_SHOWN = 25
_ALL = 100_000

#: the router's name for a connection -> what it is.
_LINKS = {"wired": "Cable", "5g": "Wi-Fi, 5 GHz", "2.4g": "Wi-Fi, 2.4 GHz"}

_MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")


def _bounds(
    services: Services, tz: ZoneInfo, range: str | None, start: str | None, end: str | None
) -> tuple[str | None, str | None]:
    """The stretch of time the page is showing. Picked dates win, and mean the viewer's own days;
    else the current plan period (the default when there is one); else the preset range."""
    lo = to_utc(start or "", None, tz)
    hi = to_utc(_day_after(end), None, tz) if to_utc(end or "", None, tz) else None
    if lo or hi:
        last = hi - _dt.timedelta(seconds=1) if hi else None
        return lo.isoformat() if lo else None, last.isoformat() if last else None
    # The period's exact start, not midnight of its start date: a plan renewed at midday leaves
    # the downloads either side of it in different periods, and the ledger records a real time.
    latest = services.quota_periods.latest_start()
    if range in (None, "", "period") and latest:
        return latest, None
    return parse_range(range or "30d")


@router.get("/downloads", response_class=HTMLResponse)
def downloads_page(request: Request) -> HTMLResponse:
    has_period = services_of(request).quota_periods.latest_date() is not None
    return page(request, "downloads.html",
        {"kinds": KINDS, "has_period": has_period, "tz": viewer_zone(request).key,
         "default_iec": plan_iec(services_of(request), None)},
    )


@router.get("/ui/ledger", response_class=HTMLResponse)
def ui_ledger(
    request: Request,
    range: str | None = None,
    start: str | None = None,
    end: str | None = None,
    type: str | None = None,
    source: str | None = None,
    q: str | None = None,
    units: str | None = None,
    page: int = 1,
) -> HTMLResponse:
    services, tz = services_of(request), viewer_zone(request)
    lo, hi = _bounds(services, tz, range, start, end)
    src = source if source in (QBITTORRENT, MANUAL) else None
    rows = services.ledger.list(start=lo, end=hi, kind=type or None, source=src, q=q, limit=_ALL)
    rows.sort(key=lambda r: r.completed_at or r.recorded_at, reverse=True)
    view = pager(page, _SHOWN, len(rows))
    cfg, who, iec = services.config.quotas, services.devices(), plan_iec(services, units)
    return partial(request, "_ledger.html", {
        "rows": [_entry(r, cfg, who, tz) for r in rows[max(0, view["first"] - 1) : view["last"]]],
        "total": sum(r.total_bytes for r in rows),
        "pager": view,
        "kinds": KINDS,
        "iec": iec,
        # Attribution is edited per row, not through the byte-editing form beside it. See
        # Ledger.set_attribution for why the two must not share the `edited` flag.
        "devices": _device_options(services),
        "targets": target_options(cfg),
        "server_device": cfg.server_device,
        "tz": tz.key,
    })


def _entry(r: DownloadRow, cfg: QuotasConfig, who: Directory, tz: ZoneInfo) -> dict:
    ts = r.completed_at or r.recorded_at
    when = local(ts, tz)
    # A stored midnight is a day somebody typed with no time, so it names that day everywhere.
    whole_day = ts[11:19] in ("", "00:00:00")
    day = day_label(_dt.date.fromisoformat(ts[:10]) if whole_day else when.date())
    return {
        "id": r.id, "name": r.name, "notes": r.notes or "", "kind": r.kind or "",
        "down": r.downloaded_bytes, "up": r.uploaded_bytes, "total": r.total_bytes,
        "when": day if whole_day else f"{day}, {when:%H:%M}",
        "manual": r.source == MANUAL, "edited": bool(r.edited),
        "moment": f"{local(r.completed_at, tz):%Y-%m-%dT%H:%M}" if r.completed_at else "",
        "device": r.device or "", "device_label": who.resolve(r.device) if r.device else "",
        "quota": r.quota or "", "target": target_key(cfg, r.quota),
        "default": owner_name(cfg, who, r.device),
    }


def _device_options(services: Services) -> list[str]:
    """Device identities a download could plausibly have come from.

    Everything the router has seen, plus the two named in config — so the list is right on a
    fresh install (nothing seen yet) and on a household whose gaming PC has been off all period.
    """
    cfg = services.config.quotas
    who = services.devices()
    named = [who.resolve(n) for n in (cfg.server_device, cfg.games_device) if n]
    # An address in config is a device the router has already named, or has since forgotten.
    listed = [who.resolve(n) for n in cfg.devices if not _MAC.fullmatch(n)]
    return sorted(dict.fromkeys(who.labels() + named + listed))


@router.post("/downloads/add")
def downloads_add(
    request: Request,
    name: str = Form(...),
    kind: str = Form("other"),
    downloaded: str = Form("0"),
    uploaded: str = Form("0"),
    size: str = Form("0"),
    completed_at: str = Form(""),
    notes: str = Form(""),
    tz: str = Form(""),
) -> Response:
    services_of(request).ledger.add_manual(
        name=name.strip() or "Untitled",
        kind=kind.strip() or "other",
        downloaded_bytes=parse_bytes(downloaded),
        uploaded_bytes=parse_bytes(uploaded),
        size_bytes=parse_bytes(size),
        completed_at=_moment(completed_at, zone(tz) or viewer_zone(request)),
        notes=(notes.strip() or None),
    )
    return RedirectResponse("/downloads", status_code=303)


@router.post("/downloads/{row_id}/edit")
def downloads_edit(
    request: Request,
    row_id: int,
    name: str = Form(...),
    kind: str = Form("other"),
    downloaded: str = Form("0"),
    uploaded: str = Form("0"),
    completed_at: str = Form(""),
    notes: str = Form(""),
    tz: str = Form(""),
) -> Response:
    ledger = services_of(request).ledger
    row = ledger.get(row_id)
    if row is not None:
        ledger.update(
            row_id,
            name=name.strip() or "Untitled",
            kind=kind.strip() or "other",
            downloaded_bytes=_size(downloaded, row.downloaded_bytes),
            uploaded_bytes=_size(uploaded, row.uploaded_bytes),
            completed_at=_same_minute(
                _moment(completed_at, zone(tz) or viewer_zone(request)), row.completed_at),
            notes=(notes.strip() or None),
        )
    return RedirectResponse("/downloads", status_code=303)


def _moment(text: str, tz: ZoneInfo) -> str | None:
    """A form's date and time in the zone it was drawn in, as UTC. A date alone names a day."""
    if "T" not in text:
        return parse_moment(text)
    date, _, clock = text.partition("T")
    when = to_utc(date, clock, tz)
    return when.isoformat() if when else None


def _size(text: str, was: int) -> int:
    """Bytes from the form. The form shows them rounded, so a field left alone keeps the exact
    number instead of taking the rounded one."""
    return was if text.strip() in {human_bytes(was), human_bytes(was, iec=True)} else parse_bytes(text)


def _same_minute(new: str | None, was: str | None) -> str | None:
    """Likewise for the time, which the form shows to the minute."""
    if new and was and new[:16] == local(was, UTC_ZONE).isoformat()[:16]:
        return was
    return new


@router.post("/downloads/{row_id}/delete")
def downloads_delete(request: Request, row_id: int) -> Response:
    services_of(request).ledger.delete(row_id)
    return RedirectResponse("/downloads", status_code=303)


# --- WAN usage (per-device, from the router) ------------------------------------------------


def _wan_bounds(
    services: Services, tz: ZoneInfo, range: str | None, start: str | None, end: str | None
) -> tuple[str | None, str | None]:
    """The same window for the router's record, which is kept in whole days. Picked dates are
    those days by name: turning them into instants would pull in a neighbouring day."""
    if start or end:
        days = [d if d and to_utc(d, None, tz) else None for d in (start, end)]
        if any(days):
            return days[0], days[1]
    return _bounds(services, tz, range, start, end)


@router.get("/ui/history-use", response_class=HTMLResponse)
def ui_history_use(
    request: Request, range: str | None = None, start: str | None = None,
    end: str | None = None, units: str | None = None,
) -> HTMLResponse:
    """What the whole house used, by day and by device, and how much of it the downloads below
    explain. The gap between the two is the point, so neither stands in for the other."""
    services, tz = services_of(request), viewer_zone(request)
    if not services.source_enabled("wan"):
        return partial(request, "_history_use.html", {"enabled": False})
    lo, hi = _wan_bounds(services, tz, range, start, end)
    period = services.quota_periods.latest()
    # "This period" divides its start day the way the Internet page does; any other window is
    # whole days.
    this_period = period is not None and not (start or end) and range in (None, "", "period")
    off = services.period_subtraction(period, side="after") if this_period else {}
    win = Window(lo, hi, None, off, period.start_date if this_period else None, False)
    who = services.devices()
    devices = fold_identities(wan_subtract(services.wan.by_device(start=lo, end=hi), off), who)
    down, up = sum(d.rx for d in devices), sum(d.tx for d in devices)
    live = _live_rates(services, who)
    return partial(request, "_history_use.html", {
        "enabled": True,
        "total": down + up, "down": down, "up": up,
        "chart": daily(services, win, 0),
        "tracked": _tracked(services, lo, hi, tz),
        "rows": [
            {"host": d.host, "addresses": len(d.macs), "kind": _LINKS.get(d.kind or "", d.kind),
             "rx": d.rx, "tx": d.tx, "total": d.total, "rate": live.get(d.host),
             "share": d.total / (down + up) * 100 if down + up else 0}
            for d in devices
        ],
        "iec": plan_iec(services, units),
    })


def _live_rates(services: Services, who: Directory) -> dict[str, int]:
    """What each device is using right now. By device and not by address: a phone that has taken
    a new address since would otherwise look idle while it downloads. Summed, because a device
    can be live under several at once."""
    snap = services.snapshot("wan")
    live: dict[str, int] = {}
    if snap.ok and snap.data is not None and not snap.data.paused:
        for d in snap.data.devices:
            name = who.label(d.mac, d.host)
            live[name] = live.get(name, 0) + d.curr_rx + d.curr_tx
    return live


def _tracked(services: Services, lo: str | None, hi: str | None, tz: ZoneInfo) -> dict | None:
    """How much of the household's use is a download listed here.

    Only over days the router's record *fully* covers. It begins partway through the day it was
    switched on while the ledger holds all of that day, so counting it made the share read a
    confident 100% off a record twenty minutes old. Until a whole day exists there is nothing
    honest to divide, and only the start is shown.
    """
    first = services.wan.first_day()
    if not first:
        return None
    since = day_label(_dt.date.fromisoformat(first))
    full_from = _day_after(first)
    share_lo = max(lo or "", f"{full_from}T00:00:00+00:00")
    covered = services.wan.totals(start=share_lo, end=hi)["total"]
    if not covered:
        return {"since": since, "pct": None}
    ledger = services.ledger.totals(start=share_lo, end=hi)["total"]
    return {"since": since, "pct": round(min(ledger / covered, 1.0) * 100)}


def _day_after(day: str) -> str:
    """The YYYY-MM-DD after ``day`` — the first day WAN recording covers end to end."""
    return (_dt.date.fromisoformat(day) + _dt.timedelta(days=1)).isoformat()


@router.get("/ui/wan-pause", response_class=HTMLResponse)
def ui_wan_pause(request: Request) -> HTMLResponse:
    """The polling pause control. Only rendered when the source is configured at all."""
    services = services_of(request)
    if not services.source_enabled("wan"):
        return HTMLResponse("")
    until = paused_until(services.queue.get_meta)
    snap = services.snapshot("wan")
    return partial(
        request,
        "_wan_pause.html",
        {
            "paused_until": until,
            "minutes_left": (
                max(1, round((until - _dt.datetime.now(_dt.UTC)).total_seconds() / 60))
                if until
                else 0
            ),
            "unreachable": snap.ok is False,
            "default_minutes": 15,
        },
    )


@router.post("/wan/pause")
def wan_pause(request: Request, minutes: int = Form(15)) -> Response:
    """Stop polling the router for a while.

    Stored as a deadline rather than a flag so it lifts itself: the router accepts one admin
    session, so this exists to hand it back while you are in the router's own UI — and a pause
    left on by accident would quietly stop recording the household's usage.
    """
    minutes = max(1, min(int(minutes or 15), 240))
    until = _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=minutes)
    services_of(request).queue.set_meta(PAUSE_KEY, until.isoformat(timespec="seconds"))
    return back(request, "/internet")


@router.post("/wan/resume")
def wan_resume(request: Request) -> Response:
    services_of(request).queue.set_meta(PAUSE_KEY, None)
    return back(request, "/internet")
