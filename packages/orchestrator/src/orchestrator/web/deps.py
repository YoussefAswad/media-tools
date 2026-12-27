"""Shared web plumbing: the template environment, the services accessor, and UI auth.

Every router imports from here, so the Jinja environment (and its filters) is configured once.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from orchestrator.services import Services
from orchestrator.util import human_bytes

_HERE = Path(__file__).parent
TEMPLATES = Jinja2Templates(directory=str(_HERE / "templates"))
STATIC_DIR = _HERE / "static"

#: download types offered by the ledger's filters and forms.
KINDS = ["movie", "show", "game", "software", "other"]


@pass_context
def _bytes_filter(ctx: dict, value: object) -> str:
    """`{{ x|bytes }}` — honours a per-render `iec` context flag (GiB/MiB vs GB/MB)."""
    return human_bytes(value, iec=bool(ctx.get("iec")))  # type: ignore[arg-type]



@pass_context
def _size_filter(ctx: dict, value: object) -> str:
    """`{{ x|size }}`: like ``bytes``, but a whole number reads as one ("400 GiB")."""
    return _bytes_filter(ctx, value).replace(".00 ", " ")


TEMPLATES.env.filters["bytes"] = _bytes_filter
TEMPLATES.env.filters["size"] = _size_filter

_basic = HTTPBasic(auto_error=False)


def services_of(request: Request) -> Services:
    return request.app.state.services


def partial(
    request: Request, name: str, ctx: dict | None = None, *, status_code: int = 200
) -> HTMLResponse:
    """Render a `_partial.html` for a polling panel. Every `/ui/*` route ends in one of these,
    so the boilerplate is worth exactly one function."""
    return TEMPLATES.TemplateResponse(request, name, ctx or {}, status_code=status_code)


def page(
    request: Request, name: str, ctx: dict | None = None, *, status_code: int = 200
) -> HTMLResponse:
    """Render a full page (one that extends base.html). Same mechanics as :func:`partial`; the
    two names are what tells a reader which kind of response a route returns."""
    return TEMPLATES.TemplateResponse(request, name, ctx or {}, status_code=status_code)


#: pages whose buttons post to a route another page shares.
_RETURN_TO = {"/", "/jobs", "/internet", "/downloads"}


def back(request: Request, default: str) -> RedirectResponse:
    """Redirect to the page the button was on. Only a known path is ever taken from the
    referer, so a crafted one cannot send the browser anywhere else."""
    path = urlsplit(request.headers.get("referer") or "").path
    return RedirectResponse(path if path in _RETURN_TO else default, status_code=303)


def _require_own_page(request: Request) -> None:
    """Refuse a change that another website asked for.

    A browser sends the saved password along with a form from any page, so signing in is no proof
    that the person meant it. Browsers say where a request came from in ``Sec-Fetch-Site``, or on
    plain http only in ``Origin``. A script sends neither, and has no saved password to abuse.
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    site, origin = request.headers.get("sec-fetch-site"), request.headers.get("origin")
    if site:
        ok = site in ("same-origin", "none")
    else:
        ok = not origin or urlsplit(origin).netloc == request.headers.get("host")
    if not ok:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This was sent from another website.")


def require_ui_auth(
    request: Request, creds: HTTPBasicCredentials | None = Depends(_basic)
) -> None:
    """Optional app-level basic auth for UI routes (Caddy may also enforce its own)."""
    _require_own_page(request)
    cfg = services_of(request).config.web
    if not (cfg.basic_auth_user and cfg.basic_auth_password):
        return
    ok = bool(
        creds
        and secrets.compare_digest(creds.username, cfg.basic_auth_user)
        and secrets.compare_digest(creds.password, cfg.basic_auth_password)
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="auth required",
            headers={"WWW-Authenticate": "Basic"},
        )
