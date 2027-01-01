"""Turning domain objects into the shapes a template renders.

Tone classes, human strings, row dicts. This is the layer that decides an unhealthy container
reads amber and a down one reads red — deliberately separate from the routes, which should only
be fetching and rendering.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from orchestrator.config import AlertRule
from orchestrator.queue import Job
from orchestrator.util import human_bytes, humanize_days
from orchestrator.web.localtime import local
from orchestrator.web.outcomes import STEP_WORDS

#: the colour of a disk's bar, per alert severity.
DISK_TONE = {"ok": "", "warn": "warn", "crit": "over"}

#: alert-event kind → badge tone (recovery reads as "ok", everything else by severity).
EVENT_TONE = {"recovery": "ok", "deescalate": "warn"}
EVENT_WORDS = {"alert": "Started", "reminder": "Still going", "recovery": "Back to normal",
               "escalate": "Got worse", "deescalate": "Got better"}


def job_title(job: Job) -> str:
    """A job by the name of what it works on. Labels are written for the notifications and the
    log, where "re-run Some.File.mkv" is useful; on a page the file's own name is enough."""
    label = job.label or "A job"
    if label.startswith("re-run "):
        return label.removeprefix("re-run ").rsplit(".", 1)[0]
    if label.startswith("library scan"):
        return "Library scan" + label.removeprefix("library scan").replace(" — ", ", ")
    return label


def running_row(job: Job, picture: str | None = None) -> dict:
    return {
        "picture": picture,
        "id": job.id, "label": job_title(job), "progress": job.progress,
        "step": STEP_WORDS.get(job.current_step or "", job.current_step or "Starting"),
        "note": (job.progress_note or "").replace(" · ", ", "),
    }


def waiting_note(job: Job, tz: ZoneInfo) -> str:
    """Why a waiting job is not next in line, or "" when it simply waits its turn."""
    if not job.not_before or datetime.fromisoformat(job.not_before) <= datetime.now(UTC):
        return ""
    at = f"{local(job.not_before, tz):%H:%M}"
    if job.attempts:
        return f"Failed {times(job.attempts)}, trying again at {at}"
    return f"On hold until {at}"


def times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def pager(page: int, size: int, total: int) -> dict:
    """The numbers under a paged list (``_pager.html``)."""
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    return {"page": page, "pages": pages, "total": total,
            "first": (page - 1) * size + 1 if total else 0, "last": min(page * size, total)}


def rule_tone(value: float, rule: AlertRule) -> str:
    """Tile tone (ok/warn/fail) for a higher-is-worse value against a warn/crit rule."""
    if rule.crit is not None and value >= rule.crit:
        return "fail"
    if rule.warn is not None and value >= rule.warn:
        return "warn"
    return "ok"


def container_row(c, watch: set[str], updates: set[tuple[str, str]] = frozenset()) -> dict:
    """One container: what state it is in, what it is using, and whether an update is out.

    ``updates`` holds (name, image id) pairs, so the note goes away as soon as the container runs
    a different image instead of staying until the next check."""
    if not c.up:
        tone, label = "fail", (c.state or "down").capitalize()
    elif c.health == "unhealthy":
        tone, label = "warn", "Running, but not healthy"
    elif c.health == "starting":
        tone, label = "", "Starting"
    else:
        tone, label = "ok", "Running"
    using = []
    if c.cpu_pct is not None:
        using.append(f"{c.cpu_pct:.1f}% processor")
    if c.mem_used is not None:
        using.append(f"{human_bytes(c.mem_used)} memory")
    return {"name": c.name, "tone": tone, "label": label, "using": ", ".join(using),
            "watched": c.name in watch, "outdated": (c.name, c.image_id) in updates}


def disk_growth(services, rep, *, iec: bool = False) -> tuple[str | None, str | None]:
    """Estimate fill rate (bytes/day) and time-to-full from the last 7d of ``disk.used`` samples.
    Returns human strings, or (None, None) when there isn't enough history / it isn't growing."""
    span = services.metrics.span(f"disk.used:{rep.path}", since_days=7)
    if span is None:
        return None, None
    (t0, v0), (t1, v1) = span
    try:
        span_days = (
            datetime.fromisoformat(t1) - datetime.fromisoformat(t0)
        ).total_seconds() / 86400
    except ValueError:
        return None, None
    if span_days <= 0 or v1 <= v0:
        return None, None
    per_day = (v1 - v0) / span_days
    rate = f"+{human_bytes(per_day, iec=iec)}/day"
    eta = humanize_days(rep.free / per_day) if per_day > 0 else None
    return rate, eta


def app_filter(jobs, app: str | None):
    """Narrow a job list to one arr. Done in Python because the app lives inside the payload
    JSON, not in a column."""
    if app not in ("radarr", "sonarr"):
        return jobs
    return [j for j in jobs if (j.payload or {}).get("app") == app]
