"""The Internet tab: what is left of the plan, who used it, and when it renews.

Every figure here starts as a device's total from the router. Config maps device -> person ->
quota, and a ledger row marked for another quota moves its own bytes there, so the rows always
add up to what the router measured (``orchestrator/quota.py``). The page says so, because the one
failure this design cannot tolerate is a total that looks reasonable and is wrong.
"""

from __future__ import annotations

import datetime as _dt
import logging

import yaml
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from mediacore.config import parse_config, replace_mapping_block, save_text

from orchestrator.config import OrchestratorConfig
from orchestrator.services import Services
from orchestrator.web.deps import back, page, partial, require_ui_auth, services_of
from orchestrator.web.localtime import day_label, local, to_utc, viewer_zone, zone
from orchestrator.web.plan import (
    PLAN_UNITS,
    daily,
    limit_parts,
    parse_limit,
    people_rows,
    plan_iec,
    plan_view,
    usage,
    window,
)

log = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_ui_auth)])

#: downloads listed on the page itself; the rest are one tap away.
_RECENT_DOWNLOADS = 6

#: why a renewal was not saved, keyed by what the redirect carries.
_ERRORS = {
    "date": "That date could not be read. Nothing was changed.",
    "future": "That time has not happened yet. Nothing was changed.",
    "limit": "That plan size could not be read. Nothing was changed.",
}


@router.get("/internet", response_class=HTMLResponse)
def internet_page(request: Request, error: str | None = None) -> HTMLResponse:
    services = services_of(request)
    return page(request, "internet.html", {
        "wan_on": services.source_enabled("wan"),
        "has_previous": services.quota_periods.previous() is not None,
        "default_iec": plan_iec(services, None),
        "error": _ERRORS.get(error or ""),
    })


@router.get("/quota")
def quota_page() -> Response:
    """The old address, kept for bookmarks and the links in notifications already sent."""
    return RedirectResponse("/internet", status_code=303)


@router.get("/ui/net-total", response_class=HTMLResponse)
def ui_net_total(
    request: Request, period: str | None = None, units: str | None = None
) -> HTMLResponse:
    services = services_of(request)
    win = window(services, period)
    view = plan_view(services, win, usage(services, win), viewer_zone(request))
    number, unit = limit_parts(view["limit"])
    return partial(request, "_net_total.html", {
        "v": view, "chart": daily(services, win, view["limit"]),
        "limit": number, "limit_unit": unit, "iec": plan_iec(services, units),
    })


@router.get("/ui/net-people", response_class=HTMLResponse)
def ui_net_people(
    request: Request, period: str | None = None, units: str | None = None
) -> HTMLResponse:
    services = services_of(request)
    cfg = services.config.quotas
    result = usage(services, window(services, period))
    first = services.wan.first_day()
    return partial(request, "_net_people.html", {
        "rows": people_rows(result, cfg),
        "people": _people_options(services),
        "result": result,
        "unknown": result.unknown_targets,
        "first_day": day_label(_dt.date.fromisoformat(first)) if first else None,
        "iec": plan_iec(services, units),
    })


@router.get("/ui/net-downloads", response_class=HTMLResponse)
def ui_net_downloads(
    request: Request, period: str | None = None, units: str | None = None
) -> HTMLResponse:
    services = services_of(request)
    cfg = services.config.quotas
    tz = viewer_zone(request)
    win = window(services, period)
    rows = services.ledger.list(start=win.start, end=win.end, limit=100_000)
    rows.sort(key=lambda r: r.completed_at or r.recorded_at, reverse=True)
    return partial(request, "_net_downloads.html", {
        "rows": [
            {
                "name": r.name,
                "bytes": r.total_bytes,
                "day": day_label(local(r.completed_at or r.recorded_at, tz).date()),
                "to": cfg.label_of(r.quota or cfg.quota_of_device(r.device or cfg.server_device)),
            }
            for r in rows[:_RECENT_DOWNLOADS]
        ],
        "count": len(rows),
        "total": sum(r.total_bytes for r in rows),
        "iec": plan_iec(services, units),
    })


@router.get("/ui/net-periods", response_class=HTMLResponse)
def ui_net_periods(request: Request) -> HTMLResponse:
    """Renewal forms and the list of periods, in the viewer's own time zone."""
    services = services_of(request)
    tz = viewer_zone(request)
    periods = services.quota_periods.list()
    rows = []
    for p in periods:
        start = local(p.starts_at, tz)
        number, unit = limit_parts(p.limit_bytes)
        rows.append({
            "id": p.id, "note": p.note or "",
            "label": f"{day_label(start.date())}, {start:%H:%M}",
            "date": start.date().isoformat(), "time": f"{start:%H:%M}",
            # its own unit, whatever the page is showing: this is the figure off the bill
            "size": f"{number} {unit}" if number else "No limit",
            "limit": number, "unit": unit,
        })
    return partial(request, "_net_periods.html", {
        "rows": rows,
        "limit": rows[0]["limit"] if rows else "",
        "unit": rows[0]["unit"] if rows else "GB",
        "units": PLAN_UNITS,
        "tz": tz.key,
        "today": _dt.datetime.now(tz).date().isoformat(),
        "day_change": f"{_dt.datetime.now(_dt.UTC).replace(hour=0, minute=0).astimezone(tz):%H:%M}",
    })


def _people_options(services: Services) -> list[dict]:
    """People by their own name, never by the quota they count to: three people who share a pot
    would otherwise all read "Household" in the list you pick an owner from."""
    cfg = services.config.quotas
    return [
        {"key": key,
         "name": person.label or key.replace("-", " ").replace("_", " ").title()}
        for key, person in sorted(cfg.people.items())
    ]


# --- renewals -------------------------------------------------------------------------------


def _period_form(
    request: Request, start_date: str, start_time: str, limit: str, limit_unit: str, tz: str
) -> dict | str:
    """A period form as store fields, or the key of the error to show.

    The zone is the one the form was drawn in (it carries it), so what was typed always means
    what the label beside it said.
    """
    start = to_utc(start_date, start_time, zone(tz) or viewer_zone(request))
    if start is None:
        return "date"
    # A period in the future would become the current one at once, and read as unused.
    if start > _dt.datetime.now(_dt.UTC):
        return "future"
    size = parse_limit(limit, limit_unit)
    if size is None:
        return "limit"
    return {"start_date": start.date().isoformat(), "start_time": f"{start:%H:%M}",
            "limit_bytes": size}


def _done(error: str | None = None) -> Response:
    return RedirectResponse(f"/internet?error={error}" if error else "/internet", status_code=303)


@router.post("/quota/renew")
def quota_renew(
    request: Request, limit: str = Form(""), limit_unit: str = Form(""), note: str = Form("")
) -> Response:
    """Start a quota period *now*, dividing today exactly.

    This exists beside the dated form because the two have to agree: the snapshot is a reading
    of a running accumulator, so it is only the pre-period traffic at the instant it is taken. By
    creating the period from that same instant, the start time and the snapshot describe the same
    moment by construction, which a time typed hours after the fact cannot.
    """
    services = services_of(request)
    size = parse_limit(limit, limit_unit)
    if size is None:
        return _done("limit")
    now = _dt.datetime.now(_dt.UTC)
    period_id = services.quota_periods.add(
        start_date=now.date().isoformat(), start_time=f"{now:%H:%M}",
        limit_bytes=size, note=(note.strip() or None),
    )
    services.capture_period_split(period_id)
    return _done()


@router.post("/quota-periods/add")
def quota_periods_add(
    request: Request, start_date: str = Form(...), start_time: str = Form("00:00"),
    limit: str = Form(""), limit_unit: str = Form(""), note: str = Form(""), tz: str = Form(""),
) -> Response:
    fields = _period_form(request, start_date, start_time, limit, limit_unit, tz)
    if isinstance(fields, str):
        return _done(fields)
    services_of(request).quota_periods.add(**fields, note=(note.strip() or None))
    return _done()


@router.post("/quota-periods/{period_id}/edit")
def quota_periods_edit(
    request: Request, period_id: int, start_date: str = Form(...),
    start_time: str = Form("00:00"), limit: str = Form(""), limit_unit: str = Form(""),
    note: str = Form(""), tz: str = Form(""),
) -> Response:
    fields = _period_form(request, start_date, start_time, limit, limit_unit, tz)
    if isinstance(fields, str):
        return _done(fields)
    services_of(request).quota_periods.update(period_id, **fields, note=(note.strip() or None))
    return _done()


@router.post("/quota-periods/{period_id}/delete")
def quota_periods_delete(request: Request, period_id: int) -> Response:
    services_of(request).quota_periods.delete(period_id)
    return _done()


# --- who owns what --------------------------------------------------------------------------


@router.post("/quota/assign")
def quota_assign(
    request: Request, device: str = Form(...), person: str = Form("")
) -> Response:
    """Give a device an owner (or take one away), by editing the config file in place.

    Only the ``quotas.devices`` block is rewritten — see
    :func:`mediacore.config.replace_mapping_block` for why this is a targeted text edit and not a
    model dump. An unknown person key is ignored rather than written, because writing it would
    make the file fail its own validation on the next load and lock the user out of the Config
    tab that would let them fix it.
    """
    services = services_of(request)
    cfg = services.config.quotas
    name = device.strip()
    owner = person.strip()
    if not name or (owner and owner not in cfg.people):
        return RedirectResponse("/internet#who", status_code=303)

    devices = dict(cfg.devices)
    if owner:
        devices[name] = owner
    else:
        devices.pop(name, None)

    path = services.config_path
    raw = path.read_text() if path.exists() else ""
    text = replace_mapping_block(raw, "quotas", "devices", devices)
    # Checked before it touches the file: a config that does not load back stops the service
    # from starting at all, and locks the user out of the tab that would let them repair it.
    try:
        saved = parse_config(OrchestratorConfig, text).quotas.devices
    except (ValueError, yaml.YAMLError) as exc:
        saved = None
        log.warning("quota: refusing to assign %r, the config would not load: %s", name, exc)
    if saved != devices:
        raise HTTPException(
            status_code=400, detail="That device name cannot be saved. The config is unchanged."
        )
    save_text(path, text)
    services.reload_config()
    return RedirectResponse("/internet#who", status_code=303)


@router.post("/quota/attribute/{row_id}")
def quota_attribute_row(
    request: Request, row_id: int, device: str = Form(""), quota: str = Form("")
) -> Response:
    """Say who downloaded a ledger entry and which quota it counts against.

    Both blank means "derive it" — the server device, and that device's own quota — which is
    what every historical row still says. An unknown quota is dropped rather than stored, so a
    stale form cannot park bytes in a bucket that does not exist.
    """
    services = services_of(request)
    cfg = services.config.quotas
    target = quota.strip()
    if target and target not in cfg.resolved_quotas():
        target = ""
    services.ledger.set_attribution(
        row_id, device=(device.strip() or None), quota=(target or None)
    )
    return back(request, "/downloads")

