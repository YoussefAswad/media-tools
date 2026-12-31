from __future__ import annotations

import datetime as _dt
import time
import types

from conftest import FakeNotifier, build_test_services, mk, probe_of, radarr_config
from orchestrator.dispatch import Dispatcher
from orchestrator.metrics import Sample
from orchestrator.queue import QUEUED
from orchestrator.runner import PruneResult
from orchestrator.worker import Worker


def test_worker_healthy_logic(tmp_path):
    services = build_test_services(tmp_path)
    w = Worker(services, healthy_after_s=30)
    # thread never started -> not alive -> not healthy
    assert w.healthy() is False
    w.is_alive = lambda: True  # type: ignore[method-assign]
    w._busy = False
    w.last_beat = time.monotonic()
    assert w.healthy() is True
    w.last_beat = time.monotonic() - 1000  # stale beat while idle -> unhealthy
    assert w.healthy() is False
    w._busy = True  # but a long in-flight job keeps it healthy
    assert w.healthy() is True


def _wan(services, host: str, total: int) -> None:
    """Record ``total`` bytes against a device: two polls, so the engine has a real difference."""
    from mediacore.router import DeviceStats

    mac = f"AA:{abs(hash(host)) % 256:02X}"
    base = services.wan.by_device()
    seen = sum(d.rx for d in base if d.host == host)
    services.wan.apply(
        [DeviceStats(mac=mac, host=host, kind="wired", rx=seen, tx=0, curr_rx=0, curr_tx=0)],
        link_max_bytes_s=10**12,
    )
    services.wan.apply(
        [DeviceStats(mac=mac, host=host, kind="wired", rx=seen + total, tx=0, curr_rx=0,
                     curr_tx=0)],
        link_max_bytes_s=10**12,
    )


def test_quota_alert_fires_once_per_threshold(tmp_path):
    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    services.quota_periods.add(start_date="2020-01-01", limit_bytes=1000)
    _wan(services, "server", 900)
    w = Worker(services)

    w._check_quota()  # 90% -> crosses 85
    assert len(services.notifier.sent) == 1
    w._check_quota()  # still 90% -> no new alert
    assert len(services.notifier.sent) == 1

    _wan(services, "server", 300)
    w._check_quota()  # 120% -> crosses 100
    assert len(services.notifier.sent) == 2
    assert services.quota_periods.latest().alerted_pct == 100


def test_the_quota_alert_measures_the_link_not_the_ledger(tmp_path):
    """The regression this rewrite exists for.

    Reading ``ledger.totals()`` counted what the pipeline downloaded and nothing else. Over one
    real period that was 409.05 GB against 505.36 GB actually consumed, so a household already
    over its 500 GB plan would have been told it was at 81%. A ledger row on its own must now
    raise nothing at all — it is a record of a download, not a measurement of the link.
    """
    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    services.quota_periods.add(start_date="2020-01-01", limit_bytes=1000)
    services.ledger.add_manual(
        name="dl", kind="movie", downloaded_bytes=5000, uploaded_bytes=0,
        completed_at="2020-06-01T00:00:00+00:00",
    )
    Worker(services)._check_quota()
    assert services.notifier.sent == []


def test_a_quota_with_an_allocation_alerts_on_its_own(tmp_path):
    from orchestrator.config import OrchestratorConfig

    cfg = OrchestratorConfig()
    cfg.quotas.people = {"zoe": {}}          # type: ignore[assignment]
    cfg.quotas.quotas = {"zoe": {"allocation": "1000"}}   # type: ignore[assignment]
    cfg.quotas.devices = {"PC-200": "zoe"}
    services = build_test_services(tmp_path, cfg)
    services.notifier = FakeNotifier()
    services.quota_periods.add(start_date="2020-01-01", limit_bytes=0)  # no plan limit
    _wan(services, "PC-200", 900)

    w = Worker(services)
    w._check_quota()
    assert [m.title for m in services.notifier.sent] == ["Zoe quota 90% used"]
    w._check_quota()  # once per threshold per period, per quota
    assert len(services.notifier.sent) == 1
    assert services.quota_periods.alerted_quotas(1) == {"zoe": 85}


def test_a_quota_with_no_allocation_never_alerts(tmp_path):
    """It is tracked, not bounded; inventing a threshold would page about an undecided pot."""
    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    services.quota_periods.add(start_date="2020-01-01", limit_bytes=0)
    _wan(services, "Android-TV-Box", 10**12)
    Worker(services)._check_quota()
    assert services.notifier.sent == []


def _reconcile_day(services, *, recorded: int, sampled: int, samples: int = 1_440) -> None:
    """Yesterday relative to _NOW: ``recorded`` in wan_usage, ``sampled`` spread over samples."""
    from orchestrator.metrics import Sample

    services.db.execute(
        "INSERT INTO wan_usage (day, mac, host, kind, rx, tx) VALUES (?,?,?,?,?,?)",
        ("2026-09-13", "98:59", "lola", "2.4g", recorded, 0),
    )
    per = sampled / 60 / samples
    services.metrics.record_many([
        Sample("wan.rx", per, ts=f"2026-09-13T{i // 60:02d}:{i % 60:02d}:00+00:00")
        for i in range(samples)
    ])


_NOW = _dt.datetime(2026, 9, 14, 1, 0, tzinfo=_dt.UTC)


def _router_on(tmp_path):
    from orchestrator.config import OrchestratorConfig

    cfg = OrchestratorConfig()
    cfg.monitoring.router.enabled = True
    services = build_test_services(tmp_path, cfg)
    services.notifier = FakeNotifier()
    return services


def test_a_poisoned_wan_day_is_reported_once(tmp_path):
    services = _router_on(tmp_path)
    _reconcile_day(services, recorded=355_600_000_000, sampled=42_950_000_000)
    w = Worker(services)
    w._check_wan_reconcile(now=_NOW)
    assert [m.title for m in services.notifier.sent] == [
        "WAN usage for 2026-09-13 looks over-counted"
    ]
    assert "lola" in services.notifier.sent[0].body
    w._check_wan_reconcile(now=_NOW)  # once per day
    assert len(services.notifier.sent) == 1


def test_a_clean_wan_day_is_quiet(tmp_path):
    services = _router_on(tmp_path)
    _reconcile_day(services, recorded=31_660_000_000, sampled=31_600_000_000)
    Worker(services)._check_wan_reconcile(now=_NOW)
    assert services.notifier.sent == []
    assert services.queue.get_meta("wan_reconciled_day") == "2026-09-13"


def test_no_reconciliation_without_the_router_source(tmp_path):
    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    _reconcile_day(services, recorded=355_600_000_000, sampled=42_950_000_000)
    Worker(services)._check_wan_reconcile(now=_NOW)
    assert services.notifier.sent == []


def _dirty(path: str):
    return probe_of(
        mk(0, "video", codec_name="hevc"),
        mk(1, "audio", codec_name="opus", channels=6),
        mk(2, "subtitle", codec_name="hdmv_pgs_subtitle", language="fre"),
        path=path,
    )


def test_low_space_defers_without_consuming_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mediacore.arr.client.RadarrClient.rescan_and_wait", lambda self, i, **k: None
    )
    # pretend the filesystem is full so the prune precheck defers the job
    monkeypatch.setattr(
        "orchestrator.steps.prune.shutil.disk_usage",
        lambda p: types.SimpleNamespace(total=100, used=100, free=0),
    )
    services = build_test_services(tmp_path, radarr_config(enable_seasonal_shift=False))
    services.notifier = FakeNotifier()
    f = tmp_path / "movie.mkv"
    f.write_bytes(b"x" * 10)
    payload = {
        "app": "radarr",
        "payload": {
            "eventType": "Download",
            "movie": {"id": 5, "title": "Mov", "year": 2021},
            "movieFile": {"path": str(f)},
        },
    }
    disp = Dispatcher(services, probe_fn=_dirty, prune_runner=lambda a, **k: PruneResult(0, "", ""))
    w = Worker(services, dispatcher=disp)

    jid = services.queue.enqueue("arr_event", payload, label="Mov")
    job = services.queue.claim_next()  # attempts -> 1
    assert job is not None

    for _ in range(3):  # repeated low-space runs must never dead-letter
        w._process_one(job.id, job.payload, job.label)
        j = services.queue.get(jid)
        assert j.status == QUEUED and j.attempts == 0  # deferred, attempt given back

    assert services.queue.claim_next() is None  # still deferred (not_before in the future)
    assert any("low disk space" in (m.title.lower()) for m in services.notifier.sent)


def test_a_midday_renewal_does_not_alert_on_the_morning_before_it(tmp_path):
    """Usage from before the renewal belongs to the old period. The tab knew; the alert did not,
    and announced 90% used to a household that had used nothing yet."""
    import datetime as dt

    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    _wan(services, "server", 900)
    today = dt.datetime.now(dt.UTC).date().isoformat()
    pid = services.quota_periods.add(start_date=today, start_time="00:01", limit_bytes=1000)
    assert services.capture_period_split(pid)

    Worker(services)._check_quota()
    assert services.notifier.sent == []
    assert services.period_usage(services.quota_periods.latest()).household == 0

    _wan(services, "server", 900)
    Worker(services)._check_quota()
    assert len(services.notifier.sent) == 1


class _Source:
    name = "fake"
    enabled = True
    interval_s = 0

    def __init__(self):
        self.calls = 0
        self.broken = False

    def collect(self):
        self.calls += 1
        if self.broken:
            raise RuntimeError("no")
        return [], [], ["fine"]


def _until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


def test_monitoring_carries_on_while_a_job_runs(tmp_path):
    """A prune can take hours. Readings and alerts used to stop for all of it, with the last
    numbers still on screen as if they were current."""
    import threading

    services = build_test_services(tmp_path)
    source = _Source()
    services.sources = [source]
    started, release = threading.Event(), threading.Event()

    class Slow:
        def dispatch(self, *a, **kw):
            started.set()
            release.wait(10)

    w = Worker(services, Slow(), poll_interval=0.01)
    jid = services.queue.enqueue("arr_event", {})
    w.start()
    try:
        assert started.wait(5)
        seen = source.calls
        assert _until(lambda: source.calls > seen + 2)
        assert services.queue.get(jid).status == "processing"
    finally:
        release.set()
        w.stop()
        w.join(5)
    assert not w.is_alive()
    stopped = source.calls
    time.sleep(0.1)
    assert source.calls <= stopped + 1  # and it ends with the worker


def test_a_source_that_breaks_is_shown_as_unreachable(tmp_path):
    services = build_test_services(tmp_path)
    source = _Source()
    services.sources = [source]
    w = Worker(services)
    w._maybe_collect()
    assert services.snapshot("fake").ok is True
    source.broken = True
    w._maybe_collect()
    assert services.snapshot("fake").ok is False and services.snapshot("fake").data is None


def test_saved_pipeline_steps_apply_to_the_next_job(tmp_path):
    services = build_test_services(tmp_path)
    services.config.pipeline.steps = ["ledger", "prune"]
    d = Dispatcher(services)
    names = lambda: [s.name for s in d.pipeline.steps]  # noqa: E731
    assert names() == ["ledger", "prune"]
    services.config = services.config.model_copy(deep=True)  # what a save does
    services.config.pipeline.steps = ["ledger"]
    assert names() == ["ledger"]
    # an explicit list is still an explicit list
    from orchestrator.steps import build_pipeline

    fixed = Dispatcher(services, steps=build_pipeline(["prune"]))
    assert [s.name for s in fixed.pipeline.steps] == ["prune"]


def test_weekly_update_message_is_sent_once_and_survives_ntfy_being_down(tmp_path):
    from mediacore.docker_status import ImageStatus
    from orchestrator.monitor import SourceSnapshot

    services = build_test_services(tmp_path)
    services.notifier = FakeNotifier()
    services.sources = [types.SimpleNamespace(name="updates", enabled=True)]
    w = Worker(services)
    now = _dt.datetime(2026, 1, 3, 12)  # a Saturday, after 10:00

    w._check_updates(now)  # nothing checked yet: say nothing, and stay due
    assert services.notifier.sent == []

    def image(name, project, update):
        return ImageStatus(name, f"{name}:latest", f"sha256:{name}", project, update)

    rows = [image("web", "stack", True), image("db", "photos", True), image("ok", "stack", False),
            image("odd", "stack", None)]
    services.snapshots["updates"] = SourceSnapshot(data=rows, ok=True)
    send, services.notifier.send = services.notifier.send, lambda msg: False
    w._check_updates(now)  # ntfy down
    services.notifier.send = send
    w._check_updates(now)
    w._check_updates(now + _dt.timedelta(days=6))  # still the same week
    assert len(services.notifier.sent) == 1
    msg = services.notifier.sent[0]
    assert msg.title == "2 updates available"
    assert msg.body == "**stack**: web\n\n**photos**: db\n\nCould not check: odd"

    w._check_updates(now + _dt.timedelta(days=7))
    assert len(services.notifier.sent) == 2
    for r in rows:
        r.update = False
    w._check_updates(now + _dt.timedelta(days=14))  # nothing to install, nothing to say
    assert len(services.notifier.sent) == 2


def test_vacuum_only_when_much_of_the_file_is_free(tmp_path) -> None:
    services = build_test_services(tmp_path)
    worker = Worker(services)
    db = services.db
    pages = lambda: db.execute("PRAGMA page_count").fetchone()[0]  # noqa: E731
    services.metrics.record_many([Sample(f"d{n}", 1.0) for n in range(20000)])
    db.execute("DELETE FROM metrics WHERE id % 50 = 0")
    before = pages()
    worker._maybe_vacuum()
    assert pages() == before
    db.execute("DELETE FROM metrics")
    db.commit()
    worker._maybe_vacuum()
    assert pages() < before / 2
    wal = tmp_path / "state" / "orchestrator.db-wal"
    assert not wal.exists() or wal.stat().st_size == 0


def test_a_quota_alert_ntfy_could_not_deliver_is_sent_later(tmp_path):
    from orchestrator.config import OrchestratorConfig

    cfg = OrchestratorConfig()
    cfg.quotas.people = {"zoe": {}}  # type: ignore[assignment]
    cfg.quotas.quotas = {"zoe": {"allocation": "1000"}}  # type: ignore[assignment]
    cfg.quotas.devices = {"PC-200": "zoe"}
    services = build_test_services(tmp_path, cfg)
    services.quota_periods.add(start_date="2020-01-01", limit_bytes=1000)
    _wan(services, "PC-200", 900)
    services.notifier = types.SimpleNamespace(send=lambda msg: False)
    w = Worker(services)
    w._check_quota()
    assert services.quota_periods.latest().alerted_pct == 0
    assert services.quota_periods.alerted_quotas(1) == {}
    services.notifier = FakeNotifier()
    w._check_quota()
    assert sorted(services.notifier.titles) == ["Household quota 90% used", "Zoe quota 90% used"]


def test_a_failing_maintenance_step_is_logged_and_does_not_stop_the_rest(tmp_path, caplog):
    services = build_test_services(tmp_path)
    w = Worker(services)
    ran = []

    def _prune_retention():
        raise RuntimeError("disk I/O error")

    w._prune_retention = _prune_retention  # type: ignore[method-assign]
    w._check_quota = lambda: ran.append("quota")  # type: ignore[method-assign]
    w._maybe_maintain()
    assert ran == ["quota"]
    assert "_prune_retention failed: disk I/O error" in caplog.text


def test_the_weekly_library_scan_is_queued_once_a_week(tmp_path):
    from orchestrator.dispatch import LIBRARY_SCAN

    services = build_test_services(tmp_path)
    w = Worker(services)
    now = _dt.datetime(2026, 1, 3, 12)  # a Saturday

    def scans():
        return [j for j in services.queue.list() if j.kind == LIBRARY_SCAN]

    w._schedule_scan(now)
    assert scans() == []  # off unless a day is set
    services.config.library.scan_weekday = "saturday"
    w._schedule_scan(now)
    w._schedule_scan(now + _dt.timedelta(days=6))
    assert len(scans()) == 1
    w._schedule_scan(now + _dt.timedelta(days=7))
    assert len(scans()) == 1  # last week's is still waiting
    services.queue.mark_done(scans()[0].id)
    w._schedule_scan(now + _dt.timedelta(days=14))
    assert len(scans()) == 2
