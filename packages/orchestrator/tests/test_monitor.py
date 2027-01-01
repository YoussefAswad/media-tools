from __future__ import annotations

from pathlib import Path

from mediacore.docker_status import ContainerStatus
from mediacore.host import SystemSnapshot
from mediacore.scrutiny import DriveStatus
from orchestrator.alerts import CRIT, OK, WARN
from orchestrator.config import AlertRule, DiskWatch, DockerSource
from orchestrator.monitor import (
    collect_containers,
    collect_disks,
    collect_smart,
    collect_system,
    read_disk,
    scalar_severity,
)
from orchestrator.monitor.disk import _disk_severity
from orchestrator.monitor.docker import _container_severity


class FakeDocker:
    def __init__(self, containers) -> None:
        self._c = containers

    def containers(self):
        return self._c


def _cs(name, state="running", health=None):
    return ContainerStatus(name=name, state=state, status="x", health=health, up=(state == "running"))


def test_read_disk_real_path(tmp_path) -> None:
    rep = read_disk(DiskWatch(path=tmp_path, label="TMP"))
    assert rep is not None
    assert rep.total > 0
    assert 0 <= rep.pct <= 100
    assert rep.used + rep.free <= rep.total + 1  # rounding slack


def test_read_disk_missing_path() -> None:
    assert read_disk(DiskWatch(path=Path("/no/such/mount/xyz"), label="X")) is None


def test_disk_severity_pct_thresholds() -> None:
    w = DiskWatch(path=Path("/x"), label="X", warn_pct=80, crit_pct=95, crit_free=None)
    assert _disk_severity(w, pct=50, free=10**12) == OK
    assert _disk_severity(w, pct=85, free=10**12) == WARN
    assert _disk_severity(w, pct=96, free=10**12) == CRIT


def test_disk_severity_free_thresholds() -> None:
    # pct is comfortable, but absolute free space trips the alert.
    w = DiskWatch(
        path=Path("/x"), label="X", warn_pct=None, crit_pct=None,
        warn_free="200GB", crit_free="50GB",
    )
    assert _disk_severity(w, pct=10, free=300 * 10**9) == OK
    assert _disk_severity(w, pct=10, free=150 * 10**9) == WARN
    assert _disk_severity(w, pct=10, free=40 * 10**9) == CRIT


def test_collect_disks_shapes(tmp_path) -> None:
    disks = [DiskWatch(path=tmp_path, label="TMP")]
    samples, evals, reports = collect_disks(disks, AlertRule())
    assert [r.label for r in reports] == ["TMP"]
    names = {s.name for s in samples}
    assert names == {
        f"disk.used:{tmp_path}",
        f"disk.free:{tmp_path}",
        f"disk.total:{tmp_path}",
        f"disk.pct:{tmp_path}",
    }
    assert len(evals) == 1
    assert evals[0].key == f"disk:{tmp_path}"
    assert evals[0].label == "TMP"


def test_an_unreadable_disk_is_critical(tmp_path) -> None:
    disks = [
        DiskWatch(path=tmp_path, label="OK"),
        DiskWatch(path=Path("/no/such/mount/xyz"), label="GONE"),
    ]
    samples, evals, reports = collect_disks(disks, AlertRule())
    assert [(e.key, e.severity) for e in evals] == [
        (f"disk:{tmp_path}", evals[0].severity),
        ("disk:/no/such/mount/xyz", CRIT),
    ]
    assert not [s for s in samples if "/no/such" in s.name]
    assert [r.label for r in reports] == ["OK"]


def test_a_hung_disk_counts_as_unreadable_and_leaves_one_thread(monkeypatch) -> None:
    import threading
    import types

    import orchestrator.monitor.disk as disk

    release, calls = threading.Event(), []

    def hang(path):
        calls.append(path)
        release.wait(10)
        raise OSError("gone")

    monkeypatch.setattr(disk, "PROBE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(disk.shutil, "disk_usage", hang)
    watch = DiskWatch(path="/hung", label="HUNG")
    try:
        assert read_disk(watch) is None
        assert read_disk(watch) is None
        assert calls == ["/hung"]  # the second call waited on the first
    finally:
        release.set()
    disk._probes["/hung"].join(5)
    monkeypatch.undo()
    monkeypatch.setattr(disk.shutil, "disk_usage", lambda p: types.SimpleNamespace(
        total=100, used=10, free=90))
    assert read_disk(watch) is not None  # answers again once the drive does


def test_container_severity() -> None:
    assert _container_severity(_cs("a")) == OK
    assert _container_severity(_cs("a", health="healthy")) == OK
    assert _container_severity(_cs("a", health="starting")) == OK
    assert _container_severity(_cs("a", health="unhealthy")) == WARN
    assert _container_severity(_cs("a", state="exited")) == CRIT


def test_collect_containers_watch_filter() -> None:
    docker = FakeDocker([_cs("radarr"), _cs("sonarr", state="exited"), _cs("ntfy")])
    cfg = DockerSource(enabled=True, watch=["sonarr"])
    samples, evals, containers = collect_containers(docker, cfg, AlertRule())
    # only the watched container is evaluated; all three are returned for the UI
    assert [e.key for e in evals] == ["container:sonarr"]
    assert evals[0].severity == CRIT
    assert containers is not None and len(containers) == 3
    names = {s.name for s in samples}
    assert names == {"docker.containers_up", "docker.containers_total"}
    up = next(s.value for s in samples if s.name == "docker.containers_up")
    assert up == 2.0


def test_collect_containers_empty_watch_evaluates_all() -> None:
    docker = FakeDocker([_cs("a"), _cs("b", state="exited")])
    _s, evals, _c = collect_containers(docker, DockerSource(enabled=True), AlertRule())
    assert {e.key for e in evals} == {"container:a", "container:b"}


def test_a_watched_container_that_is_gone_is_critical() -> None:
    cfg = DockerSource(enabled=True, watch=["radarr", "gone"])
    _s, evals, _c = collect_containers(FakeDocker([_cs("radarr")]), cfg, AlertRule())
    assert {e.key: e.severity for e in evals} == {"container:radarr": OK, "container:gone": CRIT}


def test_collect_containers_unreachable() -> None:
    docker = FakeDocker(None)
    samples, evals, containers = collect_containers(docker, DockerSource(enabled=True), AlertRule())
    assert samples == [] and evals == [] and containers is None


class FakeHost:
    def __init__(self, snap) -> None:
        self._snap = snap

    def snapshot(self):
        return self._snap


def testscalar_severity() -> None:
    rule = AlertRule(warn=75, crit=85)
    assert scalar_severity(50, rule) == OK
    assert scalar_severity(80, rule) == WARN
    assert scalar_severity(90, rule) == CRIT


def _snap(cpu_temp=70.0, mem_used=8, mem_total=16):
    return SystemSnapshot(
        cpu_load=20.0, cpu_temp=cpu_temp, core_count=2, mem_used=mem_used,
        mem_total=mem_total, net_up=1, net_down=2, uptime_s=100.0, cpu_model="X",
    )


def test_collect_system_samples_and_alerts() -> None:
    temp_rule = AlertRule(warn=75, crit=85)
    mem_rule = AlertRule(warn=90, crit=97)
    # mem 15/16 ≈ 94% -> warn; temp 88 -> crit
    client = FakeHost(_snap(cpu_temp=88.0, mem_used=15, mem_total=16))
    samples, evals, snap = collect_system(client, temp_rule, mem_rule)
    assert snap is not None
    names = {s.name for s in samples}
    assert {"cpu.load", "mem.pct", "mem.used", "net.up", "net.down", "cpu.temp"} <= names
    by_key = {e.key: e.severity for e in evals}
    assert by_key["cpu_temp"] == CRIT
    assert by_key["mem"] == WARN


def test_collect_system_no_temp_skips_temp_eval() -> None:
    client = FakeHost(_snap(cpu_temp=None))
    _s, evals, _out = collect_system(client, AlertRule(warn=75), AlertRule(warn=90))
    assert "cpu_temp" not in {e.key for e in evals}
    assert "mem" in {e.key for e in evals}


def test_collect_system_unreachable() -> None:
    client = FakeHost(None)
    samples, evals, snap = collect_system(client, AlertRule(), AlertRule())
    assert samples == [] and evals == [] and snap is None


class FakeScrutiny:
    def __init__(self, drives) -> None:
        self._drives = drives

    def drives(self):
        return self._drives


def test_collect_smart_health_and_temp() -> None:
    health = AlertRule(sustain_s=0)
    temp = AlertRule(warn=50, crit=60)
    drives = [
        DriveStatus(name="sda", model="Seagate", passed=True, temp=38, power_on_hours=12000),
        DriveStatus(name="nvme0n1", model="Samsung", passed=False, temp=62, power_on_hours=8000),
    ]
    samples, evals, out = collect_smart(FakeScrutiny(drives), health, temp)
    assert out is not None
    assert {"smart.temp:sda", "smart.temp:nvme0n1"} == {s.name for s in samples}
    by_key = {e.key: e.severity for e in evals}
    assert by_key["smart:sda"] == OK and by_key["smart:nvme0n1"] == CRIT  # failed drive
    assert by_key["smart_temp:sda"] == OK and by_key["smart_temp:nvme0n1"] == CRIT  # 62 >= 60


def test_collect_smart_no_temp_skips_temp_eval() -> None:
    drives = [DriveStatus(name="sdb", model="X", passed=True, temp=None, power_on_hours=None)]
    samples, evals, _out = collect_smart(FakeScrutiny(drives), AlertRule(sustain_s=0), AlertRule(warn=50))
    assert samples == []  # no temp sample
    assert {e.key for e in evals} == {"smart:sdb"}  # health only, no temp eval


def test_collect_smart_unreachable() -> None:
    samples, evals, out = collect_smart(FakeScrutiny(None), AlertRule(), AlertRule())
    assert samples == [] and evals == [] and out is None


# --- the source registry -------------------------------------------------------------------
def _mon(**kw):
    from orchestrator.config import MonitoringConfig

    return MonitoringConfig(**kw)


def _wan_deps():
    """The WAN source's two non-config dependencies, backed by an in-memory db."""
    import tempfile
    from pathlib import Path

    from mediacore.db import open_db
    from orchestrator.monitor import WanDeps
    from orchestrator.wan_usage import WanUsage

    db = open_db(Path(tempfile.mkdtemp()))
    return WanDeps(usage=WanUsage(db), get_meta=lambda _key: None)


def test_build_sources_lists_every_source_enabled_or_not() -> None:
    """A disabled source stays in the list so the UI can tell "switched off" from "never
    collected" without a second lookup."""
    from orchestrator.monitor import build_sources

    names = [s.name for s in build_sources(_mon())]
    assert names == ["disk", "docker", "system", "smart", "wan", "updates", "backups"]


def test_only_configured_sources_report_enabled() -> None:
    from orchestrator.config import (
        BackupsSource,
        DockerSource,
        RouterSource,
        SmartSource,
        SystemSource,
        UpdatesSource,
    )
    from orchestrator.monitor import build_sources

    off = {s.name: s.enabled for s in build_sources(_mon())}
    assert off == {
        "disk": True, "docker": False, "system": False, "smart": False, "wan": False,
        "updates": False, "backups": False,
    }

    on = {
        s.name: s.enabled
        for s in build_sources(
            _mon(
                docker=DockerSource(enabled=True),
                updates=UpdatesSource(enabled=True), backups=BackupsSource(enabled=True),
                system=SystemSource(enabled=True),
                smart=SmartSource(enabled=True),
                router=RouterSource(enabled=True, password="pw"),
            ),
            wan=_wan_deps(),
        )
    }
    assert all(on.values())


def test_the_wan_source_stays_off_without_its_dependencies() -> None:
    """It writes a durable record and reads a durable pause flag; with neither wired up there is
    nowhere to put a poll, so it must not claim to be enabled."""
    from orchestrator.config import RouterSource
    from orchestrator.monitor import build_sources

    mon = _mon(router=RouterSource(enabled=True, password="pw"))
    assert {s.name: s.enabled for s in build_sources(mon)}["wan"] is False


def test_the_wan_source_stays_off_without_a_password() -> None:
    """An enabled-but-unconfigured router would otherwise log an auth failure every interval."""
    from orchestrator.config import RouterSource
    from orchestrator.monitor import build_sources

    mon = _mon(router=RouterSource(enabled=True))
    assert {s.name: s.enabled for s in build_sources(mon, wan=_wan_deps())}["wan"] is False


def test_each_source_reports_its_own_interval() -> None:
    from orchestrator.config import SmartSource
    from orchestrator.monitor import build_sources

    by_name = {s.name: s for s in build_sources(_mon(disk_interval_s=11, smart=SmartSource(interval_s=999)))}
    assert by_name["disk"].interval_s == 11
    assert by_name["smart"].interval_s == 999


class _FakeSource:
    """A source that reports whatever it is handed, and counts its collections."""

    name = "fake"
    silent = False

    def __init__(self, data, *, interval_s: int = 0):
        self._data = data
        self._interval = interval_s
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return True

    @property
    def interval_s(self) -> int:
        return self._interval

    def collect(self):
        self.calls += 1
        return [], [], self._data


def test_the_worker_records_a_snapshot_and_its_reachability(tmp_path) -> None:
    """``data is None`` means the service is unreachable, and must be recorded as such — leaving
    the last good numbers on screen would show them as if they were live."""
    from conftest import build_test_services
    from orchestrator.config import OrchestratorConfig
    from orchestrator.worker import Worker

    services = build_test_services(tmp_path, OrchestratorConfig())
    worker = Worker(services)

    good = _FakeSource(["a", "b"])
    worker._collect(good)
    assert services.snapshot("fake").ok is True
    assert services.snapshot("fake").rows == ["a", "b"]

    worker._collect(_FakeSource(None))
    assert services.snapshot("fake").ok is False
    assert services.snapshot("fake").rows == []

    # a source nobody has collected yet is neither ok nor failed
    assert services.snapshot("never-heard-of-it").ok is None


def test_a_source_is_only_collected_once_per_interval(tmp_path) -> None:
    """One generic gate replaced four hand-rolled _last_* timers."""
    from conftest import build_test_services
    from orchestrator.config import OrchestratorConfig
    from orchestrator.worker import Worker

    services = build_test_services(tmp_path, OrchestratorConfig())
    src = _FakeSource(["x"], interval_s=3600)
    services.sources = [src]

    worker = Worker(services)
    worker._maybe_collect()
    worker._maybe_collect()
    worker._maybe_collect()
    assert src.calls == 1  # the first tick collects; the rest are inside the interval


def test_a_disabled_source_is_never_collected(tmp_path) -> None:
    from conftest import build_test_services
    from orchestrator.config import OrchestratorConfig
    from orchestrator.worker import Worker

    class Off(_FakeSource):
        @property
        def enabled(self) -> bool:
            return False

    services = build_test_services(tmp_path, OrchestratorConfig())
    src = Off(["x"])
    services.sources = [src]
    Worker(services)._maybe_collect()
    assert src.calls == 0


def test_a_drive_alert_follows_the_drive_not_its_name(tmp_path) -> None:
    """nvme0 and nvme1 can swap at a reboot. The alert has to stay with the failing drive."""
    from mediacore.db import open_db
    from orchestrator.alerts import AlertEngine

    rule, temp = AlertRule(sustain_s=0, clear_s=0), AlertRule(enabled=False)
    engine = AlertEngine(open_db(tmp_path))

    class Ch:
        def __init__(self):
            self.sent = []

        def send(self, e):
            self.sent.append((e.label, e.kind))
            return True

    ch = Ch()

    def poll(*drives):
        ch.sent.clear()
        engine.evaluate(collect_smart(FakeScrutiny(list(drives)), rule, temp)[1], [ch])
        return ch.sent

    def drive(name, wwn, ok):
        return DriveStatus(name=name, model=wwn, passed=ok, temp=None, power_on_hours=None, wwn=wwn)

    # what an older version stored, under the name
    poll(DriveStatus(name="nvme0", model="A", passed=False, temp=None, power_on_hours=None))
    # the same alert carries over: not announced again, and not left behind
    assert poll(drive("nvme0", "A", False), drive("nvme1", "B", True)) == []
    assert [a.key for a in engine.active()] == ["smart:A"]
    # names swap: still the same drive failing, so nothing new to say
    assert poll(drive("nvme1", "A", False), drive("nvme0", "B", True)) == []
    assert [a.key for a in engine.active()] == ["smart:A"]
    assert poll(drive("nvme1", "A", True), drive("nvme0", "B", True)) == [("nvme1 SMART", "recovery")]
    assert engine.active() == []


def test_updates_need_the_docker_source_too_and_retry_sooner_after_a_failure(monkeypatch) -> None:
    from mediacore.docker_status import ImageStatus
    from orchestrator.config import UpdatesSource
    from orchestrator.monitor import UpdateMonitor

    on = UpdatesSource(enabled=True)
    assert UpdateMonitor(_mon(updates=on)).enabled is False
    src = UpdateMonitor(_mon(updates=on, docker=DockerSource(enabled=True)))
    assert src.enabled is True and src.interval_s == 21600

    row = ImageStatus("a", "a:latest", "sha256:1", "stack", None)
    for unreachable in (None, [row]):  # no socket, or no registry answered
        monkeypatch.setattr(src.client, "image_updates", lambda r=unreachable: r)
        assert src.collect()[2] is None and src.interval_s == 900
    row.update = False
    monkeypatch.setattr(src.client, "image_updates", lambda: [row])
    assert src.collect()[2] == [row] and src.interval_s == 21600


def test_last_due_is_the_latest_past_slot() -> None:
    import datetime as dt

    from orchestrator.monitor.updates import last_due

    sat = dt.datetime(2026, 1, 3, 10)  # a Saturday
    assert last_due(sat, "saturday", 10) == sat
    assert last_due(sat - dt.timedelta(minutes=1), "saturday", 10) == sat - dt.timedelta(days=7)
    assert last_due(sat + dt.timedelta(days=6), "saturday", 10) == sat
