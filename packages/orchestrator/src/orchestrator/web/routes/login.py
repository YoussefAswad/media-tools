"""The login page. The only page routes that work without being signed in."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from orchestrator.web.deps import page, require_own_page, services_of
from orchestrator.web.session import (
    COOKIE,
    MAX_AGE_S,
    Failures,
    login_enabled,
    new_token,
    password_ok,
    safe_next,
    signed_in,
)

router = APIRouter(dependencies=[Depends(require_own_page)])

failures = Failures()


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/") -> Response:
    services, target = services_of(request), safe_next(next)
    if not login_enabled(services) or signed_in(request, services):
        return RedirectResponse(target, status_code=303)
    return page(request, "login.html", {"next": target, "username": "", "error": None})


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request, username: str = Form(""), password: str = Form(""), next: str = Form("/")
) -> Response:
    services, target = services_of(request), safe_next(next)
    if not login_enabled(services):
        return RedirectResponse(target, status_code=303)
    error, status = None, 401
    if failures.blocked():
        error, status = "Too many wrong tries. Wait a minute, then try again.", 429
    elif not password_ok(services, username, password):
        failures.add()
        error = "The username or password is wrong."
    if error:
        ctx = {"next": target, "username": username, "error": error}
        return page(request, "login.html", ctx, status_code=status)
    response = RedirectResponse(target, status_code=303)
    # behind a proxy the app itself is always reached over http
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    response.set_cookie(
        COOKIE, new_token(services), max_age=MAX_AGE_S, httponly=True, samesite="lax",
        secure=scheme == "https",
    )
    return response


@router.post("/logout")
def logout() -> Response:
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE)
    return response
