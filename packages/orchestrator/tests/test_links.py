from __future__ import annotations

from orchestrator.links import ids_of, links

SHOW = {"title": "Glass & Mountain", "tmdbId": 77, "tvdbId": 88, "imdbId": "tt99", "titleSlug": "glass-mountain"}


def test_an_episode_is_linked_by_the_number_tmdb_has() -> None:
    found = dict(links("sonarr", ids_of(SHOW, {"tvdbId": 5, "shown": (1, 13), "placed": True}), "https://s.example.com/"))
    assert list(found) == ["Sonarr", "Trakt", "TMDb", "TVDB", "IMDb", "Rotten Tomatoes"]
    assert found["Sonarr"] == "https://s.example.com/series/glass-mountain"
    assert found["TMDb"] == "https://www.themoviedb.org/tv/77/season/1/episode/13"
    assert found["Trakt"] == "https://app.trakt.tv/shows/tt99?view=episode&season=1&episode=13"
    assert found["Rotten Tomatoes"].endswith("search=Glass%20%26%20Mountain")
    assert found["TVDB"] == "https://thetvdb.com/dereferrer/episode/5"


def test_a_number_tmdb_does_not_have_leads_to_the_show() -> None:
    found = dict(links("sonarr", ids_of(SHOW, {"shown": (3, 1), "placed": False}), None))
    assert found["TMDb"] == "https://www.themoviedb.org/tv/77" and found["Trakt"].endswith("/shows/tt99") and "Sonarr" not in found
    assert found["TVDB"] == "https://thetvdb.com/dereferrer/series/88"


def test_a_movie() -> None:
    found = dict(links("radarr", ids_of({"title": "Paper Boats", "tmdbId": 9, "imdbId": "tt8", "titleSlug": "9"}), "https://r.example.com"))
    assert found["Radarr"] == "https://r.example.com/movie/9"
    assert found["Trakt"] == "https://app.trakt.tv/movies/tt8"
    assert found["TVDB"] == "https://thetvdb.com/search?query=Paper%20Boats"
