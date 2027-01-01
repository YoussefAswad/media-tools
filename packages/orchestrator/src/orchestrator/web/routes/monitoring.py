"""The System tab: disks, alerts, host system, drive SMART, containers and the router."""

from __future__ import annotations

import datetime as _dt

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from orchestrator.monitor import read_disk
from orchestrator.monitor.wan import paused_until
from orchestrator.util import human_bytes, human_uptime, humanize_days
from orchestrator.web.deps import page, partial, require_ui_auth, services_of
from orchestrator.web.localtime import day_label, local, viewer_zone, when_label
from orchestrator.web.plan import iec_of
from orchestrator.web.presenters import (
    DISK_TONE,
    EVENT_TONE,
    EVENT_WORDS,
    container_row,
    disk_growth,
    rule_tone,
)

router = APIRouter(dependencies=[Depends(require_ui_auth)])

@router.get("/monitoring", response_class=HTMLResponse)
def monitoring_page(request: Request) -> HTMLResponse:
    return page(request, "monitoring.html", {})


@router.get("/ui/mon-alerts", response_class=HTMLResponse)
def ui_mon_alerts(request: Request) -> HTMLResponse:
    """The heading of the page and whatever is wrong right now."""
    tz = viewer_zone(request)
    return partial(request, "_mon_alerts.html", {"alerts": [
        {"label": a.label, "crit": a.severity == "crit", "detail": a.detail or "",
         "since": when_label(a.since, tz) if a.since else ""}
        for a in services_of(request).alerts.active()
    ]})


@router.get("/ui/mon-disks", response_class=HTMLResponse)
def ui_mon_disks(request: Request) -> HTMLResponse:
    services = services_of(request)
    disks = []
    for watch in services.config.monitoring.disks:
        rep = read_disk(watch)
        if rep is None:
            disks.append({"label": watch.label, "path": str(watch.path), "missing": True})
            continue
        rate, eta = disk_growth(services, rep)
        disks.append({
            "label": rep.label, "path": rep.path, "missing": False,
            "tone": DISK_TONE.get(rep.severity, ""), "pct": min(rep.pct, 100),
            "free": rep.free, "used": rep.used, "total": rep.total, "rate": rate, "eta": eta,
        })
    return partial(request, "_mon_disks.html", {"disks": disks})


@router.get("/ui/mon-events", response_class=HTMLResponse)
def ui_mon_events(request: Request) -> HTMLResponse:
    tz = viewer_zone(request)
    return partial(request, "_mon_events.html", {"events": [
        {"when": when_label(e["ts"], tz) if e["ts"] else "", "label": e["label"],
         "what": EVENT_WORDS.get(e["kind"], e["kind"]), "detail": e["detail"] or "",
         "tone": EVENT_TONE.get(e["kind"]) or ("fail" if e["severity"] == "crit" else "warn")}
        for e in services_of(request).alerts.recent_events(limit=50)
    ]})


@router.get("/ui/mon-system", response_class=HTMLResponse)
def ui_mon_system(request: Request) -> HTMLResponse:
    services = services_of(request)
    mon, snap = services.config.monitoring, services.snapshot("system")
    s, rows, iec = snap.data, [], iec_of(request)
    if s is not None:
        rows.append({"name": "Processor", "text": f"{s.cpu_load:.0f}% busy"})
        if s.cpu_temp is not None:
            rows.append({"name": "Processor heat", "text": f"{s.cpu_temp:.0f} °C",
                         "tone": rule_tone(s.cpu_temp, mon.cpu_temp_alert)})
        rows += [
            {"name": "Memory", "tone": rule_tone(s.mem_pct, mon.mem_alert),
             "text": f"{human_bytes(s.mem_used, iec=iec)} of {human_bytes(s.mem_total, iec=iec)}, {s.mem_pct:.0f}%"},
            {"name": "Network", "text": f"{human_bytes(s.net_down, iec=iec)}/s in, "
                                        f"{human_bytes(s.net_up, iec=iec)}/s out"},
            {"name": "Running for", "text": human_uptime(s.uptime_s) or "Not known"},
        ]
    return partial(request, "_mon_system.html", {
        "enabled": services.source_enabled("system"), "status": snap.ok,
        "rows": rows, "cpu_model": s.cpu_model if s else "",
    })


@router.get("/ui/mon-smart", response_class=HTMLResponse)
def ui_mon_smart(request: Request) -> HTMLResponse:
    services = services_of(request)
    mon = services.config.monitoring
    smart = services.snapshot("smart")
    rows = []
    for d in smart.rows:
        hot = d.temp is not None and rule_tone(d.temp, mon.smart_temp_alert)
        facts = [f"{d.temp} °C"] if d.temp is not None else []
        if d.power_on_hours:
            facts.append(f"on for {humanize_days(d.power_on_hours / 24)}")
        rows.append({
            "name": d.name, "model": d.model, "facts": ", ".join(facts),
            "tone": "fail" if not d.passed else (hot or "ok"),
            "health": "Failing" if not d.passed else ("Healthy, but hot" if hot in ("warn", "fail")
                                                      else "Healthy"),
        })
    ctx = {"rows": rows, "enabled": services.source_enabled("smart"), "status": smart.ok}
    return partial(request, "_mon_smart.html", ctx)


@router.get("/ui/mon-backups", response_class=HTMLResponse)
def ui_mon_backups(request: Request) -> HTMLResponse:
    services, tz = services_of(request), viewer_zone(request)
    snap = services.snapshot("backups")
    report, ctx = snap.data, {}
    if report is not None:
        last = report.last_day
        start = last - _dt.timedelta(days=29)
        days = [last - _dt.timedelta(days=n) for n in range(min(29, (last - min(report.days)).days), -1, -1)]
        most = max(report.days.get(d, 0) for d in days)
        bars = [{"day": day_label(d), "bytes": report.days.get(d, 0), "over": False,
                 "height": 100 * report.days.get(d, 0) / most if most else 0} for d in days]
        ctx = {
            "rows": [{
                "name": b.name.capitalize(), "uploaded": b.uploaded, "offsite": "offsite" in b.made,
                "places": [{"where": where, "old": place in b.old,
                            "when": when_label(b.made[place].isoformat(), tz)}
                           for place, where in (("local", "Here"), ("offsite", "Off-site"))
                           if place in b.made],
            } for b in report.backups],
            "last": day_label(last), "last_total": report.days[last],
            "month": sum(report.days.get(d, 0) for d in days),
            # a chart of one or two nights says nothing
            "chart": {"bars": bars, "weekly": False,
                      "busiest": max(bars, key=lambda b: b["bytes"])} if len(bars) > 2 else None,
            "days": len(bars),
            "biggest": [(title, _biggest(report, since)) for title, since in (
                ("Biggest that night", last), (f"Biggest in {len(bars)} days", start),
            ) if since == last or len(bars) > 1],
        }
    return partial(request, "_mon_backups.html", {
        "enabled": services.source_enabled("backups"), "status": snap.ok, **ctx,
    })


def _biggest(report, since: _dt.date) -> list[dict]:
    return [{"name": folder.rstrip("/").rsplit("/", 1)[-1], "path": folder, "backup": name, "bytes": size}
            for name, folder, size in report.biggest(since)]


@router.get("/ui/mon-containers", response_class=HTMLResponse)
def ui_mon_containers(request: Request) -> HTMLResponse:
    services = services_of(request)
    watch = set(services.config.monitoring.docker.watch)
    docker = services.snapshot("docker")
    # what is wrong first, then the ones an alert watches, then by name
    rank = {"fail": 0, "warn": 1, "": 2}
    updates = {(i.name, i.image_id) for i in services.snapshot("updates").rows if i.update}
    rows = sorted((container_row(c, watch, updates) for c in docker.rows),
                  key=lambda r: (rank.get(r["tone"], 3), not r["watched"], r["name"]))
    ctx = {
        "rows": rows,
        "bad": [r for r in rows if r["tone"] != "ok"],
        "updates": [r["name"] for r in rows if r["outdated"]],
        "enabled": services.source_enabled("docker"),
        "status": docker.ok,  # None = collecting, True = ok, False = unreachable
    }
    return partial(request, "_mon_containers.html", ctx)


@router.get("/ui/mon-wan", response_class=HTMLResponse)
def ui_mon_wan(request: Request) -> HTMLResponse:
    """What each device is using right now. Reads the worker's snapshot, never the router: it
    accepts one session at a time (see pitfall 11's regression)."""
    services, tz = services_of(request), viewer_zone(request)
    snap = services.snapshot("wan")
    data = snap.data
    now = _dt.datetime.now(_dt.UTC)
    # Read the durable flag, not the snapshot's copy of it: the snapshot only learns about a pause
    # on the next collection, so between pressing Pause and the next poll this panel would keep
    # rendering the last rates as if they were live.
    until = paused_until(services.queue.get_meta) or (data.paused_until if data else None)
    who, rates = services.devices(), {}
    for d in data.devices if data else []:
        name = who.label(d.mac, d.host)
        rx, tx = rates.get(name, (0, 0))
        rates[name] = (rx + d.curr_rx, tx + d.curr_tx)
    # The router's record changes day at midnight UTC, so that is the moment named on the page.
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day = midnight.date().isoformat()
    return partial(request, "_mon_wan.html", {
        "enabled": services.source_enabled("wan"),
        "status": snap.ok,
        "rows": sorted(({"name": n, "rx": rx, "tx": tx} for n, (rx, tx) in rates.items()),
                       key=lambda r: r["rx"] + r["tx"], reverse=True),
        "rate_rx": data.rate_rx if data else 0,
        "rate_tx": data.rate_tx if data else 0,
        "today": services.wan.totals(start=day, end=day)["total"],
        "today_from": when_label(midnight.isoformat(), tz, now),
        "last_poll": f"{local(data.last_poll, tz):%H:%M:%S}" if data and data.last_poll else None,
        "paused_until": until,
        "minutes_left": max(1, round((until - now).total_seconds() / 60)) if until else 0,
    })
