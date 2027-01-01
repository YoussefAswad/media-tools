"""People, what each may use, and whose device is whose.

All of it is policy about the household, so it lives in the config file and is written back
there. Only the entries that changed are touched, which keeps the notes people leave beside them,
and nothing is written unless the result loads back as exactly what was meant.
"""

from __future__ import annotations

import logging
import re

import yaml
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from mediacore.config import (
    parse_config,
    replace_mapping_block,
    save_text,
    update_mapping_entries,
)
from pydantic import BaseModel

from orchestrator.config import SHARED, OrchestratorConfig, QuotasConfig
from orchestrator.services import Services
from orchestrator.web.deps import after_form, back, partial, require_ui_auth, services_of
from orchestrator.web.plan import PLAN_UNITS, limit_parts, parse_limit

log = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_ui_auth)])

#: a limit this close to the whole plan cannot warn anyone before the plan itself runs out.
_TOO_CLOSE = 0.9


def _own_quota(cfg: QuotasConfig, key: str) -> str | None:
    """The quota that is this person's alone, if they have one."""
    quota = cfg.quota_of_person(key)
    bucket = cfg.resolved_quotas()[quota]
    alone = not bucket.shared and cfg.members_of(quota) == [key]
    return quota if alone else None


@router.get("/ui/net-setup", response_class=HTMLResponse)
def ui_net_setup(request: Request) -> HTMLResponse:
    services = services_of(request)
    cfg = services.config.quotas
    buckets = cfg.resolved_quotas()
    period = services.quota_periods.latest()
    plan = period.limit_bytes if period else 0
    rows = []
    for key in cfg.people:
        own = _own_quota(cfg, key)
        limit = buckets[own].allocation_bytes if own else 0
        number, unit = limit_parts(limit)
        rows.append({
            "key": key, "name": cfg.person_name(key), "limit": number,
            "unit": unit if number else limit_parts(plan)[1],
            "size": f"{number} {unit}" if number else "No limit",
            "too_close": bool(plan) and limit >= plan * _TOO_CLOSE,
        })
    pots = []
    for key, bucket in buckets.items():
        if cfg.destination(key) != (key, ""):
            continue  # one person's own: it is their row
        number, unit = limit_parts(bucket.allocation_bytes)
        pots.append({
            "key": key, "name": cfg.label_of(key), "limit": number,
            "default": key == cfg.default_quota,
            "unit": unit if number else limit_parts(plan)[1],
            "size": f"{number} {unit}" if number else "No limit",
        })
    return partial(request, "_net_setup.html", {
        "rows": sorted(rows, key=lambda r: r["name"].casefold()),
        "pots": sorted(pots, key=lambda r: r["name"].casefold()),
        "units": PLAN_UNITS, "unit": limit_parts(plan)[1],
    })


# --- writing it down ------------------------------------------------------------------------


def _plain(models: dict[str, BaseModel]) -> dict[str, dict]:
    return {k: m.model_dump(exclude_defaults=True) for k, m in models.items()}


def _on_disk(services: Services) -> OrchestratorConfig:
    """The config file as it stands, which may hold a hand edit nobody has loaded yet. Edits
    start from it, so they never undo one."""
    path = services.config_path
    try:
        return parse_config(OrchestratorConfig, path.read_text() if path.exists() else "")
    except (ValueError, yaml.YAMLError) as exc:
        raise HTTPException(
            status_code=400, detail="The config file has a mistake in it. Fix it in Settings first."
        ) from exc


def _save(services: Services, **changed: dict) -> None:
    """Write the changed ``quotas.*`` maps to the config file and load them.

    Checked before it touches the file: a config that does not load back stops the service from
    starting at all, and locks the user out of the tab that would let them repair it.
    """
    path = services.config_path
    raw = path.read_text() if path.exists() else ""
    before = _on_disk(services)
    cfg = before.quotas
    current = {
        "people": _plain(cfg.people), "quotas": _plain(cfg.quotas), "devices": dict(cfg.devices),
    }
    quotas = QuotasConfig.model_validate({**cfg.model_dump(), **changed})
    want = {**before.model_dump(), "quotas": quotas.model_dump()}

    def loads(text: str) -> bool:
        try:
            return parse_config(OrchestratorConfig, text).model_dump() == want
        except (ValueError, yaml.YAMLError) as exc:
            log.warning("people: an edited config would not load: %s", exc)
            return False

    # Entry by entry first, which keeps comments. A whole block only where that did not work out.
    careful = whole = raw
    for key, new in changed.items():
        if new != current[key]:
            careful = update_mapping_entries(careful, "quotas", key, current[key], new)
            whole = replace_mapping_block(whole, "quotas", key, new)
    text = next((t for t in (careful, whole) if loads(t)), None)
    if text is None:
        raise HTTPException(
            status_code=400, detail="That cannot be saved. The config is unchanged."
        )
    if text != raw:
        save_text(path, text)
        services.reload_config()


def _new_key(cfg: QuotasConfig, name: str) -> str:
    base = re.sub(r"[\W_]+", "-", name.casefold()).strip("-") or "person"
    taken = {*cfg.people, *cfg.resolved_quotas(), SHARED}
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key


def _set_allocation(bucket: dict, limit: int) -> dict:
    out = {k: v for k, v in bucket.items() if k != "allocation"}
    if limit:
        out["allocation"] = " ".join(limit_parts(limit))
    return out


def _with_limit(cfg: QuotasConfig, key: str, limit: int, people: dict, quotas: dict) -> str | None:
    """Put a limit on someone, or take it off. Returns the quota whose limit changed.

    A limit needs a quota of the person's own, so someone who counted to the shared pot gets one.
    Taking a limit off someone who has none of their own is nothing to do.
    """
    own = _own_quota(cfg, key) if key in cfg.people else None
    if limit == (cfg.resolved_quotas()[own].allocation_bytes if own else 0):
        return None
    if own is None:
        people[key].pop("quota", None)
        own = key
    bucket = _set_allocation(quotas.get(own, {}), limit)
    bucket.pop("shared", None)
    quotas[own] = bucket
    return own


@router.post("/people/add")
def people_add(
    request: Request, name: str = Form(""), limit: str = Form(""), limit_unit: str = Form(""),
) -> Response:
    services = services_of(request)
    cfg = _on_disk(services).quotas
    name, size = " ".join(name.split()), parse_limit(limit, limit_unit)
    if not name:
        return after_form(request, "name")
    if any(cfg.person_name(k).casefold() == name.casefold() for k in cfg.people):
        return after_form(request, "taken")
    if size is None:
        return after_form(request, "share")
    key = _new_key(cfg, name)
    people, quotas = _plain(cfg.people), _plain(cfg.quotas)
    # Without a limit they count to the household, like everyone else without one.
    people[key] = {"label": name, "quota": cfg.default_quota}
    _with_limit(cfg, key, size, people, quotas)
    _save(services, people=people, quotas=quotas)
    return after_form(request, spot="#people")


@router.post("/people/{key}/edit")
def people_edit(
    request: Request, key: str, name: str = Form(""), limit: str = Form(""),
    limit_unit: str = Form(""),
) -> Response:
    services = services_of(request)
    cfg = _on_disk(services).quotas
    name, size = " ".join(name.split()), parse_limit(limit, limit_unit)
    if key not in cfg.people:
        return after_form(request, spot="#people")
    if not name:
        return after_form(request, "name")
    if any(k != key and cfg.person_name(k).casefold() == name.casefold() for k in cfg.people):
        return after_form(request, "taken")
    if size is None:
        return after_form(request, "share")
    people, quotas = _plain(cfg.people), _plain(cfg.quotas)
    if name != cfg.person_name(key):
        people[key]["label"] = name
        # their quota carries its own label where one was written; keep the two saying the same
        own = _own_quota(cfg, key)
        if own and quotas.get(own, {}).get("label"):
            quotas[own]["label"] = name
    changed = _with_limit(cfg, key, size, people, quotas)
    _save(services, people=people, quotas=quotas)
    if changed:
        services.quota_periods.clear_quota_alert(changed)
    return after_form(request, spot="#people")


@router.post("/people/{key}/delete")
def people_delete(request: Request, key: str) -> Response:
    """Their devices go back to nobody. Downloads marked for them keep the mark and count to
    the device's owner meanwhile, so adding the same person again restores both sides."""
    services = services_of(request)
    cfg = _on_disk(services).quotas
    if key not in cfg.people:
        return after_form(request, spot="#people")
    people, quotas = _plain(cfg.people), _plain(cfg.quotas)
    if _own_quota(cfg, key) == key:
        quotas.pop(key, None)
    people.pop(key)
    devices = {d: who for d, who in cfg.devices.items() if who != key}
    _save(services, people=people, quotas=quotas, devices=devices)
    return after_form(request, spot="#people")


@router.post("/quota/{key}/limit")
def quota_limit(
    request: Request, key: str, limit: str = Form(""), limit_unit: str = Form("")
) -> Response:
    """The limit of a share several people use, such as the household's."""
    services = services_of(request)
    cfg = _on_disk(services).quotas
    size = parse_limit(limit, limit_unit)
    if cfg.destination(key) != (key, ""):
        return after_form(request, spot="#people")
    if size is None:
        return after_form(request, "share")
    bucket = cfg.resolved_quotas()[key]
    if size != bucket.allocation_bytes:
        quotas = _plain(cfg.quotas)
        # a share that exists only by being the default has to be written down to carry a limit
        quotas[key] = _set_allocation(
            quotas.get(key, bucket.model_dump(exclude_defaults=True)), size)
        _save(services, quotas=quotas)
        services.quota_periods.clear_quota_alert(key)
    return after_form(request, spot="#people")


# --- whose device, whose download -----------------------------------------------------------


@router.post("/quota/assign")
def quota_assign(request: Request, device: str = Form(...), person: str = Form("")) -> Response:
    """Give a device an owner, mark it as shared, or take its owner away."""
    services = services_of(request)
    cfg = _on_disk(services).quotas
    label, owner = device.strip(), person.strip()
    if label and (not owner or owner == SHARED or owner in cfg.people):
        _save(services, devices=services.devices(cfg).assign(label, owner))
    return RedirectResponse("/internet#who", status_code=303)


@router.post("/quota/attribute/{row_id}")
def quota_attribute_row(
    request: Request, row_id: int, device: str = Form(""), quota: str = Form("")
) -> Response:
    """Say which device downloaded a ledger entry and who it was for.

    Both blank means "derive it" — the server device, and that device's own owner — which is
    what every historical row still says. An unknown target is dropped rather than stored, so a
    stale form cannot park bytes somewhere that does not exist.
    """
    services = services_of(request)
    target = quota.strip()
    if target and services.config.quotas.destination(target) is None:
        target = ""
    services.ledger.set_attribution(
        row_id, device=(device.strip() or None), quota=(target or None)
    )
    return back(request, "/downloads")
