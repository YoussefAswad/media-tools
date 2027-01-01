"""Shared web plumbing: the template environment, the services accessor, and UI auth.

Every router imports from here, so the Jinja environment (and its filters) is configured once.
"""

from __future__ import annotations

from functools import cache
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from orchestrator.services import Services
from orchestrator.util import human_bytes
from orchestrator.web.plan import iec_of
from orchestrator.web.session import login_enabled, signed_in

_HERE = Path(__file__).parent
TEMPLATES = Jinja2Templates(directory=str(_HERE / "templates"))
STATIC_DIR = _HERE / "static"
#: the app, built from packages/orchestrator/ui (absent until it is built)
NEXT_DIR = _HERE / "next"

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


@cache
def _asset(name: str) -> str:
    """`{{ asset('app.css') }}`: the file's address with a mark of its content. Browsers keep these
    files as long as they like, so without the mark a phone shows a new page with the old styles."""
    return f"/static/{name}?v={sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:10]}"


TEMPLATES.env.globals["asset"] = _asset


def services_of(request: Request) -> Services:
    return request.app.state.services


def has_arrs(request: Request) -> bool:
    """Whether there is a download queue or calendar to show at all."""
    arr = services_of(request).config.arr
    return bool(arr.sonarr or arr.radarr)


def wants_data(request: Request) -> bool:
    return request.headers.get("accept") == "application/json"


def partial(
    request: Request, name: str, ctx: dict | None = None, *, status_code: int = 200
) -> HTMLResponse | JSONResponse:
    """Render a `_partial.html` for a polling panel. Every `/ui/*` route ends in one of these,
    so the boilerplate is worth exactly one function. The app asks for JSON and gets what
    the template would have been given: one route, two ways to draw it."""
    if wants_data(request):
        ctx = {"iec": iec_of(request), **(ctx or {})}  # every size on a page in the same unit
        return JSONResponse(jsonable_encoder(ctx), status_code=status_code, headers={"Cache-Control": "no-store"})
    return TEMPLATES.TemplateResponse(request, name, ctx or {}, status_code=status_code)


#: pages that are always templates: the one before signing in, and the one that says no.
_ALWAYS = {"login.html", "refused.html"}


def page(
    request: Request, name: str, ctx: dict | None = None, *, status_code: int = 200
) -> Response:
    """A full page. The app draws it in the browser, so what is sent is the app itself, which asks
    the same address again for the data. The template (one that extends base.html) is for
    ``web.classic`` and for an app that was not built."""
    index = NEXT_DIR / "index.html"
    if (request.method == "GET" and name not in _ALWAYS and not wants_data(request)
            and not services_of(request).config.web.classic and index.is_file()):
        return FileResponse(index, headers={"Cache-Control": "no-cache", "Vary": "Accept"})
    return partial(request, name, ctx, status_code=status_code)


#: why a form was not saved, keyed by what the redirect carries.
FORM_ERRORS = {
    "date": "That date could not be read. Nothing was changed.",
    "future": "That time has not happened yet. Nothing was changed.",
    "limit": "That plan size could not be read. Nothing was changed.",
    "name": "A person needs a name. Nothing was changed.",
    "taken": "Someone with that name is already listed. Nothing was changed.",
    "share": "That limit could not be read. Nothing was changed.",
}


def after_form(request: Request, error: str | None = None, *, spot: str = "") -> RedirectResponse:
    """Back to the Internet page, with what was wrong if anything was. A redirect hides that from
    a script, so the app is told outright."""
    if error and wants_data(request):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, FORM_ERRORS[error])
    where = f"/internet?error={error}" if error else f"/internet{spot}"
    return RedirectResponse(where, status_code=303)


#: pages whose buttons post to a route another page shares.
_RETURN_TO = {"/", "/jobs", "/internet", "/downloads"}


def back(request: Request, default: str) -> RedirectResponse:
    """Redirect to the page the button was on. Only a known path is ever taken from the
    referer, so a crafted one cannot send the browser anywhere else."""
    path = urlsplit(request.headers.get("referer") or "").path
    return RedirectResponse(path if path in _RETURN_TO else default, status_code=303)


def require_own_page(request: Request) -> None:
    """Refuse a change that another website asked for.

    Being signed in is no proof that the person meant it. Browsers say where a request came from in ``Sec-Fetch-Site``, or on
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


def require_ui_auth(request: Request) -> None:
    """Send whoever is not signed in to the login page. Without a user and password in the
    config there is no login. A panel or a form gets no detour: only a page can be returned to."""
    require_own_page(request)
    services = services_of(request)
    if not login_enabled(services) or signed_in(request, services):
        return
    if request.headers.get("x-requested-with") == "poll":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in.")
    target = "/login"
    if request.method == "GET" and not request.url.path.startswith("/ui/"):
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if path != "/":
            target += f"?next={quote(path, safe='/')}"
    raise HTTPException(status.HTTP_303_SEE_OTHER, headers={"Location": target})
