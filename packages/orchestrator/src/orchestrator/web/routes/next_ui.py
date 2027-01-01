"""The app at /next: a trial of the same pages with real movement, drawn in the browser.

It reads the ``/ui/*`` panels as JSON and posts to the same routes as the other pages, so nothing
here knows about jobs or downloads. Source: ``packages/orchestrator/ui``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from orchestrator.web.deps import NEXT_DIR, require_ui_auth

router = APIRouter(dependencies=[Depends(require_ui_auth)])


class Assets(StaticFiles):
    """Every name carries a mark of its content, so a browser never has to ask again."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


@router.get("/next")
@router.get("/next/{tab}")
def next_page(tab: str = "") -> Response:
    index = NEXT_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(404, "This app is not built. Run `npm run build` in packages/orchestrator/ui.")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
