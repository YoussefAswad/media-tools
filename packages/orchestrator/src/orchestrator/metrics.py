"""Metric time-series store — a generic (ts, name, value) table on the shared SQLite connection.

Names are namespaced ``domain.field:instance`` strings, e.g. ``disk.used:/data`` or
``disk.pct:/state``. Samples are written by the worker's collection step and read back for the disk
growth estimate and the daily WAN check. Whole days older than ``raw_days`` are folded into
``metrics_hourly`` (:meth:`Metrics.compact`): every reading for 30 days came to 2.3 million rows and
237 MB that nothing looked at. Lives on the same ``_SerializedConnection``
as jobs/actions/downloads (see :func:`mediacore.audit.open_db`), so all access is serialized.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
import threading
from dataclasses import dataclass, field

_SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    TEXT NOT NULL,
    name  TEXT NOT NULL,
    value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_metrics_name_ts ON metrics(name, ts);
CREATE TABLE IF NOT EXISTS metrics_hourly (
    name TEXT NOT NULL,
    hour TEXT NOT NULL,      -- UTC, YYYY-MM-DDTHH
    avg  REAL NOT NULL,
    max  REAL NOT NULL,
    n    INTEGER NOT NULL,   -- samples in the hour; avg * n is their sum
    PRIMARY KEY (name, hour)
) WITHOUT ROWID;
"""


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")


def _iso_ago(days: float) -> str:
    return (_dt.datetime.now(_dt.UTC) - _dt.timedelta(days=days)).isoformat(timespec="seconds")


@dataclass
class Sample:
    """One metric reading. ``ts`` defaults to now so collectors just pass name+value."""

    name: str
    value: float
    ts: str = field(default_factory=_now)


class Metrics:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self._lock = threading.Lock()
        with self._lock:
            self.db.executescript(_SCHEMA)
            self.db.commit()

    def record_many(self, samples: list[Sample]) -> None:
        if not samples:
            return
        # NB: one execute() per row (each serialized by _SerializedConnection). executemany is
        # NOT wrapped by that connection subclass, so it would bypass the shared-access lock.
        with self._lock:
            for s in samples:
                self.db.execute(
                    "INSERT INTO metrics (ts, name, value) VALUES (?,?,?)",
                    (s.ts, s.name, s.value),
                )
            self.db.commit()

    def latest(self, name: str) -> tuple[str, float] | None:
        """(ts, value) of the most recent sample for ``name``, or None."""
        r = self.db.execute(
            "SELECT ts, value FROM metrics WHERE name=? ORDER BY ts DESC, id DESC LIMIT 1",
            (name,),
        ).fetchone()
        return (r["ts"], r["value"]) if r else None

    def span(
        self, name: str, *, since_days: float
    ) -> tuple[tuple[str, float], tuple[str, float]] | None:
        """The first and the last (ts, value) of ``name`` within the last ``since_days``, or None
        if there is nothing. An hourly average stands for the middle of its hour."""
        since = _iso_ago(since_days)
        last = self.latest(name)
        if last is None or last[0] < since:
            return None
        first = self.db.execute(
            "SELECT hour || ':30:00+00:00' ts, avg value FROM metrics_hourly "
            "WHERE name=? AND hour>=? ORDER BY hour LIMIT 1",
            (name, since[:13]),
        ).fetchone() or self.db.execute(
            "SELECT ts, value FROM metrics WHERE name=? AND ts>=? ORDER BY ts, id LIMIT 1",
            (name, since),
        ).fetchone()
        return (first["ts"], first["value"]), last

    def day_sum(self, name: str, day: str) -> tuple[float, int]:
        """(sum of values, number of samples) for ``name`` over one UTC day ``YYYY-MM-DD``.
        Only for days whose raw samples are still there, so yesterday is always fine.

        The count is returned beside the sum because a sum over a day with gaps in it is not a
        day's worth of anything — the caller decides whether there is enough coverage to trust it.
        """
        nxt = (_dt.date.fromisoformat(day) + _dt.timedelta(days=1)).isoformat()
        r = self.db.execute(
            "SELECT COALESCE(SUM(value), 0) s, COUNT(*) n FROM metrics "
            "WHERE name=? AND ts>=? AND ts<?",
            (name, day, nxt),
        ).fetchone()
        return float(r["s"]), int(r["n"])

    def compact(self, raw_days: int) -> int:
        """Fold whole UTC days older than ``raw_days`` into hourly rows. Returns raw rows removed.

        One day at a time, so the shared connection is never held for long. The hourly rows are
        computed from the raw ones and *replace* what is there, so a crash before the delete just
        means the day is done again.
        """
        cutoff = _dt.datetime.now(_dt.UTC).date() - _dt.timedelta(days=raw_days)
        removed = 0
        while True:
            oldest = self.db.execute("SELECT MIN(ts) t FROM metrics").fetchone()["t"]
            if oldest is None or oldest[:10] >= cutoff.isoformat():
                return removed
            day = oldest[:10]
            nxt = (_dt.date.fromisoformat(day) + _dt.timedelta(days=1)).isoformat()
            with self._lock:
                self.db.execute(
                    "INSERT OR REPLACE INTO metrics_hourly (name, hour, avg, max, n) "
                    "SELECT name, substr(ts, 1, 13) h, AVG(value), MAX(value), COUNT(*) "
                    "FROM metrics WHERE ts>=? AND ts<? GROUP BY name, h",
                    (day, nxt),
                )
                cur = self.db.execute("DELETE FROM metrics WHERE ts>=? AND ts<?", (day, nxt))
                self.db.commit()
            removed += cur.rowcount

    def prune_old(self, days: int) -> int:
        """Delete samples and hourly rows older than ``days``. Returns rows removed; non-positive
        disables."""
        if days <= 0:
            return 0
        ago = _iso_ago(days)
        with self._lock:
            raw = self.db.execute("DELETE FROM metrics WHERE ts<=?", (ago,))
            hourly = self.db.execute("DELETE FROM metrics_hourly WHERE hour<?", (ago[:13],))
            self.db.commit()
            return raw.rowcount + hourly.rowcount
