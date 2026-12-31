from __future__ import annotations

import pytest
from conftest import FakeNotifier, build_test_services
from mediacore.arr.events import parse_event
from orchestrator.dispatch import Pipeline
from orchestrator.episode_clash import clashes, episodes
from orchestrator.steps import JobContext


@pytest.mark.parametrize(("name", "expected"), [
    ("Show - S00E42 - Title.mkv", {(0, 42)}),
    ("Show.s01e02.1080p.mkv", {(1, 2)}),
    ("Show - S01E02-E04 - T.mkv", {(1, 2), (1, 3), (1, 4)}),
    ("Show - S01E02E03.mkv", {(1, 2), (1, 3)}),
    ("Show - S01E02-03.mkv", {(1, 2), (1, 3)}),
    ("Show - S01E02-1080p.mkv", {(1, 2)}),
    ("Show - S01E02-720p.mkv", {(1, 2)}),
    ("Show - S01E1071 - T.mkv", set()),
    ("Movie (2020).mkv", set()),
])
def test_episodes(name, expected) -> None:
    assert episodes(name) == expected


def _touch(root, *names):
    for n in names:
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()


def test_clashes_looks_at_the_whole_show_but_not_at_others(tmp_path) -> None:
    _touch(
        tmp_path,
        "Show/Specials/Show - S00E42 - New.mkv",
        "Show/Specials/Show - S00E42 - Old.mkv",
        "Show/Specials/Show - S00E42 - Old.srt",
        "Show/Specials/Show - S00E42 - New.tmp.mkv",
        "Show/Specials/Show - S00E43 - Other.mkv",
        "Show/Season 1/Show - S00E42 - Misfiled.mkv",
        "Show/Season 1/Show - S01E42 - Same number, other season.mkv",
        "Another/Specials/Another - S00E42 - X.mkv",
    )
    found = clashes(tmp_path / "Show/Specials/Show - S00E42 - New.mkv")
    assert [p.name for p in found] == ["Show - S00E42 - Misfiled.mkv", "Show - S00E42 - Old.mkv"]


@pytest.mark.parametrize(("app", "others", "messages"), [
    ("sonarr", ["Show - S00E42 - Old.mkv"], 1),
    ("sonarr", ["Show - S00E41 - Old.mkv"], 0),
    ("radarr", ["Show - S00E42 - Old.mkv"], 0),
])
def test_the_pipeline_warns_once_per_job(tmp_path, app, others, messages) -> None:
    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    root = tmp_path / "Show/Specials"
    _touch(root, "Show - S00E42 - New.mkv", *others)
    new = str(root / "Show - S00E42 - New.mkv")
    payload = {"eventType": "Download", "series": {"title": "Show"}, "movie": {"title": "Show"}}
    ctx = JobContext(services, "job", parse_event(app, payload), new, None, None)  # type: ignore[arg-type]
    Pipeline(services, []).run(ctx)
    Pipeline(services, []).run(ctx)  # a retry of the same job
    assert len(services.notifier.sent) == messages
    if messages:
        assert "already there: Show - S00E42 - Old.mkv" in services.notifier.sent[0].body
