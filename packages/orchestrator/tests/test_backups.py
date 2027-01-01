from __future__ import annotations

import datetime as _dt
import json

import pytest
from orchestrator.alerts import CRIT, OK
from orchestrator.config import AlertRule
from orchestrator.monitor import collect_backups

NOW = _dt.datetime(2026, 1, 3, 9, tzinfo=_dt.UTC)


def _line(day: int, name: str, *, local="", offsite="", uploaded=0, folders=None) -> str:
    return json.dumps({
        "at": f"2026-01-{day:02}T05:20:00+0200", "name": name, "local": local, "offsite": offsite,
        "uploaded": uploaded, "folders": folders or {},
    })


def _collect(tmp_path, *lines: str):
    path = tmp_path / "nightly.jsonl"
    path.write_text("\n".join(lines) + "\n")
    _, evals, report = collect_backups(path, 36, AlertRule(), NOW)
    return {e.key: e.severity for e in evals}, report


def test_only_a_backup_that_is_too_old_is_critical(tmp_path) -> None:
    fresh, old = "2026-01-03T03:00:01.05437481+02:00", "2026-01-01T03:00:00+02:00"
    severity, report = _collect(
        tmp_path,
        _line(3, "photos", local=fresh, offsite=old),
        _line(3, "games", offsite=fresh),  # never had a local copy, so nothing is missing
    )
    assert severity == {
        "backups": OK, "backup:photos:local": OK, "backup:photos:offsite": CRIT,
        "backup:games:offsite": OK,
    }
    assert {b.name: b.old for b in report.backups} == {"photos": {"offsite"}, "games": set()}


def test_a_night_it_could_not_be_read_keeps_the_last_known_time(tmp_path) -> None:
    _, report = _collect(
        tmp_path, _line(2, "photos", offsite="2026-01-02T03:00:00+02:00"), _line(3, "photos"),
    )
    assert report.backups[0].made["offsite"].day == 2


def test_uploads_add_up_per_day_and_are_shared_out_over_the_folders(tmp_path) -> None:
    _, report = _collect(
        tmp_path,
        _line(2, "photos", uploaded=1000, folders={"/a": 10}),
        _line(3, "photos", uploaded=300, folders={"/a": 100, "/b": 200}),  # sizes uncompressed
        _line(3, "photos", uploaded=50),  # a second run that night
        _line(3, "games", uploaded=40, folders={"/c": 0}),
    )
    assert {d.day: n for d, n in report.days.items()} == {2: 1000, 3: 390}
    assert {b.name: b.uploaded for b in report.backups} == {"photos": 350, "games": 40}
    assert report.biggest(report.last_day) == [("photos", "/b", 200), ("photos", "/a", 100)]
    assert report.biggest(_dt.date(2026, 1, 2), limit=1) == [("photos", "/a", 1100)]


def test_a_line_cut_off_while_being_written_is_skipped(tmp_path) -> None:
    _, report = _collect(tmp_path, _line(3, "photos", uploaded=5), '{"at": "2026-01-03T05:', "[]")
    assert report.days == {_dt.date(2026, 1, 3): 5}


@pytest.mark.parametrize("text", [None, "", "not json"])
def test_no_usable_report_is_critical(tmp_path, text) -> None:
    path = tmp_path / "nightly.jsonl"
    if text is not None:
        path.write_text(text)
    _, evals, report = collect_backups(path, 36, AlertRule(), NOW)
    assert report is None
    assert [(e.key, e.severity) for e in evals] == [("backups", CRIT)]
