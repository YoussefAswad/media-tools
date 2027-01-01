"""The internet plan as the UI shows it: what is left, how fast it is going, and who used it.

Shared by the Overview and the Internet tab, so the two can never disagree. Usage comes through
``Services.attribution``, the seam the quota alert reads as well.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import Request

from orchestrator.config import QuotasConfig
from orchestrator.devices import Directory
from orchestrator.ledger import QuotaPeriod
from orchestrator.quota import WARN_PCT, Attribution
from orchestrator.services import Services
from orchestrator.util import parse_bytes
from orchestrator.web.localtime import day_label, local

GIB = 1024**3
PLAN_UNITS = ("GB", "GiB", "TB", "TiB")
_FACTOR = {"GB": 1000**3, "GiB": GIB, "TB": 1000**4, "TiB": 1024**4}

#: Plans renew monthly, so a period older than the longest month has probably missed a renewal.
STALE_DAYS = 31
#: Beyond this many bars the chart groups days into weeks, or they get too thin to see.
_MAX_BARS = 62


def is_gib(limit_bytes: int) -> bool:
    """Whether a plan was entered in binary units. A whole number of GiB is never a sensible
    number of GB, so the byte count itself says which was meant and nothing else is stored."""
    return limit_bytes > 0 and limit_bytes % GIB == 0


def plan_iec(services: Services, units: str | None) -> bool:
    """GiB or GB for this render: the viewer's own choice, else the unit the plan is written in.

    The second half is what makes the page agree with the provider's without being told to.
    """
    if units:
        return units.lower() in ("iec", "binary", "gib")
    period = services.quota_periods.latest()
    return period is not None and is_gib(period.limit_bytes)


def iec_of(request: Request, units: str | None = None) -> bool:
    """The same, where the viewer's choice is kept in a cookie by the app."""
    return plan_iec(request.app.state.services, units or request.cookies.get("units"))


def limit_parts(limit_bytes: int) -> tuple[str, str]:
    """A limit as the number and unit to put back in the form. Exact, so that opening the form
    and saving it unchanged never moves the limit."""
    if limit_bytes <= 0:
        return "", "GB"
    unit = "GiB" if is_gib(limit_bytes) else "GB"
    number = (Decimal(limit_bytes) / _FACTOR[unit]).normalize()
    return f"{number:f}", unit


def parse_limit(number: str, unit: str) -> int | None:
    """Bytes from the form's number and unit. 0 for blank (no limit), None for nonsense."""
    text = (number or "").strip()
    if not text:
        return 0
    if text[-1].isdigit() and unit in PLAN_UNITS:
        text = f"{text} {unit}"
    size = parse_bytes(text)
    return size if size > 0 else None


@dataclass(frozen=True)
class Window:
    """The stretch of time a page is showing. ``period`` is None for all time."""

    start: str | None
    end: str | None
    period: QuotaPeriod | None
    #: what to take off so a divided start day lands on one side only (per MAC).
    subtract: dict[str, tuple[int, int]]
    #: the day ``subtract`` comes off.
    split_day: str | None
    current: bool


def window(services: Services, which: str | None = None) -> Window:
    """``current`` (default), ``previous``, or ``all``. With no period set up, everything."""
    periods = services.quota_periods
    latest = periods.latest()
    if which == "all" or latest is None:
        return Window(None, None, None, {}, None, latest is None)
    if which == "previous":
        prev = periods.previous()
        return Window(
            prev.effective_start if prev else None, latest.effective_start, prev,
            services.period_subtraction(latest, side="before"), latest.start_date, False,
        )
    return Window(
        latest.effective_start, None, latest,
        services.period_subtraction(latest, side="after"), latest.start_date, True,
    )


def usage(services: Services, win: Window) -> Attribution:
    return services.attribution(win.start, win.end, subtract=win.subtract)


def tone_of(pct: float | None) -> str:
    if pct is None:
        return ""
    return "over" if pct >= 100 else ("warn" if pct >= WARN_PCT else "ok")


def plan_view(
    services: Services, win: Window, result: Attribution, tz: ZoneInfo,
    now: _dt.datetime | None = None,
) -> dict:
    """The headline figures for a window.

    Usage falls back to the download ledger only where the router has never been recorded, and
    ``measured`` says so: the ledger knows about downloads and nothing else, and it once offered
    732 GB of an 800 GB plan that was already spent.
    """
    now = now or _dt.datetime.now(_dt.UTC)
    today = now.astimezone(tz).date()
    first = services.wan.first_day()
    measured = first is not None
    used = result.household if measured else services.ledger.totals(
        start=win.start, end=win.end)["total"]
    period = win.period
    limit = period.limit_bytes if period else 0
    pct = used / limit * 100 if limit else None
    view: dict = {
        "used": used, "limit": limit, "left": limit - used, "pct": pct, "tone": tone_of(pct),
        "measured": measured, "current": win.current, "per_day": None, "days_left": None,
        "since": None, "until": None, "age_days": 0, "stale": False, "missing_from": None,
    }
    if win.end:
        view["until"] = day_label(local(win.end, tz).date(), today=today)
    if period is None:
        return view

    renewed = local(period.starts_at, tz)
    view["since"] = day_label(renewed.date(), today=today)
    counted_from = _dt.datetime.fromisoformat(period.effective_start)
    if first and first > period.effective_start[:10]:
        view["missing_from"] = day_label(_dt.date.fromisoformat(first), today=today)
        counted_from = _dt.datetime.fromisoformat(f"{first}T00:00:00+00:00")
    if win.current:
        view["age_days"] = (today - renewed.date()).days
        view["stale"] = bool(limit) and view["age_days"] > STALE_DAYS
        elapsed = (now - counted_from).total_seconds() / 86400
        if measured and used and elapsed >= 1:
            view["per_day"] = used / elapsed
            if view["left"] > 0:
                view["days_left"] = view["left"] / view["per_day"]
    if period.mid_day:
        counts = local(period.effective_start, tz)
        view["boundary"] = {
            "exact": bool(period.split_captured),
            "renewed": f"{view['since']} at {renewed:%H:%M}",
            "counts_from": f"{day_label(counts.date(), today=today)} at {counts:%H:%M}",
            "lost": services.wan.totals(start=period.start_date, end=period.start_date)["total"],
        }
    return view


def daily(services: Services, win: Window, limit: int) -> dict:
    """Bars for the usage chart, from the router. Grouped into weeks once days get too thin."""
    series = {
        _dt.date.fromisoformat(day): rx + tx
        for day, rx, tx in services.wan.daily_series(start=win.start, end=win.end)
    }
    if not series:
        return {"bars": [], "weekly": False, "over_from": None}
    if win.split_day and (split := _dt.date.fromisoformat(win.split_day)) in series:
        off = sum(rx + tx for rx, tx in win.subtract.values())
        series[split] = max(0, series[split] - off)
    first, last = min(series), max(series)
    span = (last - first).days + 1
    step = 7 if span > _MAX_BARS else 1
    peak, running, over_from, bars = 0, 0, None, []
    for offset in range(0, span, step):
        start = first + _dt.timedelta(days=offset)
        total = sum(series.get(start + _dt.timedelta(days=i), 0) for i in range(step))
        running += total
        over = bool(limit) and running > limit
        if over and over_from is None:
            over_from = day_label(start)
        peak = max(peak, total)
        bars.append({"day": day_label(start), "bytes": total, "over": over})
    for bar in bars:
        bar["height"] = bar["bytes"] / peak * 100 if peak else 0
    busiest = max(bars, key=lambda b: b["bytes"])
    return {"bars": bars, "weekly": step == 7, "over_from": over_from, "busiest": busiest}


def people_options(cfg: QuotasConfig) -> list[dict]:
    """People by their own name, never by the quota they count to: three people who share a pot
    would otherwise all read "Household" in the list you pick from."""
    return sorted(
        ({"key": key, "name": cfg.person_name(key)} for key in cfg.people),
        key=lambda p: p["name"].casefold(),
    )


def target_options(cfg: QuotasConfig) -> list[dict]:
    """What a download can count toward: every person, then the pots that are nobody's own."""
    pots = [
        {"key": key, "name": cfg.label_of(key)}
        for key in sorted(cfg.resolved_quotas()) if cfg.destination(key) == (key, "")
    ]
    return people_options(cfg) + pots


def target_key(cfg: QuotasConfig, stored: str | None) -> str:
    """A stored target as the option that stands for it, or "" for "wherever its device does"."""
    destination = cfg.destination(stored or "")
    return (destination[1] or destination[0]) if destination else ""


def owner_name(cfg: QuotasConfig, who: Directory, device: str | None) -> str:
    """Whose usage a download is when nothing was said about it."""
    owner = who.owner(who.resolve(device or cfg.server_device))
    return cfg.person_name(owner) if owner in cfg.people else cfg.label_of(cfg.default_quota)


def people_rows(result: Attribution, cfg: QuotasConfig, who: Directory) -> list[dict]:
    """One row per person, plus one for devices nobody owns and one for downloads that count to a
    shared pot. The rows always add up to the household total: each byte is in exactly one.

    A person with a quota to themselves carries its allocation. In a shared quota the allocation
    belongs to the group, so it becomes a heading above its people.
    """
    def named(person: str, quota: str) -> str:
        return cfg.person_name(person) if person else cfg.label_of(quota)

    def moved_in(quota: str, person: str = "") -> list[dict]:
        return [
            {"name": r.name, "bytes": r.moved, "into": True,
             "other": named(r.from_person, r.from_quota)}
            for r in result.reassignments
            if r.moved and (r.to_quota, r.to_person) == (quota, person)
        ]

    def row(key: str, label: str, used: int, devices, *, allocation: int = 0, moved=(),
            heading: bool = False, person: str = "", share_of: int = 0) -> dict:
        hosts = {d.host for d in devices}
        given = [
            {"name": r.name, "bytes": r.moved, "into": False,
             "other": named(r.to_person, r.to_quota)}
            for r in result.reassignments if r.moved and r.device in hosts
        ]
        pct = used / allocation * 100 if allocation else None
        # Over the allocation the bar is the usage and the tick shows where the limit was. People who
        # share a limit are measured against that, so their bars add up to the one above them.
        scale = max(used, allocation) if allocation else (share_of or result.household or 1)
        return {
            "key": key, "label": label, "person": person, "member": bool(share_of), "used": used, "allocation": allocation, "pct": pct,
            "tone": tone_of(pct), "heading": heading,
            "width": max(0.0, min(used / scale * 100, 100)) if scale else 0,
            "tick": allocation / scale * 100 if pct and pct > 100 else None,
            "devices": [{"host": d.host, "total": d.total, "owner": who.owner(d.host)}
                        for d in devices],
            "moves": [*moved, *given],
        }

    rows: list[dict] = []
    for q in result.quotas:
        owners = [p for p in q.people if p.key]
        if not q.shared and len(owners) <= 1 and len(owners) == len(q.people):
            if q.used or q.allocation or owners:
                rows.append(row(
                    f"quota:{q.key}", q.label, q.used, q.devices, allocation=q.allocation,
                    moved=moved_in(q.key, owners[0].key if owners else ""),
                    person=owners[0].key if owners else ""))
            continue
        if q.allocation:
            rows.append(row(f"quota:{q.key}", q.label, q.used, (), allocation=q.allocation,
                            heading=True))
        share_of = max(q.used, q.allocation) if q.allocation else 0
        for person in q.people:
            rows.append(row(
                f"person:{person.key}" if person.key else f"nobody:{q.key}",
                person.label if person.key else "Not assigned", person.used, person.devices,
                moved=moved_in(q.key, person.key) if person.key else (),
                person=person.key, share_of=share_of))
        if q.pooled:
            rows.append(row(f"moved:{q.key}", f"Downloads for {q.label}", q.pooled, (),
                            moved=moved_in(q.key), share_of=share_of))
    return rows
