"""The Library tab: what the pipeline would do to files already on disk, and queueing it."""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from orchestrator.dispatch import LIBRARY_SCAN, RERUN
from orchestrator.library import (
    DEFAULT_SORT,
    LibraryRow,
    queue_state,
    resolve_roots,
    sync_queued_flags,
)
from orchestrator.library.index import DONE, ERROR, NEEDS, QUEUED
from orchestrator.queue import PROCESSING
from orchestrator.util import human_bytes
from orchestrator.web.deps import page, partial, require_ui_auth, services_of
from orchestrator.web.localtime import viewer_zone, when_label
from orchestrator.web.outcomes import LANGUAGES, did, would_do
from orchestrator.web.presenters import pager, running_row

router = APIRouter(dependencies=[Depends(require_ui_auth)])

def _rerun_payload(app_name: str, path: str) -> dict:
    """A synthetic Download event for a file already on disk — what both the per-row re-run and
    the Library tab's bulk enqueue put on the queue. There is no arr item id, so the pipeline
    runs quality-check + prune and skips the post-prune rescan."""
    return {
        "app": app_name,
        "payload": {"eventType": "Download", "movieFile": {"path": path}}
        if app_name == "radarr"
        else {"eventType": "Download", "episodeFile": {"path": path}, "series": {"title": ""}},
    }


@router.post("/rerun")
def rerun(request: Request, app_name: str = Form(...), path: str = Form(...)) -> Response:
    """Re-run the pipeline for a specific file (quality-check + prune; no arr rescan id)."""
    services = services_of(request)
    services.queue.enqueue(
        RERUN, _rerun_payload(app_name, path), label=f"re-run {Path(path).name}"
    )
    return RedirectResponse("/jobs", status_code=303)


@router.get("/library", response_class=HTMLResponse)
def library_page(request: Request) -> HTMLResponse:
    """The Library tab: what the pipeline would do to files already on disk, and the controls to
    queue any subset of it."""
    services = services_of(request)
    roots = [
        {"path": str(path), "app": app_name} for path, app_name in resolve_roots(services.config)
    ]
    # First run has exactly one useful action, so open the scan form instead of hiding it
    # behind a toggle above an empty table.
    return page(
        request,
        "library.html",
        {
            "roots": roots,
            "enabled": services.config.library.enabled,
            "first_run": services.library.counts()["total"] == 0,
        },
    )


@router.get("/ui/library", response_class=HTMLResponse)
def ui_library(
    request: Request,
    q: str | None = None,
    app: str | None = None,
    status: str | None = None,
    reason: str | None = None,
    root: str | None = None,
    sort: str | None = None,
    page: int = 1,
) -> HTMLResponse:
    services = services_of(request)
    sync_queued_flags(services)
    size = max(10, min(services.config.library.page_size, 500))
    page = max(1, page)
    rows, total = services.library.list(
        q=q,
        app=app,
        status=status,
        reason=reason,
        root=root,
        sort=sort or DEFAULT_SORT,
        limit=size,
        offset=(page - 1) * size,
    )
    # What "select all" would really queue under these filters. The confirmation quotes it, so it
    # has to be the actionable count, not the row count.
    matching = services.library.actionable_totals(
        q=q, app=app, status=status, reason=reason, root=root
    )
    tz = viewer_zone(request)
    return partial(request, "_library.html", {
        "rows": [_file_row(r, tz) for r in rows],
        "indexed": services.library.counts()["total"] > 0,
        "pager": pager(page, size, total),
        "max_enqueue": services.config.library.max_enqueue,
        "matching": matching,
    })


def _file_row(r: LibraryRow, tz: ZoneInfo) -> dict:
    text = {
        ERROR: f"Could not be read: {r.error}",
        NEEDS: would_do(r.summary or ""),
        QUEUED: f"Waiting in Activity. {would_do(r.summary or "")}",
        # a finished row keeps the summary of what was done to it
        DONE: did(r.summary or "") or "Done",
    }.get(r.status, "Nothing to change")
    return {
        "path": r.path, "name": r.name, "status": r.status, "text": text,
        "size": r.size_bytes, "change": _change(r.delta_bytes, r.delta_known) if r.needs_work else "",
        "delta": r.delta_bytes, "known": r.delta_known,
        "language": LANGUAGES.get(r.original_lang or "", r.original_lang or ""),
        "checked": when_label(r.scanned_at, tz),
        "done": when_label(r.pruned_at, tz) if r.pruned_at else "",
    }


def _change(delta: int, known: bool | int) -> str:
    """How much a file would shrink or grow. Where some tracks do not say how big they are the
    figure is a floor, and says so."""
    if not delta:
        return "" if known else "size change unknown"
    size = human_bytes(abs(delta))
    return f"{'saves' if delta < 0 else 'adds'} {size}{'' if known else ' or more'}"


@router.get("/ui/library-summary", response_class=HTMLResponse)
def ui_library_summary(request: Request) -> HTMLResponse:
    services = services_of(request)
    scan = sync_queued_flags(services)
    c = services.library.counts()
    # A scan runs for tens of minutes and reports real progress into its job row. Showing it here
    # means the page that starts a scan is also the page that shows it.
    return partial(request, "_library_summary.html", {
        "c": c,
        "change": _change(c["delta"], not c["delta_unknown"]),
        "running": [running_row(scan)] if scan and scan.status == PROCESSING else [],
        "scan_waiting": scan is not None and scan.status != PROCESSING,
        "last_scan": when_label(c["last_scan"], viewer_zone(request)) if c["last_scan"] else None,
    })


@router.post("/library/scan")
def library_scan(
    request: Request, root: str = Form(""), full: str = Form("")
) -> Response:
    """Queue an index refresh. ``root`` narrows it to one folder; ``full`` re-probes files the
    (path, mtime) cache would otherwise skip."""
    services = services_of(request)
    if services.config.library.enabled and not queue_state(services)[0]:
        scope = root.strip()
        services.queue.enqueue(
            LIBRARY_SCAN,
            {"root": scope or None, "full": bool(full)},
            label=f"library scan{f' — {scope}' if scope else ''}",
        )
    return RedirectResponse("/library", status_code=303)


@router.post("/library/enqueue")
def library_enqueue(
    request: Request,
    paths: list[str] = Form(default=[]),
    select_all: str = Form(""),
    q: str = Form(""),
    app_filter: str = Form(""),
    status: str = Form(""),
    reason: str = Form(""),
    root: str = Form(""),
) -> Response:
    """Queue the pipeline for the selected files (or every file matching the current filters).

    Targets are resolved through the index, never taken from the form as-is: a path that isn't
    an indexed library file is ignored, so this can't be used to point the pipeline at an
    arbitrary location on disk.
    """
    services = services_of(request)
    sync_queued_flags(services)
    cap = max(1, services.config.library.max_enqueue)
    if select_all:
        targets = services.library.paths_matching(
            q=q or None,
            app=app_filter or None,
            status=status or None,
            reason=reason or None,
            root=root or None,
            limit=cap,
        )
    else:
        targets = []
        for path in paths[:cap]:
            row = services.library.get(path)
            if row is not None and row.enqueued_at is None:
                targets.append((row.path, row.app))
    for path, app_name in targets:
        services.queue.enqueue(
            RERUN, _rerun_payload(app_name, path), label=f"re-run {Path(path).name}"
        )
    services.library.mark_enqueued([p for p, _ in targets])
    return RedirectResponse("/jobs", status_code=303)
