from __future__ import annotations

import datetime as dt

from mediacore.db import open_db
from orchestrator.metrics import Metrics, Sample


def _db(tmp_path):
    return open_db(tmp_path / "state")


def test_record_and_latest(tmp_path) -> None:
    m = Metrics(_db(tmp_path))
    m.record_many([Sample("disk.pct:/data", 40.0), Sample("disk.pct:/data", 55.5)])
    latest = m.latest("disk.pct:/data")
    assert latest is not None
    assert latest[1] == 55.5
    assert m.latest("nope") is None


def test_record_many_empty_is_noop(tmp_path) -> None:
    m = Metrics(_db(tmp_path))
    m.record_many([])
    assert m.latest("x") is None


def _at(days: float, **clock) -> str:
    t = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    return t.replace(**clock).isoformat(timespec="seconds")


def test_span_is_first_and_last_in_the_window(tmp_path) -> None:
    m = Metrics(_db(tmp_path))
    assert m.span("d", since_days=7) is None
    first, last = _at(6), _at(1)
    m.record_many([Sample("d", v, ts=t) for t, v in ((_at(40), 1.0), (first, 2.0), (last, 3.0))])
    assert m.span("d", since_days=7) == ((first, 2.0), (last, 3.0))
    assert m.span("d", since_days=0.5) is None  # nothing recent


def test_compact_keeps_recent_samples_and_averages_the_rest(tmp_path) -> None:
    m = Metrics(_db(tmp_path))
    hour = {"hour": 3, "second": 0}
    old = [_at(5, minute=1, **hour), _at(5, minute=2, **hour), _at(5, hour=4, minute=0, second=0)]
    recent = _at(1)
    m.record_many([
        Sample("d", 10.0, ts=old[0]), Sample("d", 30.0, ts=old[1]), Sample("d", 50.0, ts=old[2]),
        Sample("e", 7.0, ts=old[0]), Sample("d", 60.0, ts=recent),
    ])
    assert m.compact(2) == 4
    rows = [tuple(r) for r in m.db.execute("SELECT * FROM metrics_hourly ORDER BY name, hour")]
    assert rows == [
        ("d", old[0][:13], 20.0, 30.0, 2), ("d", old[2][:13], 50.0, 50.0, 1),
        ("e", old[0][:13], 7.0, 7.0, 1),
    ]
    assert m.db.execute("SELECT COUNT(*) FROM metrics").fetchone()[0] == 1
    assert m.compact(2) == 0
    # the trend carries on across the join
    assert m.span("d", since_days=7) == ((f"{old[0][:13]}:30:00+00:00", 20.0), (recent, 60.0))


def test_compact_again_after_a_crash_does_not_count_twice(tmp_path) -> None:
    m = Metrics(_db(tmp_path))
    old = _at(5)
    m.record_many([Sample("d", 10.0, ts=old)])
    m.compact(2)
    m.record_many([Sample("d", 10.0, ts=old)])  # as if the delete had never happened
    m.compact(2)
    assert [tuple(r) for r in m.db.execute("SELECT avg, n FROM metrics_hourly")] == [(10.0, 1)]


def test_yesterday_stays_complete(tmp_path) -> None:
    m = Metrics(_db(tmp_path))
    day = (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=1)).isoformat()
    m.record_many([Sample("wan.rx", 5.0, ts=f"{day}T{h:02}:00:00+00:00") for h in range(24)])
    m.compact(2)
    assert m.day_sum("wan.rx", day) == (120.0, 24)


def test_prune_old(tmp_path) -> None:
    m = Metrics(_db(tmp_path))
    m.record_many([Sample("d", 1.0, ts=_at(40)), Sample("d", 1.0, ts=_at(10)), Sample("d", 2.0)])
    m.compact(2)
    assert m.prune_old(0) == 0
    assert m.prune_old(30) == 1
    assert m.db.execute("SELECT COUNT(*) FROM metrics_hourly").fetchone()[0] == 1
    assert m.latest("d")[1] == 2.0
