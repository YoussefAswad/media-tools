"""The Internet tab end to end: routes, the config write-back, and the ledger's attribution form."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from mediacore.router import DeviceStats

CONFIG = """
audit:
  state_dir: {state}
webhook_secret: topsecret
enable_seasonal_shift: false
enable_quality_check: false
enable_prune: false
enable_ledger: false
ntfy:
  status_granularity: "off"
quotas:
  server_device: Linux-Desktop
  games_device: PC-200
  quotas:
    zoe: {{allocation: 300 GB}}
    household: {{label: Household, shared: true}}
  people:
    zoe: {{}}
    laura: {{}}
  devices:
    "Linux-Desktop": "zoe"
    "PC-200": "zoe"
    "Lauras-iPhone": "laura"
"""

GB = 1_000_000_000


class DummyWorker:
    def __init__(self, *a, **kw) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def join(self, timeout=None) -> None: ...
    def is_alive(self) -> bool:
        return True

    def healthy(self) -> bool:
        return True


@pytest.fixture()
def cfg_path(tmp_path: Path) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(CONFIG.format(state=tmp_path / "state"))
    return p


@pytest.fixture()
def client(tmp_path, cfg_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_CONFIG", str(cfg_path))
    import orchestrator.app as appmod

    monkeypatch.setattr(appmod, "Worker", DummyWorker)
    with TestClient(appmod.app) as c:
        yield c


def _services(client):
    return client.app.state.services


def _record_wan(client, **totals: int) -> None:
    """Two polls per device, so the delta engine has a difference it observed to count."""
    wan = _services(client).wan
    devices = [
        DeviceStats(mac=f"AA:{i:02X}", host=host, kind="wired", rx=0, tx=0, curr_rx=0, curr_tx=0)
        for i, host in enumerate(totals)
    ]
    wan.apply(devices, link_max_bytes_s=10**12)
    wan.apply(
        [
            DeviceStats(
                mac=d.mac, host=d.host, kind=d.kind, rx=totals[d.host], tx=0, curr_rx=0, curr_tx=0
            )
            for d in devices
        ],
        link_max_bytes_s=10**12,
    )


# --- the tab ------------------------------------------------------------------------------


def test_the_tab_renders_and_the_old_address_still_lands_on_it(client) -> None:
    assert client.get("/internet").status_code == 200
    r = client.get("/quota", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/internet"


def test_the_people_panel_shows_everyone_and_adds_up(client) -> None:
    _record_wan(client, **{"Linux-Desktop": 100 * GB, "Lauras-iPhone": 50 * GB, "Smart-TV": 10 * GB})
    html = client.get("/ui/net-people").text
    assert "Zoe" in html and "Laura" in html and "Not assigned" in html
    assert "Adds up to 160 GB, the router" in html
    assert "counted wrongly" not in html


def test_the_rows_add_up_whatever_moves_between_them(client) -> None:
    """Every byte is in exactly one row: shared pots, unowned devices and moved downloads."""
    from orchestrator.web.plan import people_rows

    services = _services(client)
    services.config.quotas.people = {
        "zoe": {}, "laura": {"quota": "household"}, "jamie": {"quota": "household"},
    }  # type: ignore[assignment]
    services.config.quotas.quotas = {
        "zoe": {"allocation": "300 GB"},
        "household": {"label": "Household", "shared": True, "allocation": "90 GB"},
    }  # type: ignore[assignment]
    _record_wan(client, **{"Linux-Desktop": 100 * GB, "Lauras-iPhone": 50 * GB, "TV": 10 * GB})
    row = services.ledger.add_manual(name="Her", kind="movie", downloaded_bytes=3 * GB,
                                     uploaded_bytes=0)
    services.ledger.set_attribution(row, device=None, quota="household")

    result = services.attribution(None, None)
    rows = people_rows(result, services.config.quotas, services.devices())
    assert sum(r["used"] for r in rows if not r["heading"]) == result.household == 160 * GB
    heading = next(r for r in rows if r["heading"])
    assert heading["used"] == 63 * GB and heading["allocation"] == 90 * GB
    # measured against the limit they share, so their bars together are as long as the one above
    members = [r for r in rows if r["member"]]
    assert len(members) == 4 and sum(r["width"] for r in members) == pytest.approx(heading["width"])


def test_someone_with_no_share_gets_a_neutral_bar(client) -> None:
    """Unbounded is not empty: a coloured bar would imply a limit they are inside."""
    from orchestrator.web.plan import people_rows

    _record_wan(client, **{"Smart-TV": 10 * GB})
    services = _services(client)
    row = next(r for r in people_rows(
        services.attribution(None, None), services.config.quotas, services.devices())
               if r["label"] == "Not assigned")
    assert row["pct"] is None and row["tone"] == "" and row["width"] == 100
    assert 'class="neutral"' in client.get("/ui/net-people").text


def test_an_unowned_device_is_listed_for_assignment(client) -> None:
    _record_wan(client, **{"Android-TV-Box": 3 * GB})
    html = client.get("/ui/net-people").text
    assert "Android-TV-Box" in html
    assert '<form method="post" action="/quota/assign"' in html


def test_people_are_listed_by_name_not_by_their_quota(client) -> None:
    """Labelling people by quota collapsed everyone pointed at the shared pot into one entry.

    Three people all reading "Household" in a dropdown you pick an *owner* from is unusable, and
    it shipped once — spotted on the live tab, not in a test.
    """
    services = _services(client)
    services.config.quotas.people = {
        "laura": {"quota": "household"},      # type: ignore[dict-item]
        "jamie": {"quota": "household"},       # type: ignore[dict-item]
        "zoe": {},                          # type: ignore[dict-item]
    }
    _record_wan(client, **{"Android-TV-Box": GB})
    html = client.get("/ui/net-people").text
    for name in ("Laura", "Jamie", "Zoe"):
        assert f">{name}</option>" in html


def test_with_no_period_configured_the_tab_still_works(client) -> None:
    """A household that has not set a reset date still deserves a working tab."""
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    assert client.get("/internet").status_code == 200
    assert "Zoe" in client.get("/ui/net-people").text


# --- reassignment through the UI ----------------------------------------------------------


def test_reassigning_a_download_moves_it_between_quotas(client) -> None:
    """The Deer Hunter case: pulled on the server, counts to the household."""
    _record_wan(client, **{"Linux-Desktop": 100 * GB})
    row = _services(client).ledger.add_manual(
        name="The Deer Hunter", kind="movie", downloaded_bytes=3 * GB, uploaded_bytes=0
    )
    client.post(f"/quota/attribute/{row}", data={"device": "", "quota": "household"})

    html = client.get("/ui/net-people").text
    assert "counts toward Household instead" in html and "downloaded by Zoe" in html
    result = _services(client).attribution(None, None)
    assert result.get("zoe").used == 97 * GB
    assert result.get("household").used == 3 * GB
    assert result.reconciles is True


def test_an_unknown_quota_is_dropped_rather_than_stored(client) -> None:
    """A stale form must not park bytes in a bucket that does not exist."""
    row = _services(client).ledger.add_manual(
        name="x", kind="movie", downloaded_bytes=GB, uploaded_bytes=0
    )
    client.post(f"/quota/attribute/{row}", data={"device": "", "quota": "ghost"})
    assert _services(client).ledger.get(row).quota is None


def test_reassigning_does_not_freeze_the_row_against_qbittorrent(client) -> None:
    """Attribution says whose bytes these were, not how many; ``edited`` is about the latter."""
    ledger = _services(client).ledger
    ledger.record_auto(
        infohash="abc", name="t", kind="movie", app="radarr",
        downloaded_bytes=GB, uploaded_bytes=0,
    )
    row = ledger.list()[0]
    client.post(f"/quota/attribute/{row.id}", data={"device": "", "quota": "household"})
    assert ledger.get(row.id).edited == 0


# --- the config write-back ----------------------------------------------------------------


def test_assigning_a_device_writes_config_and_takes_effect(client, cfg_path: Path) -> None:
    _record_wan(client, **{"Android-TV-Box": 5 * GB})
    client.post("/quota/assign", data={"device": "Android-TV-Box", "person": "laura"})

    written = yaml.safe_load(cfg_path.read_text())
    assert written["quotas"]["devices"]["Android-TV-Box"] == "laura"
    # hot-reloaded, so the attribution moves without a restart
    assert _services(client).attribution(None, None).get("laura").used == 5 * GB


def test_clearing_an_owner_removes_the_entry(client, cfg_path: Path) -> None:
    client.post("/quota/assign", data={"device": "PC-200", "person": ""})
    assert "PC-200" not in yaml.safe_load(cfg_path.read_text())["quotas"]["devices"]


def test_an_unknown_person_is_never_written(client, cfg_path: Path) -> None:
    """Writing it would make the file fail its own validation and lock the Config tab out."""
    before = cfg_path.read_text()
    client.post("/quota/assign", data={"device": "Android-TV-Box", "person": "nobody"})
    assert cfg_path.read_text() == before


def test_the_write_keeps_the_rest_of_the_file(client, cfg_path: Path) -> None:
    client.post("/quota/assign", data={"device": "Android-TV-Box", "person": "laura"})
    data = yaml.safe_load(cfg_path.read_text())
    assert data["webhook_secret"] == "topsecret"
    assert data["quotas"]["server_device"] == "Linux-Desktop"
    assert set(data["quotas"]["people"]) == {"zoe", "laura"}


# --- the historical backfill --------------------------------------------------------------


def test_historical_game_rows_are_attributed_once(tmp_path, cfg_path, monkeypatch) -> None:
    """Guarded by a meta key, so clearing a device by hand is not undone by the next restart."""
    from mediacore.db import open_db
    from orchestrator.ledger import Ledger
    from orchestrator.services import _GAMES_BACKFILL_KEY, build_services

    state = tmp_path / "state"
    led = Ledger(open_db(state))
    led.add_manual(name="PEAK", kind="game", downloaded_bytes=GB, uploaded_bytes=0)
    led.add_manual(name="Her", kind="movie", downloaded_bytes=GB, uploaded_bytes=0)

    services = build_services(cfg_path)
    rows = {r.name: r.device for r in services.ledger.list()}
    assert rows["PEAK"] == "PC-200"
    assert rows["Her"] is None  # NULL means "derive it" -> the server device
    assert services.queue.get_meta(_GAMES_BACKFILL_KEY) == "PC-200"

    services.ledger.set_attribution(
        next(r.id for r in services.ledger.list() if r.name == "PEAK"), device=None, quota=None
    )
    build_services(cfg_path)  # a restart must not undo that
    assert {r.name: r.device for r in services.ledger.list()}["PEAK"] is None


# --- quota periods start at a time, not just a date ---------------------------------------


def test_a_period_can_start_partway_through_a_day(client) -> None:
    """A quota renewed at midday leaves that day's downloads split between two periods."""
    services = _services(client)
    pid = services.quota_periods.add(
        start_date="2026-09-10", start_time="14:30", limit_bytes=500 * GB
    )
    period = services.quota_periods.latest()
    assert period.id == pid and period.mid_day is True
    assert period.starts_at == "2026-09-10T14:30:00+00:00"


def test_an_existing_period_keeps_starting_at_midnight(client) -> None:
    """The column's DEFAULT is what stops a migration changing every period's meaning."""
    services = _services(client)
    services.quota_periods.add(start_date="2026-09-10")
    period = services.quota_periods.latest()
    assert period.start_time == "00:00" and period.mid_day is False
    assert period.starts_at == "2026-09-10T00:00:00+00:00"


def test_a_mid_day_renewal_gives_the_whole_start_day_to_the_previous_period(client) -> None:
    """The boundary-day rule, and the reason for it.

    wan_usage stores one row per device per DAY and nothing in this database records per-device
    usage more finely, so a day that belongs to two periods cannot be divided. The whole of it
    goes to the previous period: that under-counts the new one by whatever ran between the
    renewal and midnight, which beats crediting it with a day of traffic that mostly predates it.
    """
    ledger = _services(client).ledger
    for name, when in [("before renewal", "2026-09-10T09:00:00+00:00"),
                       ("after renewal", "2026-09-10T18:00:00+00:00"),
                       ("next day", "2026-09-11T02:00:00+00:00")]:
        ledger.add_manual(name=name, kind="movie", downloaded_bytes=GB, uploaded_bytes=0,
                          completed_at=when)
    _services(client).quota_periods.add(start_date="2026-09-10", start_time="14:30")

    html = client.get("/ui/ledger").text
    assert "next day" in html
    assert "after renewal" not in html   # the start day is the previous period's, in full
    assert "before renewal" not in html


def test_the_effective_start_is_the_next_midnight_when_renewed_mid_day(client) -> None:
    services = _services(client)
    services.quota_periods.add(start_date="2026-09-10", start_time="16:37")
    period = services.quota_periods.latest()
    assert period.starts_at == "2026-09-10T16:37:00+00:00"      # what was actually set
    assert period.effective_start == "2026-09-11T00:00:00+00:00"  # where accounting begins
    assert period.boundary_day == "2026-09-10"


def test_a_midnight_period_needs_no_boundary_day(client) -> None:
    services = _services(client)
    services.quota_periods.add(start_date="2026-09-10")
    period = services.quota_periods.latest()
    assert period.effective_start == period.starts_at
    assert period.boundary_day is None


def test_a_mid_day_period_explains_where_the_start_day_went(client) -> None:
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    _services(client).quota_periods.add(start_date="2026-09-10", start_time="14:30")
    html = client.get("/ui/net-total").text
    assert "counts toward the period before" in html
    # the year is named once it is no longer the current one
    assert re.search(r"10 Sep( 2026)? at 14:30", html) and re.search(r"11 Sep( 2026)? at 00:00", html)


def test_a_midnight_period_says_nothing_about_split_days(client) -> None:
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    _services(client).quota_periods.add(start_date="2026-09-10")
    assert "counts toward the period before" not in client.get("/ui/net-total").text


def test_the_period_form_round_trips_a_time(client) -> None:
    client.post("/quota-periods/add",
                data={"start_date": "2026-09-10", "start_time": "14:30", "limit": "500 GB"},
                follow_redirects=False)
    period = _services(client).quota_periods.latest()
    assert (period.start_date, period.start_time) == ("2026-09-10", "14:30")
    assert "14:30" in client.get("/ui/net-periods").text


def test_a_nonsense_time_falls_back_to_midnight_rather_than_500ing(client) -> None:
    client.post("/quota-periods/add",
                data={"start_date": "2026-09-10", "start_time": "99:99"},
                follow_redirects=False)
    assert _services(client).quota_periods.latest().start_time == "00:00"


def test_a_ledger_entry_takes_a_time_of_day(client) -> None:
    client.post("/downloads/add",
                data={"name": "midday", "kind": "movie", "downloaded": "1 GB",
                      "completed_at": "2026-09-10T14:30"},
                follow_redirects=False)
    row = next(r for r in _services(client).ledger.list() if r.name == "midday")
    assert row.completed_at == "2026-09-10T14:30:00+00:00"


def test_a_bare_date_still_parses_as_midnight(client) -> None:
    """Every row stored before the field became a datetime must keep working."""
    client.post("/downloads/add",
                data={"name": "dateonly", "kind": "movie", "downloaded": "1 GB",
                      "completed_at": "2026-09-10"},
                follow_redirects=False)
    row = next(r for r in _services(client).ledger.list() if r.name == "dateonly")
    assert row.completed_at == "2026-09-10T00:00:00+00:00"


def test_the_summary_compares_against_the_period_being_viewed(client) -> None:
    """A limit belongs to its own period.

    Showing the current period's cap beside the previous period's usage reported 507 GB as 101%
    of a 500 GB plan that period was never held to — its own limit was 900 GB.
    """
    periods = _services(client).quota_periods
    periods.add(start_date="2026-08-22", limit_bytes=900 * GB, note="August")
    periods.add(start_date="2026-09-10", limit_bytes=500 * GB, note="September")
    _record_wan(client, **{"Linux-Desktop": 600 * GB})

    assert "of 900 GB used" in client.get("/ui/net-total?period=previous").text
    assert "of 500 GB used" in client.get("/ui/net-total?period=current").text


def test_all_time_is_held_to_no_single_limit(client) -> None:
    """It spans every period, so no one period's cap applies to it."""
    _services(client).quota_periods.add(start_date="2026-09-10", limit_bytes=500 * GB)
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    html = client.get("/ui/net-total?period=all").text
    assert "500 GB" not in html and "All time" in html


# --- the start-day snapshot ----------------------------------------------------------------


def _wan_add(client, host: str, extra: int) -> None:
    """Add traffic to a device that has already been seen, so the day's row accumulates."""
    _record_wan(client, **{host: extra})


def test_renew_now_divides_today_exactly(client) -> None:
    """The mechanism, end to end.

    wan_usage accumulates into one row per device per day, so at the renewal instant that row is
    exactly the traffic that predates the period. Snapshotting it there is what makes a mid-day
    renewal exact instead of costing the whole day.
    """
    _record_wan(client, **{"Linux-Desktop": 10 * GB})          # before the renewal
    client.post("/quota/renew", data={"limit": "500 GB"}, follow_redirects=False)
    _wan_add(client, "Linux-Desktop", 4 * GB)                   # after it

    services = _services(client)
    period = services.quota_periods.latest()
    assert period.split_captured == 1 and period.exact is True
    assert period.effective_start == period.starts_at      # no next-midnight fallback

    result = services.attribution(
        period.effective_start, None, subtract=services.period_subtraction(period, side="after")
    )
    assert result.household == 4 * GB


def test_the_two_halves_of_a_divided_day_add_up(client) -> None:
    """Dividing a day must not create or destroy bytes, same invariant as everything else here."""
    _record_wan(client, **{"Linux-Desktop": 10 * GB, "PC-200": 3 * GB})
    client.post("/quota/renew", data={}, follow_redirects=False)
    _wan_add(client, "Linux-Desktop", 4 * GB)

    services = _services(client)
    period = services.quota_periods.latest()
    after = services.attribution(
        period.effective_start, None, subtract=services.period_subtraction(period, side="after")
    ).household
    before = services.attribution(
        None, period.effective_start,
        subtract=services.period_subtraction(period, side="before"),
    ).household
    assert before + after == 17 * GB
    assert (before, after) == (13 * GB, 4 * GB)


def test_a_period_typed_after_the_fact_gets_no_snapshot(client) -> None:
    """The instant cannot be recovered, so the honest fallback stands."""
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    _services(client).quota_periods.add(start_date="2020-01-05", start_time="16:37")
    period = _services(client).quota_periods.latest()
    assert _services(client).capture_period_split(period.id) is False
    assert period.split_captured == 0 and period.exact is False


def test_moving_a_periods_start_discards_its_snapshot(client) -> None:
    """A snapshot describes one instant; move the start and it describes the wrong one.

    A precise answer to the wrong question is worse than the honest fallback.
    """
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    client.post("/quota/renew", data={}, follow_redirects=False)
    services = _services(client)
    period = services.quota_periods.latest()
    assert period.split_captured == 1

    services.quota_periods.update(
        period.id, start_date=period.start_date, start_time="03:00"
    )
    moved = services.quota_periods.get(period.id)
    assert moved.split_captured == 0
    assert services.quota_periods.split(period.id) == {}


def test_editing_only_the_limit_keeps_the_snapshot(client) -> None:
    """The start did not move, so the snapshot still describes it."""
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    client.post("/quota/renew", data={}, follow_redirects=False)
    services = _services(client)
    period = services.quota_periods.latest()
    services.quota_periods.update(
        period.id, start_date=period.start_date, start_time=period.start_time,
        limit_bytes=900 * GB,
    )
    assert services.quota_periods.get(period.id).split_captured == 1


def test_a_snapshot_of_nothing_still_counts_as_captured(client) -> None:
    """"No device had used anything yet today" is a real answer, not a missing one."""
    client.post("/quota/renew", data={}, follow_redirects=False)
    services = _services(client)
    period = services.quota_periods.latest()
    assert period.split_captured == 1 and services.quota_periods.split(period.id) == {}


def test_deleting_a_period_takes_its_snapshot_with_it(client) -> None:
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    client.post("/quota/renew", data={}, follow_redirects=False)
    services = _services(client)
    pid = services.quota_periods.latest().id
    services.quota_periods.delete(pid)
    assert services.quota_periods.split(pid) == {}


def test_the_tab_says_the_day_was_divided_exactly(client) -> None:
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    client.post("/quota/renew", data={}, follow_redirects=False)
    _wan_add(client, "Linux-Desktop", 4 * GB)
    html = client.get("/ui/net-total").text
    assert "split at exactly that moment" in html
    assert "counts toward the period before" not in html


@pytest.mark.parametrize(
    "device", ['TV "living room"', "back\\slash", "tab\there", "emoji 📺", "key: value # x", "\x85nel"]
)
def test_any_device_name_survives_being_assigned(client, cfg_path, device) -> None:
    """The name is whatever the device told the router. A quote in it used to write a config
    that could not be parsed, which also stops the service from starting."""
    r = client.post("/quota/assign", data={"device": device, "person": "laura"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert yaml.safe_load(cfg_path.read_text())["quotas"]["devices"][device.strip()] == "laura"
    assert client.app.state.services.config.quotas.devices[device.strip()] == "laura"


def test_an_edit_that_would_not_load_back_leaves_the_config_alone(
    client, cfg_path, monkeypatch
) -> None:
    """The last line of defence: whatever produced the bad text, it never reaches the file."""
    from orchestrator.web.routes import people

    before = cfg_path.read_text()
    for edit in ("replace_mapping_block", "update_mapping_entries"):
        monkeypatch.setattr(people, edit, lambda *a: 'quotas: {"broken')
    r = client.post("/quota/assign", data={"device": "TV", "person": "laura"},
                    follow_redirects=False)
    assert r.status_code == 400
    assert cfg_path.read_text() == before


# --- the plan's unit and the viewer's clock -------------------------------------------------


def _cairo(client) -> None:
    client.cookies.set("tz", "Africa%2FCairo")


def test_a_renewal_is_typed_in_local_time(client) -> None:
    """01:10 on 18 Dec in Cairo is 23:10 the day before in UTC. Read as UTC, it surrendered the
    whole of the 18th to the old period."""
    _cairo(client)
    form = {"start_date": "2025-12-18", "start_time": "01:10", "limit": "400",
            "limit_unit": "GiB", "tz": "Africa/Cairo"}
    client.post("/quota-periods/add", data=form, follow_redirects=False)
    period = _services(client).quota_periods.latest()
    assert (period.start_date, period.start_time) == ("2025-12-17", "23:10")
    assert period.effective_start[:10] == "2025-12-18"
    assert period.limit_bytes == 400 * 1024**3

    html = client.get("/ui/net-periods").text
    assert "18 Dec 2025, 01:10" in html and "400 GiB" in html and "Africa/Cairo" in html
    # opening the form and saving it unchanged changes nothing
    client.post(f"/quota-periods/{period.id}/edit", data=form, follow_redirects=False)
    assert _services(client).quota_periods.get(period.id) == period


def test_the_page_speaks_the_unit_of_the_plan_until_told_otherwise(client) -> None:
    _record_wan(client, **{"Linux-Desktop": 1024**3})
    _services(client).quota_periods.add(start_date="2020-01-01", limit_bytes=400 * 1024**3)
    assert "of 400 GiB used" in client.get("/ui/net-total").text
    assert "of 429.50 GB used" in client.get("/ui/net-total?units=si").text
    assert 'data-units="iec" class="chip active"' in client.get("/internet").text


@pytest.mark.parametrize("data, error", [
    ({"start_date": "2999-01-01"}, "future"),
    ({"start_date": "2026-02-31"}, "date"),
    ({"start_date": "2020-01-01", "limit": "lots"}, "limit"),
])
def test_a_renewal_that_makes_no_sense_is_refused_with_a_reason(client, data, error) -> None:
    """A future period used to become the current one at once, showing an unused plan."""
    r = client.post("/quota-periods/add", data=data, follow_redirects=False)
    assert r.headers["location"] == f"/internet?error={error}"
    assert _services(client).quota_periods.list() == []
    assert "Nothing was changed" in client.get(r.headers["location"]).text


@pytest.mark.parametrize("junk", ["../../etc/passwd", "Nowhere%2FCity", "%00", "x" * 300])
def test_a_junk_time_zone_reads_as_utc(client, junk) -> None:
    client.cookies.set("tz", junk)
    html = client.get("/ui/net-periods")
    assert html.status_code == 200 and "Times are in UTC" in html.text


def test_an_old_period_asks_whether_the_plan_renewed(client) -> None:
    import datetime as dt

    periods = _services(client).quota_periods
    today = dt.datetime.now(dt.UTC).date()
    pid = periods.add(start_date=(today - dt.timedelta(days=30)).isoformat(), limit_bytes=GB)
    assert "days old" not in client.get("/ui/net-total").text
    periods.update(pid, start_date=(today - dt.timedelta(days=35)).isoformat(), limit_bytes=GB)
    assert "This period is 35 days old" in client.get("/ui/net-total").text
    assert "Has the internet plan renewed?" in client.get("/ui/ov-attention").text


def test_the_chart_adds_up_to_the_headline_on_a_divided_day(client) -> None:
    from orchestrator.web.plan import daily, usage, window

    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    client.post("/quota/renew", data={"limit": "2 GB"}, follow_redirects=False)
    _wan_add(client, "Linux-Desktop", 4 * GB)
    services = _services(client)
    for which in ("current", "previous", "all"):
        win = window(services, which)
        chart = daily(services, win, 2 * GB)
        assert sum(b["bytes"] for b in chart["bars"]) == usage(services, win).household, which
    assert daily(services, window(services), 2 * GB)["over_from"]
