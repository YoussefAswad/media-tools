from __future__ import annotations

import datetime as _dt
import logging

import pytest
import requests
from mediacore.models import TmdbConfig
from mediacore.tmdb import TmdbClient, TmdbEpisode


def _episode(season: int, number: int, aired: str | None):
    return {"season_number": season, "episode_number": number, "name": f"E{number}", "air_date": aired}


def _serve(monkeypatch, client: TmdbClient, show, broken: str = ""):
    asked = []

    def get(path, **params):
        keys = [k for k in params.get("append_to_response", "").split(",") if k]
        asked.append(keys)
        n = {k: int(k.split("/")[1]) for k in keys}
        return show if not keys else {
            k: {"episodes": [_episode(n[k], 1, "2026-01-02" if n[k] else None)]} for k in keys if k != broken}

    monkeypatch.setattr(client, "_get_json", get)
    return asked


def test_every_season_is_read_twenty_at_a_time(monkeypatch) -> None:
    client = TmdbClient("k")
    asked = _serve(monkeypatch, client, {"seasons": [{"season_number": n} for n in range(23)]})
    found = client.episodes(5)
    assert [len(a) for a in asked] == [0, 20, 3]
    assert found and len(found) == 23
    assert found[:2] == [TmdbEpisode(0, 1, "E1", None), TmdbEpisode(1, 1, "E1", _dt.date(2026, 1, 2))]


def test_a_missing_season_is_not_mistaken_for_an_empty_one(monkeypatch) -> None:
    client = TmdbClient("k")
    _serve(monkeypatch, client, {"seasons": [{"season_number": 1}, {"season_number": 2}]}, "season/2")
    assert client.episodes(5) is None


@pytest.mark.parametrize("key", ["s3cret", "s3cret" * 10])
def test_the_key_never_reaches_the_log(monkeypatch, caplog, key) -> None:
    def fail(url, params, headers, timeout):
        assert ("api_key" in params) != ("Authorization" in headers)
        raise requests.ConnectionError(f"{url}?api_key={key}")

    monkeypatch.setattr(requests, "get", fail)
    with caplog.at_level(logging.DEBUG):
        assert TmdbClient(key).episodes(5) is None
    assert "ConnectionError" in caplog.text and "s3cret" not in caplog.text


def test_no_key_no_client() -> None:
    assert TmdbClient.from_config(None) is None
    assert TmdbClient.from_config(TmdbConfig()) is None


def test_an_episode_is_found_by_its_tvdb_id(monkeypatch) -> None:
    client = TmdbClient("k")
    found = {"tv_episode_results": [{"show_id": 7, "season_number": 1, "episode_number": 13}]}
    monkeypatch.setattr(client, "_get_json", lambda path, **q: found if path == "/3/find/55" else None)
    assert client.by_tvdb_id(55) == [(7, 1, 13)]
    assert client.by_tvdb_id(56) is None
