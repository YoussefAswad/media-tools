"""How old each backup is and what was uploaded, from a report the backup job writes.

The orchestrator never talks to the backups themselves, so it needs none of their passwords. The
report is a file of JSON lines, one per backup per night, newest last::

    {"at": "2026-01-02T05:20:00+0200", "name": "photos", "local": "<time>", "offsite": "<time>",
     "uploaded": 1234, "folders": {"/data/photos/new": 5678}}

``local`` and ``offsite`` are when the newest copy in each place was made, empty where there is
none. ``folders`` is the new data per folder before compression: only its proportions are used.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from orchestrator.alerts import CRIT, OK, Evaluation
from orchestrator.config import AlertRule, MonitoringConfig
from orchestrator.monitor.base import Collected

log = logging.getLogger(__name__)

PLACES = ("local", "offsite")


@dataclass
class Backup:
    name: str
    #: place -> when the newest copy there was made. A place it never went to is absent.
    made: dict[str, _dt.datetime] = field(default_factory=dict)
    #: the places whose newest copy is too old.
    old: set[str] = field(default_factory=set)
    #: bytes uploaded on the report's last day.
    uploaded: int = 0


@dataclass
class BackupReport:
    backups: list[Backup]
    #: day -> bytes uploaded, for every day with a report.
    days: dict[_dt.date, int]
    #: day -> (backup, folder) -> about how many of those bytes came from it.
    sources: dict[_dt.date, dict[tuple[str, str], float]]

    @property
    def last_day(self) -> _dt.date:
        return max(self.days)

    def biggest(self, since: _dt.date, limit: int = 5) -> list[tuple[str, str, int]]:
        """(backup, folder, bytes) of what was uploaded most since that day."""
        total: dict[tuple[str, str], float] = defaultdict(float)
        for day, sources in self.sources.items():
            if day >= since:
                for key, size in sources.items():
                    total[key] += size
        top = sorted(total.items(), key=lambda kv: -kv[1])[:limit]
        return [(name, folder, round(size)) for (name, folder), size in top if size >= 1]


def _when(text: object) -> _dt.datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        when = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=_dt.UTC)


def read_report(path: Path, max_age: _dt.timedelta, now: _dt.datetime) -> BackupReport | None:
    """The report, or None when it is missing, unreadable or has nothing usable in it."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        log.warning("backup report %s: %s", path, exc)
        return None
    backups: dict[str, Backup] = {}
    days: dict[_dt.date, int] = defaultdict(int)
    sources: dict[_dt.date, dict] = defaultdict(lambda: defaultdict(float))
    per_day: dict[tuple[_dt.date, str], int] = defaultdict(int)
    for line in lines:
        try:
            row = json.loads(line)
            at, name, uploaded = _when(row["at"]), str(row["name"]), int(row["uploaded"])
            folders = {str(k): float(v) for k, v in row["folders"].items()}
        except (ValueError, KeyError, TypeError, AttributeError):  # cut off while being written
            continue
        if at is None:
            continue
        backup = backups.setdefault(name, Backup(name))
        for place in PLACES:
            made = _when(row.get(place))
            # empty after an earlier time means it could not be read that night, not that it is gone
            if made and made >= backup.made.get(place, made):
                backup.made[place] = made
        day = at.date()  # in the zone the backups run in: a night is one day there
        days[day] += uploaded
        per_day[day, name] += uploaded
        whole = sum(folders.values())
        for folder, size in folders.items():
            sources[day][name, folder] += uploaded * size / whole if whole else 0
    if not backups:
        return None
    last = max(days)
    for b in backups.values():
        b.uploaded = per_day.get((last, b.name), 0)
        b.old = {place for place, made in b.made.items() if now - made > max_age}
    return BackupReport(sorted(backups.values(), key=lambda b: b.name), dict(days), dict(sources))


def collect_backups(
    path: Path, max_age_h: int, rule: AlertRule, now: _dt.datetime | None = None
) -> Collected:
    now = now or _dt.datetime.now(_dt.UTC)
    report = read_report(path, _dt.timedelta(hours=max_age_h), now)
    evals: list[Evaluation] = []
    if rule.enabled:
        evals.append(Evaluation(
            key="backups", label="Backup report", severity=OK if report else CRIT,
            detail="The backup report can be read" if report
            else f"The backup report {path} cannot be read", rule=rule,
        ))
        for b in report.backups if report else []:
            for place, made in b.made.items():
                where = "" if place == "local" else " (off-site)"
                days = (now - made).total_seconds() / 86400
                evals.append(Evaluation(
                    key=f"backup:{b.name}:{place}", label=f"Backup {b.name}{where}",
                    severity=CRIT if place in b.old else OK,
                    detail=f"The newest backup of {b.name}{where} is {days:.1f} days old", rule=rule,
                ))
    return [], evals, report


class BackupMonitor:
    name = "backups"

    def __init__(self, mon: MonitoringConfig) -> None:
        self.mon = mon

    @property
    def enabled(self) -> bool:
        return self.mon.backups.enabled

    @property
    def interval_s(self) -> int:
        return self.mon.backups.interval_s

    def collect(self) -> Collected:
        cfg = self.mon.backups
        return collect_backups(cfg.report, cfg.max_age_h, self.mon.backup_alert)
