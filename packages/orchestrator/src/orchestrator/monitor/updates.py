"""Whether a newer image is out for each container. Reports only; installing is not its job."""

from __future__ import annotations

import datetime as _dt

from mediacore.docker_status import DockerStatusClient, ImageStatus

from orchestrator.config import WEEKDAYS, MonitoringConfig
from orchestrator.monitor.base import Collected

#: try again this soon when no registry answered, e.g. right after a reboot.
RETRY_S = 900


def pending(images: list[ImageStatus]) -> dict[str, list[str]]:
    """Compose project -> the containers in it that have an update."""
    out: dict[str, list[str]] = {}
    for i in images:
        if i.update:
            out.setdefault(i.project or "other", []).append(i.name)
    return out


def last_due(now: _dt.datetime, weekday: str, hour: int) -> _dt.datetime:
    """The most recent moment the weekly message was due."""
    due = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    due -= _dt.timedelta(days=(now.weekday() - WEEKDAYS.index(weekday)) % 7)
    return due if due <= now else due - _dt.timedelta(days=7)


class UpdateMonitor:
    name = "updates"

    def __init__(self, mon: MonitoringConfig) -> None:
        self.mon = mon
        self.client = DockerStatusClient(str(mon.docker.socket))
        self._failed = False

    @property
    def enabled(self) -> bool:
        return self.mon.updates.enabled and self.mon.docker.enabled

    @property
    def interval_s(self) -> int:
        every = self.mon.updates.interval_s
        return min(RETRY_S, every) if self._failed else every

    def collect(self) -> Collected:
        images = self.client.image_updates()
        self._failed = not images or all(i.update is None for i in images)
        return [], [], None if self._failed else images
