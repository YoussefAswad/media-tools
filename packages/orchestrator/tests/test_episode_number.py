from __future__ import annotations

import datetime as _dt

import pytest
from conftest import FakeNotifier, build_test_services
from mediacore.arr.events import parse_event
from mediacore.tmdb import TmdbEpisode
from orchestrator.dispatch import Pipeline
from orchestrator.episode_number import SonarrEpisode, check
from orchestrator.steps import JobContext


def _day(n: int) -> _dt.date:
    return _dt.date(2026, 1, 1) + _dt.timedelta(days=n)


#: one long season of 24 weekly episodes, and two specials
LONG = [TmdbEpisode(1, n, f"Chapter {n}", _day(7 * n)) for n in range(1, 25)] + [
    TmdbEpisode(0, 1, "Beach Trip", _day(400)), TmdbEpisode(0, 2, "Zoe at Home", _day(401)),
]


def _second_season(n: int, title: str | None = None, aired: _dt.date | None = None):
    return SonarrEpisode(2, n, title or f"Chapter {n + 12}", aired or _day(7 * (n + 12)))


def test_a_season_tmdb_does_not_have_is_found_and_gets_a_rule() -> None:
    result = check(_second_season(1), (2, 1), LONG)
    assert result and (result.found.season, result.found.number) == (1, 13)
    assert result.rule == "seasons: {2: {season_offset: -1, episode_offset: 12}}"


def test_a_renumbered_file_is_fine() -> None:
    assert check(_second_season(1), (1, 13), LONG) is None


@pytest.mark.parametrize("want", [
    _second_season(1, title="TBA"),  # found by date alone
    _second_season(1, title="Episode 1", aired=_day(7 * 13 + 1)),  # listed a day later
    _second_season(1, aired=_day(300)),  # found by title alone
])
def test_title_or_date_is_enough(want) -> None:
    result = check(want, (2, 1), LONG)
    assert result and result.found.number == 13
    assert result.by_date == (not want.title.startswith("Chapter"))


def test_a_special_is_matched_by_its_title_and_gets_a_specials_rule() -> None:
    result = check(SonarrEpisode(0, 1, "Zoe at home!", _day(430)), (0, 1), LONG)
    assert result and result.rule == "specials: {1: 2}"


def test_no_rule_can_move_a_special_into_a_season() -> None:
    result = check(SonarrEpisode(0, 9, "Chapter 24", _day(900)), (0, 9), LONG)
    assert result and result.found.number == 24 and result.rule is None


def test_parts_are_not_mixed_up() -> None:
    listed = [TmdbEpisode(1, 1, "The Flood, Part 1", None), TmdbEpisode(1, 2, "The Flood, Part 2", None)]
    result = check(SonarrEpisode(2, 1, "The Flood (Part 2)", None), (2, 1), listed)
    assert result and result.found.number == 2


def test_a_whole_season_on_one_day_is_not_guessed_at() -> None:
    listed = [TmdbEpisode(1, n, f"Name {n}", _day(0)) for n in range(1, 9)]
    result = check(SonarrEpisode(2, 1, "TBA", _day(0)), (2, 1), listed)
    assert result and result.found is None


def test_a_different_title_under_the_same_number_is_no_alert_by_itself() -> None:
    assert check(SonarrEpisode(1, 3, "Translated Otherwise", _day(200)), (1, 3), LONG) is None


class _Sonarr:
    def __init__(self, path: str) -> None:
        self.path = path

    def series(self, series_id):
        return {"tmdbId": 77}

    def episodes_of_file(self, series_id, path):
        assert path == self.path
        return [{"seasonNumber": 2, "episodeNumber": 1, "title": "Chapter 13",
                 "airDate": _day(91).isoformat()}]


class _Tmdb:
    def __init__(self, listed) -> None:
        self.listed = listed

    def episodes(self, show_id):
        assert show_id == 77
        if isinstance(self.listed, Exception):
            raise self.listed
        return self.listed


@pytest.mark.parametrize(("name", "listed", "expected"), [
    ("Show - S02E01 - Chapter 13.mkv", LONG, "TMDb: S01E13 Chapter 13"),
    ("Show - S01E13 - Chapter 13.mkv", LONG, None),
    ("Show - S02E01 - Chapter 13.mkv", [TmdbEpisode(1, 13, "New Name", _day(91))], "check it first"),
    ("Show - S02E01 - Chapter 13.mkv", LONG[:5], "does not list this number"),
    ("Show - S02E01 - Chapter 13.mkv", None, None),  # TMDb is down
    ("Show - S02E01 - Chapter 13.mkv", RuntimeError("x"), None),
])
def test_the_pipeline_says_so_once(tmp_path, monkeypatch, name, listed, expected) -> None:
    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    services.tmdb = _Tmdb(listed)  # type: ignore[assignment]
    new = tmp_path / "Show" / name
    new.parent.mkdir()
    new.touch()
    monkeypatch.setattr(services, "arr_client", lambda app: _Sonarr(str(new)))
    payload = {"eventType": "Download", "series": {"id": 5, "title": "Show"}}
    ctx = JobContext(services, "job", parse_event("sonarr", payload), str(new), None, None)  # type: ignore[arg-type]
    for _ in range(2):  # the job, then a retry of it
        Pipeline(services, []).run(ctx)
    assert len(services.notifier.sent) == (expected is not None)
    if expected:
        assert expected in services.notifier.sent[0].body
