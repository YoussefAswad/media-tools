"""The app's files, and the address it had while it was tried out.

The app itself is sent by ``page()`` in ``web/deps.py`` at the ordinary addresses. It reads the same
routes as data, so nothing here knows about jobs or downloads. Source: ``packages/orchestrator/ui``."""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from orchestrator.web import deps
from orchestrator.web.deps import require_ui_auth, services_of

router = APIRouter(dependencies=[Depends(require_ui_auth)])

_NOW_AT = {"activity": "/jobs", "system": "/monitoring", "settings": "/config",
           "library": "/library", "internet": "/internet", "upcoming": "/upcoming", "downloads": "/downloads"}


class Assets(StaticFiles):
    """Every name carries a mark of its content, so a browser never has to ask again."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


@router.get("/manifest.json")
def manifest(bar: str = "", colour: str = "") -> dict:
    """What a phone installs. ``bar`` is the background of the chosen colour, as rrggbb: Firefox paints
    the phone's bar from here and not from the page. ``colour`` is its name, for the icon."""
    told = json.loads((deps.STATIC_DIR / "manifest.json").read_text())
    if re.fullmatch(r"[0-9a-f]{6}", bar):
        told |= {"theme_color": f"#{bar}", "background_color": f"#{bar}"}
    if re.fullmatch(r"[a-z]+", colour) and (deps.STATIC_DIR / "icons" / f"{colour}-192.png").is_file():
        told["icons"] = [i | {"src": i["src"].replace("purple", colour)} for i in told["icons"]]
    return told


@router.post("/refresh")
def refresh(request: Request) -> dict[str, str | None]:
    """Someone pulled the page down: nothing kept is good enough now. Says which app is installed, so
    that one left open since an update can load the new one."""
    services_of(request).hub.start_over()
    index = deps.NEXT_DIR / "index.html"
    script = re.search(r'/next-assets/[^"]+\.js', index.read_text()) if index.is_file() else None
    return {"app": script[0] if script else None}


@router.get("/next")
@router.get("/next/{tab}")
def next_page(tab: str = "") -> Response:
    return RedirectResponse(_NOW_AT.get(tab, "/"), status_code=303)
