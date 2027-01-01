"""The Overview: what needs you, what is running, what is left of the plan, what happened."""

from __future__ import annotations

import datetime as _dt
import re
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from orchestrator.monitor import read_disk
from orchestrator.queue import DEAD, FAILED, PROCESSING, QUEUED, Job
from orchestrator.services import Services
from orchestrator.util import human_bytes
from orchestrator.web.deps import has_arrs, page, partial, require_ui_auth, services_of, wants_data
from orchestrator.web.localtime import viewer_zone, when_label
from orchestrator.web.outcomes import outcome
from orchestrator.web.plan import iec_of, people_rows, plan_view, usage, window
from orchestrator.web.presenters import job_title, running_row

router = APIRouter(dependencies=[Depends(require_ui_auth)])

#: how many failed jobs are spelled out before the rest become a count.
_FAILED_SHOWN = 3
_RECENT_SHOWN = 6
_SHOWS_SHOWN = 3
_EPISODE = re.compile(r"(.+?) - S\d+E\d+")


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    return page(request, "overview.html", {"arrs": has_arrs(request)})


@router.get("/ui/ov-state", response_class=HTMLResponse)
def ui_ov_state(request: Request) -> HTMLResponse:
    queue = services_of(request).queue
    counts = queue.counts()
    return partial(request, "_ov_state.html", {
        "paused": queue.is_paused(),
        "running": counts.get(PROCESSING, 0),
        "waiting": counts.get(QUEUED, 0),
    })


@router.get("/ui/ov-attention", response_class=HTMLResponse)
def ui_ov_attention(request: Request, units: str | None = None) -> HTMLResponse:
    """Everything that wants a person, or nothing at all: an empty panel takes no space."""
    services = services_of(request)
    items = _plan_items(request, services, units)
    if services.source_enabled("wan") and services.snapshot("wan").ok is False:
        items.append({
            "title": "The router is not answering",
            "text": "Internet use is not being counted until it does.",
            "links": [("/monitoring", "Open System")],
        })
    failed = services.queue.list(statuses=(FAILED, DEAD), limit=_FAILED_SHOWN)
    counts = services.queue.counts()
    for job in failed:
        tries = f"Tried {job.attempts} time{'' if job.attempts == 1 else 's'}."
        error = (job.error or "").strip()
        items.append({
            "title": f"{job_title(job)} failed",
            "text": f"{tries} {error[:180]}{'…' if len(error) > 180 else ''}".strip(),
            "retry": job.id,
            "links": [(f"/jobs/{job.id}", "Details")],
        })
    more = counts.get(FAILED, 0) + counts.get(DEAD, 0) - len(failed)
    if more > 0:
        items.append({"title": f"{more} more failed", "text": "",
                      "links": [("/jobs", "Open Activity")]})
    for alert in services.alerts.active():
        items.append({"title": alert.label, "text": alert.detail or "",
                      "links": [("/monitoring", "Open System")]})
    return partial(request, "_ov_attention.html", {"items": items})


def _plan_items(request: Request, services: Services, units: str | None) -> list[dict]:
    win = window(services)
    if win.period is None:
        return []
    result = usage(services, win)
    v = plan_view(services, win, result, viewer_zone(request))
    iec = iec_of(request, units)

    def size(n: float) -> str:
        return human_bytes(n, iec=iec).replace(".00 ", " ")

    items = []
    links = [("/internet", "Who used it")]
    if v["stale"]:
        links.insert(0, ("/internet#renewed-earlier", "Enter the renewal"))
    stale = f" This period is {v['age_days']} days old. Has the plan renewed?" if v["stale"] else ""
    if v["tone"] == "over":
        items.append({"title": f"{size(-v['left'])} over the internet plan",
                      "text": f"{size(v['used'])} of {size(v['limit'])}.{stale}", "links": links})
    elif v["tone"] == "warn":
        items.append({"title": f"{size(v['left'])} of internet left",
                      "text": f"{round(v['pct'])}% of the plan is used.{stale}", "links": links})
    elif v["stale"]:
        items.append({"title": "Has the internet plan renewed?",
                      "text": f"This period is {v['age_days']} days old.", "links": links})
    for row in people_rows(result, services.config.quotas, services.devices()):
        if row["tone"] == "over":
            items.append({
                "title": f"{row['label']} is over their share",
                "text": f"{size(row['used'])} of {size(row['allocation'])}.",
                "links": [("/internet#who", "Who used it")],
            })
    return items


@router.get("/ui/ov-now", response_class=HTMLResponse)
def ui_ov_now(request: Request) -> HTMLResponse:
    services = services_of(request)
    queue = services.queue
    waiting = queue.list(statuses=(QUEUED,), limit=2, oldest_first=True)
    total = queue.counts().get(QUEUED, 0)
    return partial(request, "_ov_now.html", {
        "running": [running_row(j, services.hub.job_picture(j)) for j in queue.list(statuses=(PROCESSING,))],
        "waiting": [job_title(j) for j in waiting],
        "more": total - len(waiting),
        "paused": queue.is_paused(),
    })


@router.get("/ui/ov-internet", response_class=HTMLResponse)
def ui_ov_internet(request: Request, units: str | None = None) -> HTMLResponse:
    services = services_of(request)
    win = window(services)
    result = usage(services, win)
    return partial(request, "_ov_internet.html", {
        "v": plan_view(services, win, result, viewer_zone(request)),
        "rows": [
            r for r in people_rows(result, services.config.quotas, services.devices())
            if not r["heading"] and (r["used"] or r["allocation"])
        ],
        "iec": iec_of(request, units),
    })


def _recent_shows(services: Services, tz: ZoneInfo) -> list[dict]:
    """The last few titles something was done to. Episodes of one show that were done within a day
    of each other are one line, or a season would push everything else out."""
    groups: dict[str, list[tuple[str, str, Job | None, str]]] = {}
    seen: set[str] = set()
    for action in services.audit.recent(limit=200):
        job_id, ts = action["job_id"], action["ts"]
        if not job_id or job_id in seen:
            continue
        seen.add(job_id)
        job = services.queue.get(job_id)
        if job is not None and job.status in (PROCESSING, QUEUED):
            continue
        label = _recent_label(job, action)
        show = _EPISODE.match(label)
        group = groups.get(show[1] if show else label)
        if group is None:
            if len(groups) < _SHOWS_SHOWN:
                groups[show[1] if show else label] = [(job_id, ts, job, label)]
        elif (_dt.datetime.fromisoformat(group[0][1]) - _dt.datetime.fromisoformat(ts)).days < 1 and \
                all(label != g[3] for g in group):  # run twice: the latest counts
            group.append((job_id, ts, job, label))
    actions = services.audit.for_jobs([g[0] for group in groups.values() for g in group])
    rows = []
    for name, group in groups.items():
        job_id, ts, job, label = group[0]
        results = [outcome(actions.get(g[0], [])) for g in group]
        failed = sum(bad for _, bad in results)
        many = len(group) > 1
        text = results[0][0] if not many else f"{len(group)} episodes" + (
            f", {failed} with a problem" if failed else f". Last: {results[0][0]}")
        rows.append({"id": job_id if job else None, "label": name if many else label, "many": many, "text": text,
                     "picture": next((p for g in group if (p := services.hub.job_picture(g[2]))), None), "failed": bool(failed), "when": when_label(ts, tz)})
    return rows


def _recent_label(job: Job | None, action: dict) -> str:
    stem = (action["path"] or "").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return (job_title(job) if job and job.label else None) or stem or "Library scan"


@router.get("/ui/ov-recent", response_class=HTMLResponse)
def ui_ov_recent(request: Request) -> HTMLResponse:
    """One line per title. A title that was run twice shows its latest run only."""
    services = services_of(request)
    if wants_data(request):
        return partial(request, "_ov_recent.html", {"rows": _recent_shows(services, viewer_zone(request))})
    tz = viewer_zone(request)
    seen: set[str] = set()
    labels: set[str] = set()
    rows: list[dict] = []
    for action in services.audit.recent(limit=200):
        job_id = action["job_id"]
        if not job_id or job_id in seen:
            continue
        seen.add(job_id)
        job = services.queue.get(job_id)
        if job is not None and job.status in (PROCESSING, QUEUED):
            continue  # not finished: "Working on now" has it
        label = _recent_label(job, action)
        if label in labels:
            continue
        labels.add(label)
        text, failed = outcome(services.audit.for_job(job_id))
        rows.append({"id": job_id if job else None, "label": label, "text": text,
                     "picture": services.hub.job_picture(job), "failed": failed, "when": when_label(action["ts"], tz)})
        if len(rows) == _RECENT_SHOWN:
            break
    return partial(request, "_ov_recent.html", {"rows": rows})


@router.get("/ui/ov-server", response_class=HTMLResponse)
def ui_ov_server(request: Request) -> HTMLResponse:
    services, iec = services_of(request), iec_of(request)
    rows: list[dict] = []
    for watch in services.config.monitoring.disks:
        rep = read_disk(watch)
        if rep is None:
            rows.append({"name": watch.label, "text": "Not reachable", "tone": "fail"})
            continue
        rows.append({
            "name": rep.label,
            "text": f"{human_bytes(rep.free, iec=iec).replace('.00 ', ' ')} free, {round(rep.pct)}% full",
            "tone": {"warn": "warn", "crit": "fail"}.get(rep.severity, "ok"), "pct": rep.pct,
        })
    docker = services.snapshot("docker")
    if services.source_enabled("docker"):
        up = sum(1 for c in docker.rows if c.up)
        sick = sum(1 for c in docker.rows if c.up and c.health == "unhealthy")
        total = len(docker.rows)
        rows.append(_source_row(
            "Containers", docker.ok,
            f"{up} of {total} running" + (f", {sick} unhealthy" if sick else ""),
            "fail" if up < total else ("warn" if sick else "ok")))
    smart = services.snapshot("smart")
    if services.source_enabled("smart"):
        bad = [d.name for d in smart.rows if not d.passed]
        rows.append(_source_row(
            "Drives", smart.ok, f"{', '.join(bad)} failing" if bad else "All healthy",
            "fail" if bad else "ok"))
    backups = services.snapshot("backups")
    if services.source_enabled("backups"):
        old = [b.name for b in backups.data.backups if b.old] if backups.data else []
        rows.append(_source_row(
            "Backups", backups.ok, f"{', '.join(old)} too old" if old else "Up to date",
            "fail" if old else "ok"))
    return partial(request, "_ov_server.html", {"rows": rows})


def _source_row(name: str, ok: bool | None, text: str, tone: str) -> dict:
    """A monitored source's line. Unreachable and not-yet-read are never shown as healthy."""
    if ok is None:
        return {"name": name, "text": "Not read yet", "tone": ""}
    if not ok:
        return {"name": name, "text": "Not answering", "tone": "warn"}
    return {"name": name, "text": text, "tone": tone}
