from __future__ import annotations

import datetime as _dt
from types import SimpleNamespace

import pytest
from conftest import FakeNotifier, build_test_services
from mediacore.models import ArrInstance, CoreConfig, TmdbConfig
from mediacore.renumber.models import SeasonConfig, ShowConfig
from mediacore.tmdb import TmdbEpisode
from orchestrator.config import OrchestratorConfig
from orchestrator.dispatch import Dispatcher, rerun_payload
from orchestrator.hub import Hub, episode_release, shows_ahead
from orchestrator.numbering import Numbering
from orchestrator.worker import Worker

NOW = _dt.datetime(2026, 6, 1, 12, tzinfo=_dt.UTC)


def _day(n: int) -> _dt.date:
    return _dt.date(2026, 1, 1) + _dt.timedelta(days=n)


#: one long season on TMDb; on TVDB its 13th episode starts season 2
LISTED = [TmdbEpisode(1, n, f"Chapter {n}", _day(7 * n)) for n in range(1, 25)] + [
    TmdbEpisode(0, 1, "Beach Trip", _day(400)), TmdbEpisode(0, 2, "Zoe at Home", _day(401))]
SERIES = {"id": 5, "title": "Show", "tmdbId": 77}


def _ep(season: int, number: int, title: str, day: int = 900, **kw) -> dict:
    return {"id": 1000 * season + number, "seriesId": 5, "tvdbId": 90 + number, "seasonNumber": season,
            "episodeNumber": number, "title": title, "airDate": _day(day).isoformat(), **kw}


class Tmdb:
    def __init__(self, listed=LISTED, ids=None) -> None:
        self.listed, self.ids, self.asked = listed, ids or {}, []

    def episodes(self, show):
        self.asked.append("show")
        return self.listed

    def by_tvdb_id(self, tvdb):
        self.asked.append("id")
        return self.ids if self.ids is None else self.ids.get(tvdb, [])


class Sonarr:
    """One show with one file, and the calls that re-register it."""

    def __init__(self, folder, episode, path) -> None:
        self.folder, self.ep, self.path, self.imported = folder, episode, path, []

    def series(self, series_id): return SERIES | {"path": str(self.folder)}
    def titles(self): return [self.series(5)]
    def episodes_of_file(self, series_id, path): return [self.ep] if path == str(self.path) else []
    def episode(self, episode_id): return self.ep
    def get_episode_id(self, series_id, season, number):
        assert (season, number) == (self.ep["seasonNumber"], self.ep["episodeNumber"]), "Sonarr's own number"
        return self.ep["id"]
    def get_episode_file(self, episode_id): return {"path": str(self.path)} if self.path.exists() else None
    def refresh(self, series_id): return {}
    def detect_file(self, series_id, path, season, ep_id, **kw): return {"path": path}
    def import_file(self, series_id, ep_id, candidate):
        self.imported.append((ep_id, candidate["path"]))
        return {}


@pytest.fixture()
def show(tmp_path, monkeypatch):
    def make(episode: dict, tmdb: Tmdb, *, name: str = "", rules=()):
        cfg = OrchestratorConfig(enable_quality_check=False, enable_prune=False, tmdb=TmdbConfig(api_key="k", renumber=True))
        cfg.arr = CoreConfig().arr
        cfg.arr.sonarr = ArrInstance(base_url="http://sonarr", api_key="k")
        cfg.shows = list(rules)
        services = build_test_services(tmp_path, cfg)
        services.notifier = FakeNotifier()
        services.numbering.client = tmdb
        folder = tmp_path / "Show"
        s, n = episode["seasonNumber"], episode["episodeNumber"]
        file = folder / f"Season {s}" / (name or f"Show - S{s:02}E{n:02} - {episode['title']}.mkv")
        file.parent.mkdir(parents=True)
        file.write_bytes(b"new")
        sonarr = Sonarr(folder, episode, file)
        monkeypatch.setattr(services, "arr_client", lambda app: sonarr if app == "sonarr" else None)
        disp = Dispatcher(services, probe_fn=lambda p: None, prune_runner=lambda a, **k: None)

        def run(payload=None):
            payload = payload or {"app": "sonarr", "payload": {
                "eventType": "Download", "series": {"id": 5, "title": "Show"},
                "episodes": [episode], "episodeFile": {"path": str(sonarr.path)}}}
            job = services.queue.enqueue("arr_event", payload, label=f"Show - S{s:02}E{n:02}")
            out = disp.dispatch(job, payload)
            return next(x for x in out.steps if x.tool == "seasonal-shift"), services.queue.get(job).label

        return SimpleNamespace(run=run, services=services, sonarr=sonarr, folder=folder, file=file)
    return make


def _files(folder) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*.mkv"))


def test_a_new_episode_gets_the_number_of_its_id(show) -> None:
    t = show(_ep(2, 3, "Translated Otherwise"), Tmdb(ids={93: [(77, 1, 15), (1, 9, 9)]}))
    step, label = t.run()
    assert step.result == "ok", step.error
    assert _files(t.folder) == ["Season 1/Show - S01E15 - Translated Otherwise.mkv"]
    assert t.sonarr.imported == [(2003, str(t.folder / "Season 1" / "Show - S01E15 - Translated Otherwise.mkv"))]
    assert label == "Show - S01E15"
    t.sonarr.path = t.folder / _files(t.folder)[0]
    step, _ = t.run()  # Sonarr reports its own import
    assert step.result == "skip" and _files(t.folder) == ["Season 1/Show - S01E15 - Translated Otherwise.mkv"]


@pytest.mark.parametrize(("episode", "ids", "how", "use"), [
    (_ep(2, 3, "Chapter 15"), {}, "title", (1, 15)),
    (_ep(2, 3, "TBA", 7 * 15), {}, "date", (1, 15)),
    (_ep(1, 4, "Chapter 4"), {}, "same", (1, 4)),
    (_ep(0, 1, "Zoe at Home"), {}, "guess", None),  # a special needs its id
    (_ep(0, 1, "Zoe at Home"), {91: [(77, 0, 2)]}, "id", (0, 2)),
    (_ep(2, 3, "Chapter 15"), {93: [(77, 1, 9)]}, "conflict", None),
    (_ep(1, 4, "Translated Otherwise"), {}, "unsure", None),
    (_ep(3, 1, "Tomorrow"), {}, "missing", None),
    (_ep(3, 1, "Tomorrow"), None, "down", None),
])
def test_what_settles_the_number(tmp_path, episode, ids, how, use) -> None:
    services = build_test_services(tmp_path)
    services.numbering.client = tmdb = Tmdb()
    tmdb.ids = ids
    answer = services.numbering.resolve(SERIES, episode)
    assert (answer.how, answer.use) == (how, use)


def test_a_rule_overrules_tmdb_also_on_a_second_run(show) -> None:
    rule = ShowConfig(name="Show", path="/x", seasons={2: SeasonConfig(season_offset=-1, episode_offset=50)})
    t = show(_ep(2, 3, "Chapter 15"), Tmdb(ids={93: [(77, 1, 15)]}), rules=[rule])
    t.run()
    assert _files(t.folder) == ["Season 1/Show - S01E53 - Chapter 15.mkv"]
    t.sonarr.path = t.folder / _files(t.folder)[0]
    step, _ = t.run(rerun_payload("sonarr", str(t.sonarr.path)))
    assert step.result == "skip" and not t.services.notifier.sent[1:]


def test_a_number_that_is_taken_is_never_overwritten(show) -> None:
    t = show(_ep(2, 3, "Chapter 15"), Tmdb(ids={93: [(77, 1, 15)]}))
    other = t.folder / "Season 1" / "Show - S01E15 - Something Else.mkv"
    other.parent.mkdir()
    other.write_bytes(b"old")
    step, _ = t.run()
    assert step.result == "fail" and "Something Else" in step.error
    assert t.file.exists() and other.read_bytes() == b"old" and len(t.services.notifier.sent) == 1


def test_a_rerun_leaves_the_name_alone_but_says_so(show) -> None:
    t = show(_ep(2, 3, "Chapter 15"), Tmdb(ids={93: [(77, 1, 15)]}))
    step, _ = t.run(rerun_payload("sonarr", str(t.file)))
    assert step.result == "skip" and t.file.exists()
    assert "TMDb: S01E15" in t.services.notifier.sent[0].body


def test_an_episode_tmdb_gets_later_is_renamed_then(show) -> None:
    tmdb = Tmdb(LISTED[:5])
    t = show(_ep(2, 3, "Chapter 15"), tmdb)
    step, label = t.run()
    assert step.result == "skip" and label == "Show - S02E03" and not t.services.notifier.sent
    numbering = t.services.numbering
    worker = Worker(t.services)
    t.services.queue.mark_done(t.services.queue.list()[0].id)
    numbering.wait(numbering.of_file(5, str(t.file), []), NOW)
    worker._find_numbers(NOW + _dt.timedelta(hours=1))
    assert tmdb.asked.count("show") == 2, "not before a day has passed"
    worker._find_numbers(NOW + _dt.timedelta(days=1))
    assert not t.services.queue.list(statuses=("queued",))
    tmdb.listed = LISTED
    worker._find_numbers(NOW + _dt.timedelta(days=2))
    job = t.services.queue.list(statuses=("queued",))[0]
    step, _ = t.run(job.payload)
    assert step.result == "ok" and _files(t.folder) == ["Season 1/Show - S01E15 - Chapter 15.mkv"]
    assert numbering.waiting() == {}


def test_it_gives_up_after_two_weeks_and_says_so(show) -> None:
    t = show(_ep(3, 1, "Tomorrow"), Tmdb())
    numbering = t.services.numbering
    numbering.wait(numbering.of_file(5, str(t.file), []), NOW)
    Worker(t.services)._find_numbers(NOW + _dt.timedelta(days=15))
    assert numbering.waiting() == {} and "not on TMDb" in t.services.notifier.sent[0].title


def test_a_file_with_two_episodes_is_left_alone(show, monkeypatch) -> None:
    t = show(_ep(2, 3, "Chapter 15"), Tmdb(), name="Show - S02E03-E04 - Two.mkv")
    monkeypatch.setattr(t.sonarr, "episodes_of_file", lambda *a: [_ep(2, 3, "a"), _ep(2, 4, "b")])
    step, _ = t.run()
    assert step.result == "skip" and t.file.exists()


def _numbering(tmp_path, tmdb) -> Numbering:
    numbering = build_test_services(tmp_path).numbering
    numbering.client = tmdb
    return numbering


def test_pages_show_the_number_the_file_gets(tmp_path) -> None:
    tmdb = Tmdb()
    numbering = _numbering(tmp_path, tmdb)
    rows = [_ep(2, n, f"Chapter {n + 12}", series=SERIES, airDateUtc=f"2026-05-0{n}T10:00:00Z", monitored=True) for n in (1, 2)]
    numbering.put_on(rows)
    assert [episode_release(r).title for r in rows] == ["Show S01E13", "Show S01E14"]
    assert shows_ahead(rows, [], lambda *a: [])[0].title == "Show S01E13"
    numbering.put_on(rows)
    assert tmdb.asked == ["show"], "asked once, and not by id when the title settles it"


def test_the_queue_shows_which_part_of_a_long_season_a_pack_is(tmp_path, monkeypatch) -> None:
    from orchestrator import hub as hubmod

    services = build_test_services(tmp_path)
    services.config.arr.sonarr = ArrInstance(base_url="http://sonarr", api_key="k")
    services.numbering.client = Tmdb()
    rows = [{"id": n, "downloadId": "A", "seriesId": 5, "seasonNumber": 2, "series": SERIES,
             "episode": _ep(2, n, f"Chapter {n + 12}")} for n in (1, 2, 3)]
    monkeypatch.setattr(hubmod, "client_for", lambda app, inst: SimpleNamespace(queue=lambda: rows))
    assert Hub(services).downloads()[0].title == "Show S01E13-E15"


def test_a_tmdb_that_is_down_is_not_asked_for_every_row(tmp_path) -> None:
    tmdb = Tmdb(listed=None)
    rows = [_ep(1, n, "x", series=SERIES | {"tmdbId": n}, seriesId=5) for n in range(1, 40)]
    _numbering(tmp_path, tmdb).put_on(rows)
    assert len(tmdb.asked) < 20 and rows[3]["shown"] == (1, 4) and not rows[3]["placed"]
