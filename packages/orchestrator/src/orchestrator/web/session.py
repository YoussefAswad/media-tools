"""Signing in to the web pages: one account from the config, remembered in a signed cookie.

A page of its own rather than HTTP basic auth, whose dialog belongs to the browser and not to the
site, so password managers cannot fill it in.

Nothing is stored per session. The signature covers the user name and password, so changing either
signs every device out.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import Request

from orchestrator.services import Services

COOKIE = "session"
MAX_AGE_S = 90 * 86400
#: meta key holding the random key the cookies are signed with.
KEY_META = "session_key"

#: this many wrong passwords within the window and nobody can try again until it passes. Counted
#: for everyone together: behind a proxy every visitor has the same address.
MAX_FAILURES = 10
WINDOW_S = 60.0


def login_enabled(services: Services) -> bool:
    web = services.config.web
    return bool(web.basic_auth_user and web.basic_auth_password)


def _signature(services: Services, expires: str) -> str:
    key = services.queue.get_meta(KEY_META)
    if not key:
        key = secrets.token_hex(32)
        services.queue.set_meta(KEY_META, key)
    web = services.config.web
    message = "\0".join((expires, web.basic_auth_user or "", web.basic_auth_password or ""))
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


def new_token(services: Services) -> str:
    expires = str(int(time.time()) + MAX_AGE_S)
    return f"{expires}.{_signature(services, expires)}"


def signed_in(request: Request, services: Services) -> bool:
    expires, _, signature = request.cookies.get(COOKIE, "").partition(".")
    if not (expires.isascii() and expires.isdigit()) or int(expires) < time.time():
        return False
    return hmac.compare_digest(signature.encode(), _signature(services, expires).encode())


def password_ok(services: Services, username: str, password: str) -> bool:
    web = services.config.web
    user = hmac.compare_digest(username.encode(), (web.basic_auth_user or "").encode())
    word = hmac.compare_digest(password.encode(), (web.basic_auth_password or "").encode())
    return login_enabled(services) and user and word


class Failures:
    """Recent wrong passwords, in memory."""

    def __init__(self) -> None:
        self._times: list[float] = []

    def blocked(self) -> bool:
        since = time.monotonic() - WINDOW_S
        self._times = [t for t in self._times if t > since]
        return len(self._times) >= MAX_FAILURES

    def add(self) -> None:
        self._times.append(time.monotonic())


def safe_next(target: str) -> str:
    """The page to open after signing in: a path on this site, never another address."""
    ok = (
        target.startswith("/")
        and not target.startswith(("//", "/login"))
        and "\\" not in target
        and target.isprintable()
    )
    return target if ok else "/"
