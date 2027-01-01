"""Minimal qBittorrent WebUI API client (best-effort).

Used to snapshot a torrent's consumed bandwidth (downloaded + uploaded) at import time, before
the user deletes the torrent, and to show, start and stop downloads. Like :class:`mediacore.notify.Notifier`, every call is best-effort:
failures are logged and return ``None`` rather than raising, so they never break the pipeline.

The target instance has ``WebUI\\HostHeaderValidation=true``, so requests send a matching
``Referer`` header. The session cookie is reused and re-authenticated on a 403.
"""

from __future__ import annotations

import logging
from typing import Any

import requests

from mediacore.models import QbitConfig

log = logging.getLogger(__name__)


class QbitClient:
    def __init__(self, base_url: str, username: str, password: str, *, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.session = requests.Session()
        # HostHeaderValidation requires a Referer that matches the WebUI address.
        self.session.headers.update({"Referer": self.base_url})
        self._authed = False

    @classmethod
    def from_config(cls, cfg: QbitConfig) -> QbitClient:
        return cls(cfg.base_url, cfg.username, cfg.password)

    def login(self) -> bool:
        try:
            r = self.session.post(
                f"{self.base_url}/api/v2/auth/login",
                data={"username": self.username, "password": self.password},
                timeout=self.timeout,
            )
            # Success signalling varies by build: some return 200 "Ok.", others 204 No Content.
            # A wrong password returns 200 "Fails."; a banned IP returns 403.
            self._authed = r.status_code in (200, 204) and r.text.strip().lower() != "fails."
            if not self._authed:
                log.warning("qbit login failed: %s %s", r.status_code, r.text[:80])
            return self._authed
        except requests.RequestException as exc:
            log.warning("qbit login error: %s", exc)
            return False

    def _get(self, path: str, params: dict[str, Any]) -> Any | None:
        for attempt in (1, 2):
            if not self._authed and not self.login():
                return None
            try:
                r = self.session.get(f"{self.base_url}{path}", params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                log.warning("qbit GET %s error: %s", path, exc)
                return None
            if r.status_code == 403 and attempt == 1:
                self._authed = False  # session expired; re-auth once
                continue
            if not r.ok:
                log.warning("qbit GET %s -> %s", path, r.status_code)
                return None
            try:
                return r.json()
            except ValueError:
                return None
        return None

    def torrent_by_hash(self, infohash: str) -> dict[str, Any] | None:
        """Return the transfer stats for one torrent, or None if unavailable.

        The arr ``downloadId`` is an uppercase hash; qBittorrent keys torrents by the lowercase
        hash, so we normalize before querying and matching.
        """
        if not infohash:
            return None
        h = infohash.lower()
        data = self._get("/api/v2/torrents/info", {"hashes": h})
        if not isinstance(data, list) or not data:
            return None
        t = next((x for x in data if str(x.get("hash", "")).lower() == h), data[0])
        return {
            "name": t.get("name", ""),
            "downloaded": int(t.get("downloaded") or 0),
            "uploaded": int(t.get("uploaded") or 0),
            "total_size": int(t.get("total_size") or 0),
            "category": t.get("category") or "",
            "completion_on": int(t.get("completion_on") or 0),
            "added_on": int(t.get("added_on") or 0),
            "state": t.get("state") or "",
            "hash": h,
        }

    def torrents(self) -> dict[str, dict[str, Any]] | None:
        """Every torrent by its lowercase hash, or None when qBittorrent does not answer."""
        data = self._get("/api/v2/torrents/info", {})
        if not isinstance(data, list):
            return None
        return {str(t.get("hash", "")).lower(): t for t in data}

    def start(self, infohash: str) -> bool:
        return self._switch(infohash, "start", "resume")

    def stop(self, infohash: str) -> bool:
        return self._switch(infohash, "stop", "pause")

    def _switch(self, infohash: str, action: str, old_name: str) -> bool:
        """qBittorrent 5 renamed pause and resume to stop and start."""
        for name in (action, old_name):
            r = self._post(f"/api/v2/torrents/{name}", {"hashes": infohash.lower()})
            if r is None or r.status_code != 404:
                break
        return r is not None and r.ok

    def _post(self, path: str, data: dict[str, str]) -> requests.Response | None:
        for _ in (1, 2):
            if not self._authed and not self.login():
                return None
            try:
                r = self.session.post(f"{self.base_url}{path}", data=data, timeout=self.timeout)
            except requests.RequestException as exc:
                log.warning("qbit POST %s error: %s", path, exc)
                return None
            if r.status_code != 403:
                break
            self._authed = False  # session expired; sign in again once
        if not r.ok:
            log.warning("qbit POST %s -> %s", path, r.status_code)
        return r

    def speed(self) -> dict[str, Any] | None:
        """Which of its two speeds is in use, the limits of that one in bytes a second (0 is none),
        and when the other one takes over. ``until`` is None when nothing changes it by itself."""
        mode, prefs = self._get("/api/v2/transfer/speedLimitsMode", {}), self._get("/api/v2/app/preferences", {})
        if not isinstance(prefs, dict) or mode is None:
            return None
        slow = bool(mode)
        until = None
        # only the plain case, every day: on other days the next change may not be the next time
        if prefs.get("scheduler_enabled") and prefs.get("scheduler_days") == 0:
            end = "to" if slow else "from"
            until = f"{prefs[f'schedule_{end}_hour']:02}:{prefs[f'schedule_{end}_min']:02}"
        kind = "alt_" if slow else ""
        # below 0 is an old way of saying none
        down, up = (max(0, int(prefs.get(f"{kind}{way}_limit") or 0)) for way in ("dl", "up"))
        return {"slow": slow, "down": down, "up": up, "until": until}

    def set_slow(self, slow: bool) -> bool:
        r = self._post("/api/v2/transfer/setSpeedLimitsMode", {"mode": str(int(slow))})
        return r is not None and r.ok
