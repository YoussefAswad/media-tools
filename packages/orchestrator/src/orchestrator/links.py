"""The pages about a title on other sites, for its details.

Made from the ids Sonarr and Radarr already have, so nothing is asked anywhere. An episode's own page
is linked where the site can be given its id or number; otherwise the show's.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote


def ids_of(item: dict[str, Any], episode: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the links need of one of the arrs' series or movies."""
    found = {k: item.get(k) for k in ("title", "tmdbId", "tvdbId", "imdbId", "titleSlug")}
    if episode:
        found["episode"] = episode.get("tvdbId")
        # only a number that is TMDb's own leads to a page there
        found["number"] = episode.get("shown") if episode.get("placed") else None
    return found


def links(app: str, ids: dict[str, Any], home: str | None) -> list[tuple[str, str]]:
    """(name, address), the app first. ``home`` is where the arr itself is opened."""
    show, tmdb, imdb = app == "sonarr", ids.get("tmdbId"), ids.get("imdbId")
    title, number = quote(ids.get("title") or "", safe=""), ids.get("number")
    out = []
    # yours: the app that fetches it, and what you have seen
    if home:
        slug = ids.get("titleSlug")
        out.append((app.capitalize(), home.rstrip("/") + (f"/{'series' if show else 'movie'}/{slug}" if slug else "")))
    if imdb:  # Trakt opens a title by its IMDb id, and numbers episodes like TMDb
        out.append(("Trakt", f"https://app.trakt.tv/{'shows' if show else 'movies'}/{imdb}" + (
            f"?view=episode&season={number[0]}&episode={number[1]}" if number else "")))
    # the databases
    if tmdb:
        out.append(("TMDb", f"https://www.themoviedb.org/{'tv' if show else 'movie'}/{tmdb}" + (
            f"/season/{number[0]}/episode/{number[1]}" if number else "")))
    if ids.get("episode"):
        out.append(("TVDB", f"https://thetvdb.com/dereferrer/episode/{ids['episode']}"))
    elif ids.get("tvdbId"):
        out.append(("TVDB", f"https://thetvdb.com/dereferrer/series/{ids['tvdbId']}"))
    elif title:  # Radarr does not know TVDB's ids
        out.append(("TVDB", f"https://thetvdb.com/search?query={title}"))
    # the ratings
    if imdb:
        out.append(("IMDb", f"https://www.imdb.com/title/{imdb}/"))
    if title:  # it has no ids anyone else knows
        out.append(("Rotten Tomatoes", f"https://www.rottentomatoes.com/search?search={title}"))
    return out
