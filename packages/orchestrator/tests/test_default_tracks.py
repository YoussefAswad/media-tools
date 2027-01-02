"""The default-tracks step: it edits in place, never the download's bytes, and never fails a job."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from conftest import build_test_services, mk, probe_of, radarr_config
from mediacore.audit import FAIL, OK, SKIP
from orchestrator.steps import DefaultTracksStep, default_tracks
from orchestrator.web.outcomes import outcome, step_text


@pytest.fixture
def made(tmp_path, monkeypatch):
    """A context for a dubbed file, and every edit the step makes as (path, flags)."""
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    services = build_test_services(tmp_path, radarr_config())
    services.config.policy.default_tracks = True
    edits = []

    def edit(path, flags):
        edits.append((path, flags))
        with open(path, "ab") as f:
            f.write(b"!")

    monkeypatch.setattr(default_tracks, "set_default_flags", edit)
    tracks = [mk(0, "video"), mk(1, "audio", language="eng", default=True),
              mk(2, "audio", language="jpn"), mk(3, "subtitle", language="eng")]
    ctx = SimpleNamespace(
        services=services, local_path=str(film), probe="stale",
        event=SimpleNamespace(title="Some Film", original_language="Japanese"),
        probe_fn=lambda path: probe_of(*tracks, path=path))
    return ctx, film, edits, tracks


def test_it_edits_the_file_itself(made) -> None:
    ctx, film, edits, _ = made
    got = DefaultTracksStep().run(ctx)
    assert got.result == OK and got.detail == "start with jpn audio; start with eng subtitles"
    assert edits == [(str(film), {1: False, 2: True, 3: True})]
    assert ctx.probe is None  # the steps after this one must not read the old flags


def test_a_file_shared_with_its_download_is_copied_first(made) -> None:
    ctx, film, _edits, _ = made
    seeding = film.with_name("seeding.mkv")
    os.link(film, seeding)
    assert DefaultTracksStep().run(ctx).result == OK
    assert seeding.read_bytes() == b"film" and film.read_bytes() == b"film!"
    assert sorted(p.name for p in film.parent.glob("*.mkv*")) == ["Film.mkv", "seeding.mkv"]


def test_a_right_file_is_not_touched(made) -> None:
    ctx, _film, edits, tracks = made
    tracks[1].default, tracks[2].default, tracks[3].default = False, True, True
    assert DefaultTracksStep().run(ctx).result == SKIP
    assert edits == []


def test_a_refused_edit_does_not_fail_the_job(made, monkeypatch) -> None:
    def refuse(path, flags):
        raise RuntimeError("no")

    monkeypatch.setattr(default_tracks, "set_default_flags", refuse)
    assert DefaultTracksStep().run(made[0]).result == FAIL


def test_it_is_off_unless_asked_for_and_only_for_mkv(made) -> None:
    ctx = made[0]
    step = DefaultTracksStep()
    assert step.applies(ctx)
    ctx.local_path = "/x/Film.mp4"
    assert not step.applies(ctx)
    ctx.local_path, ctx.services.config.policy.default_tracks = "/x/Film.mkv", False
    assert not step.applies(ctx)


def test_the_activity_page_says_it_in_words() -> None:
    action = {"tool": "default-tracks", "action": "flags", "result": "ok",
              "after": '{"detail": "start with jpn audio; start with eng subtitles"}'}
    words = "Starts with Japanese audio, starts with English subtitles"
    assert step_text(action) == words
    assert outcome([action]) == (words, False)
