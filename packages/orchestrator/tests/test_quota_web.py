"""The Quota tab end to end: routes, the config write-back, and the ledger's attribution form."""

from __future__ import annotations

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


def test_the_tab_renders_and_is_linked_from_the_nav(client) -> None:
    page = client.get("/quota")
    assert page.status_code == 200
    assert 'href="/quota"' in client.get("/").text


def test_quotas_panel_shows_each_bucket_and_reconciles(client) -> None:
    _record_wan(client, **{"Linux-Desktop": 100 * GB, "Lauras-iPhone": 50 * GB, "Smart-TV": 10 * GB})
    html = client.get("/ui/quota-buckets").text
    assert "Zoe" in html and "Laura" in html and "Household" in html
    assert "nothing unattributed" in html
    assert "Attribution mismatch" not in html


def test_a_quota_with_no_allocation_says_so_rather_than_showing_a_bar(client) -> None:
    """Unbounded is not empty — a green bar would imply a limit it is comfortably inside."""
    _record_wan(client, **{"Smart-TV": 10 * GB})
    html = client.get("/ui/quota-buckets").text
    assert "no allocation set" in html
    assert "% of household" in html


def test_an_unowned_device_is_listed_for_assignment(client) -> None:
    _record_wan(client, **{"Android-TV-Box": 3 * GB})
    html = client.get("/ui/quota-unassigned").text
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
    html = client.get("/ui/quota-unassigned").text
    assert "Laura &#8594; Household" in html or "Laura \u2192 Household" in html
    assert "Jamie" in html
    # the person who is their own quota needs no arrow
    assert ">Zoe</option>" in html


def test_the_summary_shows_the_plan_limit_when_a_period_has_one(client) -> None:
    _services(client).quota_periods.add(start_date="2020-01-01", limit_bytes=500 * GB)
    _record_wan(client, **{"Linux-Desktop": 100 * GB})
    html = client.get("/ui/quota-summary").text
    assert "Plan limit" in html and "Of plan" in html


def test_with_no_period_configured_the_tab_still_works(client) -> None:
    """A household that has not set a reset date still deserves a working tab."""
    _record_wan(client, **{"Linux-Desktop": 10 * GB})
    assert client.get("/quota").status_code == 200
    assert "Zoe" in client.get("/ui/quota-buckets").text


# --- reassignment through the UI ----------------------------------------------------------


def test_reassigning_a_download_moves_it_between_quotas(client) -> None:
    """The Deer Hunter case: pulled on the server, counts to the household."""
    _record_wan(client, **{"Linux-Desktop": 100 * GB})
    row = _services(client).ledger.add_manual(
        name="The Deer Hunter", kind="movie", downloaded_bytes=3 * GB, uploaded_bytes=0
    )
    client.post(f"/quota/attribute/{row}", data={"device": "", "quota": "household"})

    moves = client.get("/ui/quota-reassignments").text
    assert "The Deer Hunter" in moves and "Linux-Desktop" in moves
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
