"""Activity: what failed, what is running and waiting, and what each finished job did."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from orchestrator.hub import APPS
from orchestrator.queue import CANCELED, DEAD, DONE, FAILED, PROCESSING, QUEUED, Job
from orchestrator.util import human_duration
from orchestrator.web.deps import back, has_arrs, page, partial, require_ui_auth, services_of
from orchestrator.web.localtime import viewer_zone, when_label
from orchestrator.web.outcomes import NOTHING, TOOL_WORDS, outcome, step_text
from orchestrator.web.presenters import (
    app_filter,
    job_title,
    pager,
    running_row,
    times,
    waiting_note,
)

router = APIRouter(dependencies=[Depends(require_ui_auth)])

#: Lists are narrowed and counted in Python, over everything ``retention_days`` keeps.
_ALL = 5000
_WAITING_SHOWN = 10
_FAILED_SHOWN = 20
_HISTORY_SHOWN = 25


@router.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request) -> HTMLResponse:
    return page(request, "jobs.html", {"arrs": has_arrs(request)})


@router.get("/ui/worker", response_class=HTMLResponse)
def ui_worker(request: Request) -> HTMLResponse:
    queue = services_of(request).queue
    counts = queue.counts()
    return partial(request, "_worker.html", {
        "paused": queue.is_paused(),
        "running": counts.get(PROCESSING, 0), "waiting": counts.get(QUEUED, 0),
    })


@router.post("/worker/pause")
def worker_pause(request: Request) -> Response:
    services_of(request).queue.pause()
    return back(request, "/jobs")


@router.post("/worker/resume")
def worker_resume(request: Request) -> Response:
    services_of(request).queue.resume()
    return back(request, "/jobs")


@router.post("/jobs/retry-dead")
def jobs_retry_dead(request: Request) -> Response:
    services_of(request).queue.retry_all_dead()
    return RedirectResponse("/jobs", status_code=303)


@router.get("/ui/active", response_class=HTMLResponse)
def ui_active(request: Request, q: str | None = None, app: str | None = None) -> HTMLResponse:
    """What is running, then what is waiting in the order it will be picked up."""
    services, tz = services_of(request), viewer_zone(request)
    queue, picture = services.queue, services.hub.job_picture
    waiting = app_filter(
        queue.list(statuses=(QUEUED,), q=q, limit=_ALL, oldest_first=True), app)
    return partial(request, "_active.html", {
        "running": [running_row(j, picture(j)) for j in
                    app_filter(queue.list(statuses=(PROCESSING,), q=q), app)],
        "waiting": [{"id": j.id, "label": job_title(j), "note": waiting_note(j, tz),
                     "picture": picture(j)}
                    for j in waiting[:_WAITING_SHOWN]],
        "more": max(0, len(waiting) - _WAITING_SHOWN),
        "paused": queue.is_paused(), "narrowed": bool(q or app),
    })


@router.get("/ui/failed", response_class=HTMLResponse)
def ui_failed(request: Request, q: str | None = None, app: str | None = None) -> HTMLResponse:
    """Jobs that gave up, or nothing at all: an empty panel takes no space."""
    tz = viewer_zone(request)
    jobs = app_filter(services_of(request).queue.list(
        statuses=(FAILED, DEAD), q=q, limit=_ALL, by_update=True), app)
    return partial(request, "_failed.html", {
        "count": len(jobs), "narrowed": bool(q or app),
        "jobs": [{"id": j.id, "label": job_title(j), "tries": times(j.attempts),
                  "error": (j.error or "No reason recorded").strip(),
                  "when": when_label(j.updated_at, tz)} for j in jobs[:_FAILED_SHOWN]],
    })


@router.get("/ui/history", response_class=HTMLResponse)
def ui_history(
    request: Request,
    q: str | None = None,
    result: str | None = None,
    app: str | None = None,
    page: int = 1,
) -> HTMLResponse:
    """Finished jobs, one line each, in words. ``result`` narrows it to what changed a file,
    what left it alone, or what went wrong partway."""
    services, tz = services_of(request), viewer_zone(request)
    jobs = app_filter(services.queue.list(
        statuses=(DONE, CANCELED), q=q, limit=_ALL, by_update=True), app)
    first = (max(1, page) - 1) * _HISTORY_SHOWN
    # the sentences are only needed for the page shown, unless they decide what is on it
    look_at = jobs if result else jobs[first : first + _HISTORY_SHOWN]
    actions = services.audit.for_jobs([j.id for j in look_at])
    rows = []
    for job in look_at:
        kind, text = _result(job, actions.get(job.id, []))
        if not result or kind == result:
            rows.append({"id": job.id, "job": job, "label": job_title(job), "text": text,
                         "failed": kind == "problem", "when": when_label(job.updated_at, tz)})
    total = len(rows) if result else len(jobs)
    if result:
        rows = rows[first : first + _HISTORY_SHOWN]
    for row in rows:
        row["picture"] = services.hub.job_picture(row.pop("job"))
    return partial(request, "_history.html", {
        "rows": rows, "narrowed": bool(q or app or result),
        "pager": pager(page, _HISTORY_SHOWN, total),
    })


def _result(job: Job, actions: list[dict]) -> tuple[str, str]:
    if job.status == CANCELED:
        return "same", "Cancelled"
    text, failed = outcome(actions)
    if failed:
        return "problem", text
    return ("same" if text == NOTHING else "changed"), text


def _file_of(job: Job, actions: list[dict]) -> dict | None:
    """The file a job left behind, if it is still there under that name."""
    app = job.payload.get("app")
    path = next((a["path"] for a in reversed(actions) if a["path"]), None)
    return {"app": app, "path": path} if app in APPS and path and Path(path).is_file() else None


def _job_view(request: Request, job_id: str) -> dict:
    services, tz = services_of(request), viewer_zone(request)
    job = services.queue.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    actions = services.audit.for_job(job_id)
    words = {
        QUEUED: waiting_note(job, tz) or "Waiting its turn",
        PROCESSING: "Working on it now",
        DONE: _result(job, actions)[1],
        CANCELED: "Cancelled",
    }
    return {
        "job": job, "title": job_title(job), "words": words.get(job.status, "Failed"),
        "picture": services.hub.job_picture(job),
        "over": job.status in (DEAD, FAILED), "running": running_row(job),
        "added": when_label(job.created_at, tz), "updated": when_label(job.updated_at, tz),
        "tries": times(job.attempts) if job.attempts else "Not yet",
        "again": _file_of(job, actions) if job.status == DONE else None,
        "steps": [
            {"name": TOOL_WORDS.get(a["tool"], a["tool"]), "text": step_text(a),
             "result": a["result"], "when": when_label(a["ts"], tz),
             "took": human_duration(a.get("duration_ms")), "path": a["path"]}
            for a in actions
        ],
    }


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: str) -> HTMLResponse:
    return page(request, "job_detail.html", _job_view(request, job_id))


@router.get("/ui/jobs/{job_id}", response_class=HTMLResponse)
def ui_job(request: Request, job_id: str) -> HTMLResponse:
    return partial(request, "_job.html", _job_view(request, job_id))


@router.post("/jobs/{job_id}/retry")
def job_retry(request: Request, job_id: str) -> Response:
    services_of(request).queue.retry(job_id)
    return back(request, "/jobs")


@router.post("/jobs/{job_id}/cancel")
def job_cancel(request: Request, job_id: str) -> Response:
    services_of(request).queue.cancel(job_id)
    return RedirectResponse("/jobs", status_code=303)


@router.post("/jobs/{job_id}/delete")
def job_delete(request: Request, job_id: str) -> Response:
    services_of(request).queue.delete(job_id)
    return RedirectResponse("/jobs", status_code=303)


@router.post("/jobs/clear-dead")
def jobs_clear_dead(request: Request) -> Response:
    services_of(request).queue.clear_dead()
    return RedirectResponse("/jobs", status_code=303)
