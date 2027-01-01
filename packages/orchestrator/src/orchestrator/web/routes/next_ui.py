"""The app's files, and the address it had while it was tried out.

The app itself is sent by ``page()`` in ``web/deps.py`` at the ordinary addresses. It reads the same
routes as data, so nothing here knows about jobs or downloads. Source: ``packages/orchestrator/ui``."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from orchestrator.web.deps import require_ui_auth

router = APIRouter(dependencies=[Depends(require_ui_auth)])

_NOW_AT = {"activity": "/jobs", "system": "/monitoring", "settings": "/config",
           "library": "/library", "internet": "/internet", "upcoming": "/upcoming", "downloads": "/downloads"}


class Assets(StaticFiles):
    """Every name carries a mark of its content, so a browser never has to ask again."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


@router.get("/next")
@router.get("/next/{tab}")
def next_page(tab: str = "") -> Response:
    return RedirectResponse(_NOW_AT.get(tab, "/"), status_code=303)
