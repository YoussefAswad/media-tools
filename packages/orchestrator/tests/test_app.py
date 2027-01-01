from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


class DummyWorker:
    def __init__(self, *a, **k) -> None:
        pass

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def is_alive(self) -> bool:
        return True

    def healthy(self) -> bool:
        return True


def _write_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"""
audit:
  state_dir: {tmp_path / "state"}
arr:
  radarr:
    base_url: http://radarr:7878
    api_key: k
ntfy:
  status_granularity: "off"
webhook_secret: topsecret
enable_seasonal_shift: false
enable_quality_check: false
enable_prune: false
monitoring:
  disks:
    - {{ path: {tmp_path}, label: TMP }}
"""
    )
    return cfg


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_CONFIG", str(_write_config(tmp_path)))
    import orchestrator.app as appmod

    monkeypatch.setattr(appmod, "Worker", DummyWorker)
    with TestClient(appmod.app) as c:
        yield c


def test_healthz(client) -> None:
    assert client.get("/healthz").json() == {"status": "ok", "worker_alive": True}


def test_readyz_ok(client) -> None:
    r = client.get("/readyz")
    assert r.status_code == 200 and r.json()["status"] == "ready"


def test_webhook_test_event(client) -> None:
    r = client.post(
        "/arr/radarr",
        json={"eventType": "Test"},
        headers={"X-Webhook-Token": "topsecret"},
    )
    assert r.status_code == 200 and r.json()["test"] is True


def test_webhook_bad_secret(client) -> None:
    r = client.post("/arr/radarr", json={"eventType": "Test"}, headers={"X-Webhook-Token": "nope"})
    assert r.status_code == 401


def test_monitoring_page(client) -> None:
    r = client.get("/monitoring")
    assert r.status_code == 200
    assert 'data-src="/ui/mon-alerts"' in r.text


def test_mon_partials_render(client) -> None:
    disks = client.get("/ui/mon-disks")
    assert disks.status_code == 200 and "TMP" in disks.text
    alerts = client.get("/ui/mon-alerts")
    assert alerts.status_code == 200 and "Nothing wrong right now" in alerts.text
    containers = client.get("/ui/mon-containers")
    # docker monitoring is off in the test config → the partial shows the enable hint
    assert containers.status_code == 200 and "monitoring.docker" in containers.text
    system = client.get("/ui/mon-system")
    # system monitoring is off in the test config → the partial shows the enable hint
    assert system.status_code == 200 and "monitoring.system" in system.text
    smart = client.get("/ui/mon-smart")
    # SMART monitoring is off in the test config → the partial shows the enable hint
    assert smart.status_code == 200 and "monitoring.smart" in smart.text
    events = client.get("/ui/mon-events")
    assert events.status_code == 200 and "No alerts so far" in events.text


def test_backups_card(client, tmp_path) -> None:
    from orchestrator.config import BackupsSource
    from orchestrator.monitor import BackupMonitor, SourceSnapshot

    assert "monitoring.backups" in client.get("/ui/mon-backups").text  # off: how to enable it

    services = client.app.state.services
    report = tmp_path / "nightly.jsonl"
    mon = services.config.monitoring.model_copy(
        update={"backups": BackupsSource(enabled=True, report=report)})
    services.sources = [BackupMonitor(mon)]

    def show(*lines: str) -> str:
        report.write_text("\n".join(lines))
        data = services.sources[0].collect()[2]
        services.snapshots["backups"] = SourceSnapshot(data=data, ok=data is not None)
        return client.get("/ui/mon-backups").text

    line = ('{"at": "2026-01-0%d", "name": "photos", "local": "2026-01-01T03:00:00+02:00",'
            ' "offsite": "", "uploaded": %d, "folders": {"/data/<b>holiday": 1}}')
    one = show(line % (3, 5_000_000))
    assert "Photos" in one and "Too old" in one and "Off-site" not in one
    assert "&lt;b&gt;holiday" in one and "<b>holiday" not in one
    assert 'class="days"' not in one  # one night is no chart
    assert 'class="days"' in show(line % (1, 0), line % (3, 5_000_000))
    assert "photos too old" in client.get("/ui/ov-server").text
    assert "cannot be read" in show("")


def test_webhook_download_enqueues(client) -> None:
    r = client.post(
        "/arr/radarr",
        json={
            "eventType": "Download",
            "movie": {"id": 5, "title": "Mov", "year": 2021},
            "movieFile": {"path": "/data/movies/Mov/f.mkv"},
        },
        headers={"X-Webhook-Token": "topsecret"},
    )
    assert r.status_code == 200 and r.json()["status"] == "queued"
    # job shows up in the active panel, searchable and app-filterable
    active = client.get("/ui/active")
    assert "Mov (2021)" in active.text
    assert "Mov (2021)" in client.get("/ui/active", params={"q": "Mov"}).text
    assert "Mov (2021)" not in client.get("/ui/active", params={"q": "zzz"}).text
    assert "Mov (2021)" in client.get("/ui/active", params={"app": "radarr"}).text
    assert "Mov (2021)" not in client.get("/ui/active", params={"app": "sonarr"}).text


def test_clear_dead(client) -> None:
    # clear-dead redirects and succeeds even with nothing to clear
    r = client.post("/jobs/clear-dead", follow_redirects=False)
    assert r.status_code == 303


def test_worker_pause_resume_flow(client) -> None:
    panel = client.get("/ui/worker")
    assert panel.status_code == 200 and "Idle" in panel.text and "Pause" in panel.text
    assert client.post("/worker/pause", follow_redirects=False).status_code == 303
    paused = client.get("/ui/worker").text
    assert "Paused" in paused and "finishing" not in paused and "Resume" in paused
    # resume restores running
    assert client.post("/worker/resume", follow_redirects=False).status_code == 303
    assert "Idle" in client.get("/ui/worker").text


def test_retry_dead_redirects_to_jobs(client) -> None:
    r = client.post("/jobs/retry-dead", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/jobs"


def test_job_actions_redirect_to_jobs(client) -> None:
    # worker + rerun actions land back on the Jobs tab, not the overview
    for path in ("/worker/pause", "/worker/resume", "/jobs/clear-dead"):
        r = client.post(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/jobs"


def test_overview_dashboard(client) -> None:
    r = client.get("/")
    assert r.status_code == 200
    for src in ("ov-state", "ov-attention", "ov-now", "ov-internet", "ov-recent", "ov-server"):
        assert f'data-src="/ui/{src}"' in r.text
        assert client.get(f"/ui/{src}").status_code == 200


def test_jobs_page(client) -> None:
    r = client.get("/jobs")
    assert r.status_code == 200
    # the job queue moved here: search box + active/failed panels
    assert 'id="search"' in r.text and "/ui/active" in r.text and "/ui/failed" in r.text


def test_config_page(client) -> None:
    cfg = client.get("/config")
    assert cfg.status_code == 200 and "Settings file" in cfg.text


def test_config_save_invalid_rejected(client) -> None:
    r = client.post("/config", data={"raw": "server: {port: not-an-int}"})
    assert r.status_code == 400


def test_config_save_valid_reloads(client, tmp_path) -> None:
    good = "audit:\n  state_dir: %s\nenable_prune: false\n" % (tmp_path / "state")
    r = client.post("/config", data={"raw": good})
    assert r.status_code == 200 and "Saved" in r.text


def test_downloads_manual_add_edit_delete(client) -> None:
    # page renders
    assert client.get("/downloads").status_code == 200
    # add a manual game entry
    r = client.post("/downloads/add", data={
        "name": "Elden Ring", "kind": "game", "downloaded": "50 GB", "uploaded": "2 GB",
        "size": "50 GB", "completed_at": "2026-08-20", "notes": "steam",
    }, follow_redirects=False)
    assert r.status_code == 303
    # shows in the ledger table (all range) flagged as added by hand
    body = client.get("/ui/ledger", params={"range": "all"}).text
    assert "Elden Ring" in body and "added by hand" in body
    # filter by type
    assert "Elden Ring" in client.get("/ui/ledger", params={"range": "all", "type": "game"}).text
    assert "Elden Ring" not in client.get("/ui/ledger", params={"range": "all", "type": "movie"}).text
    # find the row id via the services ledger and edit + delete it
    services = client.app.state.services
    rid = services.ledger.list()[0].id
    assert client.post(f"/downloads/{rid}/edit", data={
        "name": "Elden Ring GOTY", "kind": "game", "downloaded": "60 GB", "uploaded": "0",
        "completed_at": "2026-08-20", "notes": "",
    }, follow_redirects=False).status_code == 303
    assert services.ledger.get(rid).name == "Elden Ring GOTY"
    assert client.post(f"/downloads/{rid}/delete", follow_redirects=False).status_code == 303
    assert services.ledger.get(rid) is None


def test_downloads_unit_toggle(client) -> None:
    services = client.app.state.services
    services.ledger.add_manual(name="Big", kind="movie", downloaded_bytes=5 * 1024**3,
                               uploaded_bytes=1024**3, completed_at="2026-08-20")
    services.quota_periods.add(start_date="2026-08-01", limit_bytes=100 * 10**9, note="q")

    # default = the unit the plan is written in
    for ep in ("/ui/ledger", "/ui/net-total"):
        body = client.get(ep, params={"range": "all"}).text
        assert "GB" in body and "GiB" not in body, ep
    # units=iec = GiB suffix
    for ep in ("/ui/ledger", "/ui/net-total"):
        body = client.get(ep, params={"range": "all", "units": "iec"}).text
        assert "GiB" in body, ep


def test_downloads_custom_date_range(client) -> None:
    services = client.app.state.services
    services.ledger.add_manual(name="JanDL", kind="movie", downloaded_bytes=100,
                               uploaded_bytes=0, completed_at="2026-01-15T00:00:00+00:00")
    services.ledger.add_manual(name="MarDL", kind="movie", downloaded_bytes=200,
                               uploaded_bytes=0, completed_at="2026-03-15T00:00:00+00:00")
    # custom window catches only January
    jan = client.get("/ui/ledger", params={"start": "2026-01-01", "end": "2026-01-31"}).text
    assert "JanDL" in jan and "MarDL" not in jan
    # explicit dates override a preset range key
    both = client.get("/ui/ledger", params={"range": "7d", "start": "2026-01-01", "end": "2026-12-31"}).text
    assert "JanDL" in both and "MarDL" in both
    # a lone start is open-ended, and nonsense falls back to the preset
    since = client.get("/ui/ledger", params={"start": "2026-02-01"}).text
    assert "JanDL" not in since and "MarDL" in since
    assert "JanDL" in client.get("/ui/ledger", params={"range": "all", "start": "nope"}).text


def test_picked_dates_are_the_viewers_own_days(client) -> None:
    """23:30 UTC on the 14th is already the 15th in Cairo."""
    client.app.state.services.ledger.add_manual(
        name="LateDL", kind="movie", downloaded_bytes=100, uploaded_bytes=0,
        completed_at="2026-01-14T23:30:00+00:00")
    client.cookies.set("tz", "Africa/Cairo")
    on = lambda day: client.get("/ui/ledger", params={"start": day, "end": day}).text  # noqa: E731
    assert "LateDL" in on("2026-01-15") and "15 Jan" in on("2026-01-15")
    assert "LateDL" not in on("2026-01-14")


def test_saving_a_download_unchanged_changes_nothing(client) -> None:
    """The form shows sizes rounded and the time to the minute, in the viewer's zone."""
    import html
    import re

    ledger = client.app.state.services.ledger
    before = {"downloaded_bytes": 5_123_456_789, "uploaded_bytes": 987_654, "size_bytes": 42}
    rid = ledger.add_manual(name="X", kind="movie", completed_at="2026-01-14T23:30:17+00:00", **before)
    client.cookies.set("tz", "Africa/Cairo")
    form = client.get("/ui/ledger", params={"range": "all"}).text.split(f"/downloads/{rid}/edit")[1]
    fields = {k: html.unescape(v) for k, v in
              re.findall(r'name="(\w+)"[^>]*? value="([^"]*)"', form.split("</form>")[0])}
    assert fields["completed_at"] == "2026-01-15T01:30" and fields["tz"] == "Africa/Cairo"
    client.post(f"/downloads/{rid}/edit", data={**fields, "kind": "movie"})
    row = ledger.get(rid)
    assert {k: getattr(row, k) for k in before} == before
    assert row.completed_at == "2026-01-14T23:30:17+00:00"
    client.post(f"/downloads/{rid}/edit", data={**fields, "completed_at": "2026-01-15T00:10"})
    assert ledger.get(rid).completed_at == "2026-01-14T22:10:00+00:00"


def test_a_period_scopes_the_ledger_and_the_plan(client) -> None:
    services = client.app.state.services
    services.ledger.add_manual(name="before", kind="movie", downloaded_bytes=10, uploaded_bytes=0,
                               completed_at="2026-07-01T00:00:00+00:00")
    services.ledger.add_manual(name="after", kind="game", downloaded_bytes=300, uploaded_bytes=100,
                               completed_at="2026-08-10T00:00:00+00:00")
    r = client.post("/quota-periods/add", data={"start_date": "2026-08-01", "limit": "1000", "note": "Aug"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/internet"
    assert "Aug" in client.get("/ui/net-periods").text
    assert 'data-range="period" class="chip active"' in client.get("/downloads").text
    led = client.get("/ui/ledger").text
    assert "after" in led and "before" not in led
    # limit 1000 - used 400 (300+100) = 600 left
    assert "600 B <small>left" in client.get("/ui/net-total").text


def test_over_the_plan_and_no_plan(client) -> None:
    services = client.app.state.services
    services.ledger.add_manual(name="big", kind="movie", downloaded_bytes=2000, uploaded_bytes=0,
                               completed_at="2026-08-10T00:00:00+00:00")
    assert "Add your plan size" in client.get("/ui/net-total").text
    period = services.quota_periods.add(start_date="2026-08-01", limit_bytes=1000, note="q")
    for panel in ("/ui/net-total", "/ui/ov-internet"):
        assert "1 KB <small>over the plan" in client.get(panel).text
    assert "over the internet plan" in client.get("/ui/ov-attention").text
    services.quota_periods.delete(period)
    services.quota_periods.add(start_date="2026-08-05", limit_bytes=0, note="nolimit")
    assert "Add your plan size" in client.get("/ui/net-total").text


# --- library tab -------------------------------------------------------------------------
def _index_row(
    services,
    path: str,
    *,
    needs_work: int = 1,
    app: str = "radarr",
    delta_bytes: int = 0,
    delta_known: int = 1,
):
    from orchestrator.library import LibraryRow

    services.library.upsert(
        LibraryRow(
            path=path,
            app=app,
            root="/lib",
            name=Path(path).name,
            size_bytes=1000,
            mtime=1.0,
            needs_work=needs_work,
            reasons="subs" if needs_work else "",
            summary="dropped 1 foreign sub(s) [fre]" if needs_work else "nothing to do",
            drop_subs=needs_work,
            delta_bytes=delta_bytes,
            delta_known=delta_known,
            scanned_at="2026-01-01T00:00:00.000000+00:00",
        )
    )


def test_library_page_and_partials_render(client) -> None:
    services = client.app.state.services
    _index_row(services, "/lib/a.mkv")

    page = client.get("/library")
    assert page.status_code == 200
    assert "Scan the library" in page.text

    table = client.get("/ui/library", params={"status": "needs"})
    assert table.status_code == 200
    assert "a.mkv" in table.text

    summary = client.get("/ui/library-summary")
    assert summary.status_code == 200
    assert "1 of 1 files could be cleaned up" in summary.text


def test_library_scan_queues_one_job_at_a_time(client) -> None:
    from orchestrator.dispatch import LIBRARY_SCAN

    services = client.app.state.services
    client.post("/library/scan", data={"root": "", "full": ""}, follow_redirects=False)
    client.post("/library/scan", data={"root": "", "full": ""}, follow_redirects=False)
    scans = [j for j in services.queue.list(limit=50) if j.kind == LIBRARY_SCAN]
    assert len(scans) == 1
    assert scans[0].payload == {"root": None, "full": False}


def test_library_enqueue_ignores_paths_that_are_not_indexed(client) -> None:
    services = client.app.state.services
    _index_row(services, "/lib/a.mkv")

    resp = client.post(
        "/library/enqueue",
        data={"paths": ["/lib/a.mkv", "/etc/passwd"]},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    labels = [j.label for j in services.queue.list(limit=50)]
    assert labels == ["re-run a.mkv"]
    assert services.library.get("/lib/a.mkv").enqueued_at is not None


def test_library_enqueue_select_all_uses_the_filters_and_the_cap(client) -> None:
    services = client.app.state.services
    services.config.library.max_enqueue = 2
    for i in range(4):
        _index_row(services, f"/lib/movie{i}.mkv")
    _index_row(services, "/lib/clean.mkv", needs_work=0)

    client.post(
        "/library/enqueue",
        data={"select_all": "1", "status": "needs", "q": "movie"},
        follow_redirects=False,
    )
    jobs = services.queue.list(limit=50)
    assert len(jobs) == 2  # capped
    assert all("movie" in (j.label or "") for j in jobs)


def test_library_queued_badge_clears_when_the_job_is_cancelled(client) -> None:
    """End to end: queue a file, cancel the job, and the Library tab must stop counting it."""
    services = client.app.state.services
    _index_row(services, "/lib/a.mkv")
    client.post("/library/enqueue", data={"paths": ["/lib/a.mkv"]}, follow_redirects=False)
    assert "Waiting in" in client.get("/ui/library-summary").text

    job = services.queue.list(limit=10)[0]
    services.queue.cancel(job.id)
    assert "Waiting in" not in client.get("/ui/library-summary").text
    assert "a.mkv" in client.get("/ui/library", params={"status": "needs"}).text


def test_library_table_publishes_the_totals_the_confirmation_quotes(client) -> None:
    """The bulk-enqueue confirmation has to quote what will really be queued. The numbers come
    off the rendered wrapper, and must be scoped to actionable rows under the *current* filters —
    a clean file is a row in the table but never a file the enqueue touches."""
    services = client.app.state.services
    _index_row(services, "/lib/movie0.mkv", delta_bytes=-500)
    _index_row(services, "/lib/movie1.mkv", delta_bytes=200, delta_known=0)
    _index_row(services, "/lib/clean.mkv", needs_work=0, delta_bytes=-9999)

    body = client.get("/ui/library").text
    assert 'data-matching-count="2"' in body  # clean.mkv excluded
    assert 'data-matching-delta="-300"' in body  # -500 + 200, clean.mkv's -9999 excluded
    assert 'data-matching-unknown="1"' in body

    # ...and it follows the filters, so "select all matching" can't quote the unfiltered library
    filtered = client.get("/ui/library", params={"q": "movie0"}).text
    assert 'data-matching-count="1"' in filtered
    assert 'data-matching-delta="-500"' in filtered


def test_library_rows_carry_their_delta_for_a_cross_page_selection(client) -> None:
    """The selection spans pages, so each checkbox carries its own delta — page 2 can't re-read
    page 1's rows."""
    services = client.app.state.services
    _index_row(services, "/lib/a.mkv", delta_bytes=-1234, delta_known=0)

    body = client.get("/ui/library").text
    assert 'data-delta="-1234"' in body
    assert 'data-known="0"' in body


def test_library_summary_shows_a_running_scans_progress(client) -> None:
    """A scan runs for tens of minutes; the tab that starts it must show how far along it is
    rather than sending the reader to /jobs."""
    from orchestrator.dispatch import LIBRARY_SCAN

    services = client.app.state.services
    idle = client.get("/ui/library-summary").text
    assert "Scanning" not in idle

    services.queue.enqueue(LIBRARY_SCAN, {"root": None, "full": False}, label="library scan")
    job = services.queue.claim_next()
    assert job is not None
    services.queue.set_progress(job.id, 42.0, "900/2208 · 137 need work")

    body = client.get("/ui/library-summary").text
    assert "42%" in body
    assert "900/2208, 137 need work" in body
    assert 'style="width: 42.0%"' in body
    assert f'/jobs/{job.id}' in body


def test_library_summary_distinguishes_a_queued_scan_from_a_running_one(client) -> None:
    """A scan waiting behind another job has no progress yet — saying "scanning…" would be a
    lie, and a 0% bar would read as a stall."""
    from orchestrator.dispatch import LIBRARY_SCAN

    services = client.app.state.services
    services.queue.enqueue(LIBRARY_SCAN, {"root": None, "full": False}, label="library scan")

    body = client.get("/ui/library-summary").text
    assert "waiting its turn" in body and "Scanning" not in body


# --- monitoring routes read snapshots, never the source ------------------------------------
def test_containers_are_read_from_the_snapshot_and_never_the_docker_socket(client) -> None:
    """A summary panel here once polled every 5s and called services.docker.containers() live, so every poll from every viewer was a Docker socket round-trip — exactly what the
    worker's snapshot exists to avoid."""
    from mediacore.docker_status import ContainerStatus
    from orchestrator.monitor import SourceSnapshot

    services = client.app.state.services

    class Exploding:
        name = "docker"

        @property
        def enabled(self) -> bool:
            return True

        @property
        def interval_s(self) -> int:
            return 30

        def collect(self):
            raise AssertionError("a web route must not collect from a source")

    services.sources = [Exploding()]
    services.snapshots["docker"] = SourceSnapshot(
        data=[
            ContainerStatus(name="radarr", state="running", status="Up", health=None, up=True),
            ContainerStatus(name="sonarr", state="exited", status="Exited", health=None, up=False),
        ],
        ok=True,
    )

    body = client.get("/ui/mon-containers").text
    assert "1 of 2 running normally" in body
    assert body.index("sonarr") < body.index("radarr")  # what is down comes first


def test_an_unreachable_source_says_so_instead_of_showing_stale_rows(client) -> None:
    """ok=False must reach the UI as its own state. Rendering the last good snapshot would
    present numbers from an unknown time ago as if they were current."""
    from orchestrator.monitor import SourceSnapshot

    services = client.app.state.services

    class On:
        name = "smart"
        enabled = True
        interval_s = 900

        def collect(self):  # pragma: no cover - never called by a route
            raise AssertionError

    services.sources = [On()]
    services.snapshots["smart"] = SourceSnapshot(data=None, ok=False)
    assert "Scrutiny is not answering" in client.get("/ui/mon-smart").text

    services.snapshots.pop("smart")
    assert "Reading the drives" in client.get("/ui/mon-smart").text


def test_a_source_switched_off_says_off_not_collecting(client) -> None:
    services = client.app.state.services
    services.sources = []  # nothing configured at all
    assert "Drive health is not being read" in client.get("/ui/mon-smart").text
    assert "Container monitoring is off" in client.get("/ui/mon-containers").text
    assert "System monitoring is off" in client.get("/ui/mon-system").text


def test_library_rows_show_when_they_were_last_scanned(client) -> None:
    services = client.app.state.services
    _index_row(services, "/lib/a.mkv")
    assert "Last checked" in client.get("/ui/library").text
    assert "1 Jan" in client.get("/ui/library").text


def test_the_scan_form_opens_itself_on_a_first_run(client) -> None:
    """An empty index has exactly one useful action; hiding it behind a toggle above an empty
    table is the worst possible first impression."""
    services = client.app.state.services
    empty = client.get("/library").text
    assert 'id="scan-panel" open' in empty

    _index_row(services, "/lib/a.mkv")
    indexed = client.get("/library").text
    assert 'id="scan-panel">' in indexed


def test_chip_groups_are_labelled_for_assistive_tech(client) -> None:
    """They are bare <button>s in a <div>; without a role and a label they are an unexplained
    run of buttons."""
    for path in ("/library", "/jobs", "/downloads"):
        body = client.get(path).text
        assert 'role="group"' in body
        assert "aria-label=" in body


def test_the_nav_is_five_tabs_and_settings_with_the_current_one_marked(client) -> None:
    for path, name in (("/", "Overview"), ("/jobs", "Activity"), ("/library", "Library"),
                       ("/internet", "Internet"), ("/monitoring", "System"),
                       ("/downloads", "Internet")):
        body = client.get(path).text
        assert body.count('aria-current="page"') == 1, path
        lit = body.split('aria-current="page"')[1].split("</a>")[0]
        assert f"<span>{name}</span>" in lit, path
    assert 'href="/config"' in body


def test_the_config_page_offers_a_generated_settings_reference(client) -> None:
    page = client.get("/config").text
    assert "What each setting does" in page
    assert 'data-src="/ui/config-schema"' in page

    body = client.get("/ui/config-schema").text
    assert "pipeline" in body and "worker" in body
    assert "max_attempts" in body and "steps" in body
    assert "dead-lettered" in body  # the #: comment became the field's note


# --- WAN panels ------------------------------------------------------------------------------


def _enable_wan(client):
    """Switch the router source on for a test, with a stub client so nothing dials out."""
    from mediacore.router import DeviceStats
    from orchestrator.monitor import build_sources

    services = client.app.state.services
    services.config.monitoring.router.enabled = True
    services.config.monitoring.router.password = "pw"
    services.config.monitoring.router.manage_settings = False
    services.sources = build_sources(services.config.monitoring, wan=services._wan_deps())
    src = services.source("wan")
    src.client.devices = lambda: [  # type: ignore[union-attr]
        DeviceStats("AA:BB", "TV", "wired", 1000, 100, curr_rx=4096, curr_tx=512),
    ]
    return services, src


def test_a_paused_panel_never_renders_stale_rates_as_live(client) -> None:
    """Regression: the Monitoring panel read the pause flag out of the *snapshot*, which only
    learns about a pause on the next collection — so between pressing Pause and the next poll it
    kept rendering the last rates as though they were live. Exactly the failure the ok flag and
    the source-state preamble exist to prevent."""
    services, src = _enable_wan(client)
    from orchestrator.monitor import SourceSnapshot

    src.collect()  # cold start; populates a snapshot with real-looking rates
    _s, _e, data = src.collect()
    services.snapshots["wan"] = SourceSnapshot(data=data, ok=True)
    assert "Down now" in client.get("/ui/mon-wan").text

    client.post("/wan/pause", data={"minutes": 15}, follow_redirects=False)
    body = client.get("/ui/mon-wan").text
    assert "Paused for" in body
    assert "Down now" not in body  # the stale rate must be gone, not merely relabelled


def test_the_now_column_sums_the_live_rate_over_a_groups_macs(client) -> None:
    """The by-device table is grouped by identity, so the live rate has to be joined by identity
    too. Joining on MAC showed "—" for a phone that had rotated its address since the window
    began — stale-as-absent, the mirror of the stale-as-live trap next door."""
    from mediacore.router import DeviceStats
    from orchestrator.monitor import SourceSnapshot

    services, src = _enable_wan(client)
    three = [
        DeviceStats("0A:39", "Android-TV-Box", "5g", 0, 0, curr_rx=1000, curr_tx=0),
        DeviceStats("B6:A2", "Android-TV-Box", "5g", 0, 0, curr_rx=500, curr_tx=0),
        DeviceStats("A2:1E", "Android-TV-Box", "5g", 0, 0, curr_rx=0, curr_tx=200),
    ]
    src.client.devices = lambda: three  # type: ignore[union-attr]
    src.collect()  # cold start baselines all three
    src.client.devices = lambda: [  # type: ignore[union-attr]
        DeviceStats(d.mac, d.host, d.kind, 5_000, 0, curr_rx=d.curr_rx, curr_tx=d.curr_tx)
        for d in three
    ]
    _s, _e, data = src.collect()
    services.snapshots["wan"] = SourceSnapshot(data=data, ok=True)

    body = client.get("/ui/history-use?range=all").text
    assert body.count("Android-TV-Box") == 1  # three MACs, one device
    assert "Seen under 3 addresses" in body
    assert "1.70 KB/s" in body  # 1000 + 500 + 200, summed across the group


def test_the_device_count_agrees_with_the_list(client) -> None:
    """Two answers to "how many devices" is worse than either one alone."""
    from mediacore.router import DeviceStats

    _services, src = _enable_wan(client)
    devices = [
        DeviceStats("0A:39", "Android-TV-Box", "5g", 0, 0, curr_rx=0, curr_tx=0),
        DeviceStats("B6:A2", "Android-TV-Box", "5g", 0, 0, curr_rx=0, curr_tx=0),
        DeviceStats("60:18", "Linux-Desktop", "wired", 0, 0, curr_rx=0, curr_tx=0),
    ]
    src.client.devices = lambda: devices  # type: ignore[union-attr]
    src.collect()
    src.client.devices = lambda: [  # type: ignore[union-attr]
        DeviceStats(d.mac, d.host, d.kind, 5_000, 0, curr_rx=0, curr_tx=0) for d in devices
    ]
    src.collect()

    rows = client.get("/ui/history-use?range=all").text
    assert rows.count('class="use-row"') == 2 and "2 devices" in rows


def test_pause_minutes_are_clamped(client) -> None:
    """A typo must not blind the household's usage for a week."""
    from orchestrator.monitor.wan import PAUSE_KEY, paused_until

    services, _src = _enable_wan(client)
    client.post("/wan/pause", data={"minutes": 99999}, follow_redirects=False)
    until = paused_until(services.queue.get_meta)
    assert until is not None
    import datetime as _dt

    remaining = (until - _dt.datetime.now(_dt.UTC)).total_seconds()
    assert remaining <= 240 * 60 + 5
    client.post("/wan/resume", follow_redirects=False)
    assert services.queue.get_meta(PAUSE_KEY) is None


def test_wan_panels_are_absent_when_the_source_is_off(client) -> None:
    """No half-rendered panel on a stack that has no router configured."""
    assert client.get("/ui/wan-pause").text.strip() == ""
    assert "is not being measured" in client.get("/ui/history-use").text


def test_wan_summary_reports_the_ledger_share(client) -> None:
    """The gap between household WAN and the download ledger is the point of the panel."""
    _services, src = _enable_wan(client)
    src.collect()
    from mediacore.router import DeviceStats

    src.client.devices = lambda: [  # type: ignore[union-attr]
        DeviceStats("AA:BB", "TV", "wired", 3000, 100, curr_rx=0, curr_tx=0)
    ]
    src.collect()
    body = client.get("/ui/history-use?range=all").text
    # Recording started today, so no complete day exists to compare against yet.
    assert "Recording began on" in body


def test_the_ledger_share_appears_once_a_full_wan_day_exists(client) -> None:
    """Once recording covers a whole day, the share is computed over that day only."""
    import datetime as _dt

    services, _src = _enable_wan(client)
    today = _dt.datetime.now(_dt.UTC)
    yesterday = (today - _dt.timedelta(days=1)).date().isoformat()
    # Recording began yesterday (partial), so today is the first fully covered day.
    services.wan.db.execute(
        "INSERT INTO wan_usage (day, mac, host, kind, rx, tx) VALUES (?,?,?,?,?,?)",
        (yesterday, "AA:BB", "TV", "wired", 5_000, 0),
    )
    services.wan.db.execute(
        "INSERT INTO wan_usage (day, mac, host, kind, rx, tx) VALUES (?,?,?,?,?,?)",
        (today.date().isoformat(), "AA:BB", "TV", "wired", 1_000, 0),
    )
    services.wan.db.commit()
    services.ledger.add_manual(
        name="today-download", kind="movie", downloaded_bytes=500, uploaded_bytes=0,
        completed_at=today.isoformat(),
    )
    body = client.get("/ui/history-use?range=all").text
    assert "About 50% of it was downloads" in body  # 500 of today's 1,000, with yesterday's partial day excluded


def test_the_ledger_share_is_clamped_to_the_wan_records_own_window(client) -> None:
    """The ledger reaches back months; the WAN record starts the day the source was switched on.
    Dividing one by the other over "all time" reported 100% tracked on a two-minute-old record.
    """
    import datetime as _dt

    services, src = _enable_wan(client)
    src.collect()
    from mediacore.router import DeviceStats

    # tx must not go backwards from the first poll's 100: the engine reads a counter that dropped
    # as the router having restarted it, and re-bases instead of counting.
    src.client.devices = lambda: [  # type: ignore[union-attr]
        DeviceStats("AA:BB", "TV", "wired", 1_000_000, 100, curr_rx=0, curr_tx=0)
    ]
    src.collect()

    # A big old download, long before WAN recording began.
    old = (_dt.datetime.now(_dt.UTC) - _dt.timedelta(days=90)).isoformat()
    services.ledger.add_manual(
        name="ancient", kind="movie", downloaded_bytes=50_000_000_000,
        uploaded_bytes=0, completed_at=old,
    )
    body = client.get("/ui/history-use?range=all").text
    # No complete WAN day exists yet, so there is nothing honest to divide: the panel says when
    # recording started instead of inventing a share.
    assert "% of it was downloads" not in body
    assert "Recording began on" in body


def test_the_plan_uses_the_router_not_the_ledger(client) -> None:
    """It offered 732 GB of an 800 GB plan the router knew was already overspent."""
    from mediacore.router import DeviceStats

    services = client.app.state.services
    services.quota_periods.add(start_date="2020-01-01", limit_bytes=1000)
    services.ledger.add_manual(name="dl", kind="movie", downloaded_bytes=80, uploaded_bytes=0,
                               completed_at="2020-06-01T00:00:00+00:00")
    assert "tracked downloads only" in client.get("/ui/net-total").text

    for rx in (0, 1500):
        services.wan.apply([DeviceStats("AA", "pc", "wired", rx, 0, 0, 0)],
                           link_max_bytes_s=10**9)
    for panel in ("/ui/net-total", "/ui/ov-internet"):
        html = client.get(panel).text
        assert "500 B <small>over the plan" in html and "150%" in html
        assert "tracked downloads only" not in html


def test_a_bulk_rename_queues_one_job_per_file(client) -> None:
    """Three renamed episodes became one job that handled the first and dropped the rest."""
    paths = [f"/data/Shows/MyShow/Season 2/MyShow - S02E0{n}.mkv" for n in (1, 2, 3)]
    r = client.post(
        "/arr/sonarr", headers={"X-Webhook-Token": "topsecret"},
        json={"eventType": "Rename", "series": {"id": 42, "title": "MyShow"},
              "renamedEpisodeFiles": [{"path": p} for p in paths]},
    )
    assert r.status_code == 200 and len(r.json()["job_ids"]) == 3
    jobs = client.app.state.services.queue.list()
    assert sorted(j.payload["payload"]["renamedEpisodeFiles"][0]["path"] for j in jobs) == paths
    assert sorted(j.label for j in jobs) == [f"MyShow - S02E0{n}" for n in (1, 2, 3)]
    assert all(j.payload["payload"]["series"]["id"] == 42 for j in jobs)


def test_the_site_can_be_installed_on_a_phone(client):
    """A missing icon or a broken manifest makes the browser quietly stop offering it."""
    assert 'rel="manifest" href="/static/manifest.json"' in client.get("/").text
    manifest = client.get("/static/manifest.json").json()
    assert manifest["display"] == "standalone"
    assert client.get(manifest["start_url"]).status_code == 200
    for icon in manifest["icons"]:
        r = client.get(icon["src"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"


@pytest.mark.parametrize(("bar", "colour"), [("0d1521", "#0d1521"), ("", "#161221"), ("red;}", "#161221")])
def test_the_phones_bar_has_the_chosen_colour(client, bar, colour):
    told = client.get("/manifest.json", params={"bar": bar}).json()
    assert told["theme_color"] == told["background_color"] == colour and told["id"] == "/"


@pytest.mark.parametrize(("colour", "icon"), [("green", "green"), ("", "purple"), ("../x", "purple"), ("pink", "purple")])
def test_the_icon_has_the_chosen_colour(client, colour, icon):
    for i in client.get("/manifest.json", params={"colour": colour}).json()["icons"]:
        assert f"/icons/{icon}-" in i["src"] and client.get(i["src"]).headers["content-type"] == "image/png"


@pytest.mark.parametrize("path", ["/", "/jobs", "/library", "/internet", "/downloads", "/monitoring"])
def test_pages_start_as_skeletons_and_hold_their_height(client, path):
    html = client.get(path).text
    assert "data-skel" in html and "Loading…" not in html
    # it has to be in force before the first paint, so before the body
    assert html.index("/static/heights.js") < html.index("<body>")


def test_another_website_cannot_press_a_button_here(client) -> None:
    """The browser sends the saved password with a form from any page, so where the form came
    from has to be checked too."""
    services = client.app.state.services
    here = {"Sec-Fetch-Site": "same-origin", "Origin": "http://testserver"}
    for headers in (
        {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
        {"Sec-Fetch-Site": "same-site", "Origin": "http://other.testserver"},
        {"Origin": "https://evil.example"},  # plain http, where browsers leave Sec-Fetch out
        {"Origin": "null"},
    ):
        r = client.post("/worker/pause", headers=headers, follow_redirects=False)
        assert r.status_code == 403, headers
        assert services.queue.get_meta("worker_paused") != "1"
    for headers in (here, {"Origin": "http://testserver"}, {}):  # the page itself, and a script
        assert client.post("/worker/pause", headers=headers, follow_redirects=False).status_code == 303
    # following a link from elsewhere is not pressing a button
    assert client.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200
    r = client.post("/arr/radarr", json={"eventType": "Test"},
                    headers={"X-Webhook-Token": "topsecret"})
    assert r.status_code == 200


def test_every_changing_route_checks_where_the_form_came_from(client) -> None:
    from orchestrator.web.routes import ROUTERS, webhooks

    paths = [r.path for router in ROUTERS if router is not webhooks.router
             for r in router.routes if "POST" in r.methods]
    assert len(paths) > 15
    for path in paths:
        url = path.replace("{", "").replace("}", "")
        r = client.post(url, headers={"Sec-Fetch-Site": "cross-site"}, follow_redirects=False)
        assert r.status_code == 403, path


def test_an_update_is_noted_until_the_container_runs_another_image(client) -> None:
    from mediacore.docker_status import ContainerStatus, ImageStatus
    from orchestrator.monitor import SourceSnapshot

    services = client.app.state.services

    class On:
        name = "docker"
        enabled = True
        interval_s = 30

    services.sources = [On()]
    c = ContainerStatus(name="web", state="running", status="Up", health=None, up=True, image_id="old")
    services.snapshots["docker"] = SourceSnapshot(data=[c], ok=True)
    assert "available" not in client.get("/ui/mon-containers").text  # never checked
    services.snapshots["updates"] = SourceSnapshot(
        data=[ImageStatus("web", "web:latest", "old", "stack", True)], ok=True)
    body = client.get("/ui/mon-containers").text
    assert "1 update available: web" in body and "Update available" in body
    c.image_id = "new"
    assert "available" not in client.get("/ui/mon-containers").text
