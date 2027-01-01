"""Minimal TMDb client (read-only, best-effort): the episode list of one show.

Uses the v3 API: ``GET /3/tv/{id}`` names the seasons, and ``append_to_response`` then returns up
to 20 of them in one more request. Failures are logged and return ``None``. The exception text is
never logged: it holds the full address, and with that the key.
"""

from __future__ import annotations

import datetime as _dt
import logging
from dataclasses import dataclass
from typing import Any

import requests

from mediacore.models import TmdbConfig

log = logging.getLogger(__name__)

_APPEND_LIMIT = 20


@dataclass(frozen=True)
class TmdbEpisode:
    season: int
    number: int
    title: str
    aired: _dt.date | None


def parse_date(text: str | None) -> _dt.date | None:
    try:
        return _dt.date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


class TmdbClient:
    def __init__(
        self, api_key: str, *, base_url: str = "https://api.themoviedb.org", timeout: float = 15.0
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    @classmethod
    def from_config(cls, cfg: TmdbConfig | None) -> TmdbClient | None:
        return cls(cfg.api_key) if cfg and cfg.api_key else None

    def _get_json(self, path: str, **params: str) -> Any | None:
        # TMDb hands out two kinds of key: a short one for the address, a long one for the header
        headers = {}
        if len(self.api_key) > 40:
            headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            params["api_key"] = self.api_key
        try:
            r = requests.get(
                f"{self.base_url}{path}", params=params, headers=headers, timeout=self.timeout
            )
            if r.status_code != 200:
                log.warning("TMDb %s: HTTP %s", path, r.status_code)
                return None
            return r.json()
        except (requests.RequestException, ValueError) as exc:
            log.warning("TMDb %s: %s", path, type(exc).__name__)
            return None

    def by_tvdb_id(self, tvdb_id: int) -> list[tuple[int, int, int]] | None:
        """(show, season, episode) of the episodes TMDb has under TVDB's id. None = no answer."""
        found = self._get_json(f"/3/find/{tvdb_id}", external_source="tvdb_id")
        return None if found is None else [
            (e["show_id"], e["season_number"], e["episode_number"]) for e in found.get("tv_episode_results") or []
        ]

    def episodes(self, show_id: int) -> list[TmdbEpisode] | None:
        """Every episode of the show, specials included. None unless all seasons could be read:
        with one missing, an episode in it would look like it does not exist."""
        show = self._get_json(f"/3/tv/{show_id}")
        if show is None:
            return None
        numbers = [s["season_number"] for s in show.get("seasons") or []]
        out: list[TmdbEpisode] = []
        for i in range(0, len(numbers), _APPEND_LIMIT):
            keys = [f"season/{n}" for n in numbers[i : i + _APPEND_LIMIT]]
            part = self._get_json(f"/3/tv/{show_id}", append_to_response=",".join(keys))
            if part is None or any(k not in part for k in keys):
                return None
            out += [
                TmdbEpisode(
                    e["season_number"], e["episode_number"], e.get("name") or "",
                    parse_date(e.get("air_date")),
                )
                for k in keys
                for e in part[k].get("episodes") or []
            ]
        return out
