"""Showing and reading times in the viewer's own time zone.

Everything stored is UTC. The zone comes from the browser (``poll.js`` keeps it in a ``tz``
cookie), not from the server's ``TZ``: the container here runs on ``EET``, which follows Greek
daylight saving and so sits an hour off Cairo for about four weeks each spring. With no usable
cookie everything falls back to UTC, and every form names the zone it is using.
"""

from __future__ import annotations

import datetime as _dt
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from fastapi import Request

from orchestrator.util import _DATE_RE, parse_time

UTC_ZONE = ZoneInfo("UTC")


def zone(name: str | None) -> ZoneInfo | None:
    """A zone by IANA name, or None. The name arrives from a cookie or a form, so any junk in
    it (a path, an empty string) has to read as "no zone" and never as an error."""
    if not name:
        return None
    try:
        return ZoneInfo(unquote(name))
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError
        return None


def viewer_zone(request: Request) -> ZoneInfo:
    return zone(request.cookies.get("tz")) or UTC_ZONE


def local(ts: str, tz: ZoneInfo) -> _dt.datetime:
    """A stored UTC ISO timestamp as a local datetime."""
    when = _dt.datetime.fromisoformat(ts)
    if when.tzinfo is None:
        when = when.replace(tzinfo=_dt.UTC)
    return when.astimezone(tz)


def to_utc(date: str, time: str | None, tz: ZoneInfo) -> _dt.datetime | None:
    """A form's local date and time as a UTC datetime, or None for an unusable date."""
    if not _DATE_RE.match(date or ""):
        return None
    try:
        naive = _dt.datetime.fromisoformat(f"{date}T{parse_time(time)}")
    except ValueError:  # 2026-02-31
        return None
    return naive.replace(tzinfo=tz).astimezone(_dt.UTC)


def day_label(day: _dt.date, *, today: _dt.date | None = None) -> str:
    """'18 Dec', with the year only when it is not this one."""
    today = today or _dt.date.today()
    text = f"{day.day} {day:%b}"
    return text if day.year == today.year else f"{text} {day.year}"


def when_label(ts: str, tz: ZoneInfo, now: _dt.datetime | None = None) -> str:
    """'14:32' today, 'Sun 22:47' within the week, '19 Dec' before that."""
    when = local(ts, tz)
    today = (now or _dt.datetime.now(_dt.UTC)).astimezone(tz).date()
    age = (today - when.date()).days
    if age == 0:
        return f"{when:%H:%M}"
    if 0 < age < 7:
        return f"{when:%a %H:%M}"
    return day_label(when.date(), today=today)
