"""People and limits, and downloads that count for any person, through the real routes."""

from __future__ import annotations

import datetime as _dt
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from mediacore.router import DeviceStats

GB = 1_000_000_000
A, B = "AA:AA:AA:AA:AA:01", "AA:AA:AA:AA:AA:02"

CONFIG = """
audit:
  state_dir: {state}
webhook_secret: ${{HOOK:-s3cret}}
pipeline: {{steps: []}}
quotas:
  server_device: Server
  default_quota: household
  quotas:
    household:
      label: Household
      shared: true
      # the pot is whatever is left over
    sam:
      label: Sam
      allocation: 400 GB
      # watch a full period first
  # everyone else counts to the pot
  people:
    sam: {{}}                 # has their own
    alex: {{quota: household}}
    robin: {{quota: household}}
  devices:
    "Server": "sam"
    "Alex-phone": "alex"
"""


class DummyWorker:
    def __init__(self, *a, **kw) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def is_alive(self) -> bool:
        return True

    def healthy(self) -> bool:
        return True


@pytest.fixture()
def path(tmp_path: Path) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(CONFIG.format(state=tmp_path / "state"))
    return p


@pytest.fixture()
def client(path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_CONFIG", str(path))
    import orchestrator.app as appmod

    monkeypatch.setattr(appmod, "Worker", DummyWorker)
    with TestClient(appmod.app) as c:
        yield c


def _use(client, day: str = "2026-12-20", **hosts: tuple[str, int]) -> None:
    db = client.app.state.services.db
    for host, (mac, total) in hosts.items():
        db.execute("INSERT INTO wan_usage (day, mac, host, kind, rx, tx) VALUES (?,?,?,'',?,0)",
                   (day, mac, host.replace("_", "-"), total))
    db.commit()


def _rows(client) -> dict[str, int]:
    from orchestrator.web.plan import people_rows

    s = client.app.state.services
    result = s.attribution(None, None)
    rows = people_rows(result, s.config.quotas, s.devices())
    assert result.reconciles
    assert sum(r["used"] for r in rows if not r["heading"]) == result.household
    return {r["label"]: r["used"] for r in rows if not r["heading"]}


def _quotas(path: Path) -> dict:
    return yaml.safe_load(path.read_text())["quotas"]


# --- downloads ------------------------------------------------------------------------------


def _download(client, target: str, size: int = 10 * GB, device: str = "") -> int:
    row = client.app.state.services.ledger.add_manual(
        name="Her", kind="movie", downloaded_bytes=size, uploaded_bytes=0,
        completed_at="2026-12-20T12:00:00+00:00")
    client.post(f"/quota/attribute/{row}", data={"device": device, "quota": target})
    return row


def test_a_download_can_count_for_someone_without_a_limit(client) -> None:
    _use(client, Server=(A, 100 * GB), Alex_phone=(B, 5 * GB))
    _download(client, "alex")
    assert _rows(client) == {"Sam": 90 * GB, "Alex": 15 * GB, "Robin": 0}
    html = client.get("/ui/net-people").text
    assert "downloaded by Sam, counts here" in html and "counts toward Alex instead" in html


def test_a_download_can_move_between_two_people_in_one_pot(client) -> None:
    _use(client, Alex_phone=(B, 25 * GB))
    _download(client, "robin", device="Alex-phone")
    assert _rows(client) == {"Alex": 15 * GB, "Robin": 10 * GB, "Sam": 0}


def test_a_download_for_everyone_stays_its_own_row(client) -> None:
    _use(client, Server=(A, 100 * GB))
    _download(client, "household")
    assert _rows(client)["Downloads for Household"] == 10 * GB


def test_the_downloads_list_offers_everyone_and_shows_the_choice(client) -> None:
    _use(client, Server=(A, 100 * GB))
    _download(client, "robin")
    for url in ("/ui/net-downloads?period=all", "/ui/ledger?range=all"):
        html = client.get(url).text
        for name in ("Sam", "Alex", "Robin", "Household"):
            assert f">{name}</option>" in html
        assert "Sam (default)" in html
        assert 'value="robin" selected' in html


def test_a_download_follows_its_renamed_device(client) -> None:
    _use(client, Server=(A, 60 * GB))
    _use(client, day="2026-12-21", New_box=(A, 40 * GB))
    _download(client, "alex", device="Server")
    assert _rows(client) == {"Sam": 90 * GB, "Alex": 10 * GB, "Robin": 0}


# --- devices --------------------------------------------------------------------------------


def test_a_shared_device_is_an_answer_not_a_gap(client, path) -> None:
    _use(client, TV_Box=(A, 7 * GB))
    assert "Not assigned" in _rows(client)
    client.post("/quota/assign", data={"device": "TV-Box", "person": "shared"})
    assert _rows(client)["Shared devices"] == 7 * GB and "Not assigned" not in _rows(client)
    assert _quotas(path)["devices"][A] == "shared"
    assert 'value="shared" selected' in client.get("/ui/net-people").text


def test_a_day_the_router_forgets_the_name_does_not_lose_the_owner(client) -> None:
    _use(client, Alex_phone=(B, GB))
    _use(client, day="2026-12-21", Unknown=(B, GB))
    assert _rows(client)["Alex"] == 2 * GB
    # and a period that only ever saw "Unknown" still knows whose it is
    s = client.app.state.services
    result = s.attribution("2026-12-21T00:00:00+00:00", None)
    assert [d.host for q in result.quotas for d in q.devices] == ["Alex-phone"]


def test_a_missing_name_does_not_erase_the_days_name(client) -> None:
    wan = client.app.state.services.wan
    for i, host in enumerate(["Alex-phone", "Alex-phone", "Unknown"]):
        wan.apply([DeviceStats(mac=B, host=host, kind="", rx=i * 1000, tx=0, curr_rx=0, curr_tx=0)],
                  link_max_bytes_s=10**9)
    assert wan.names() == {B: ["Alex-phone"]}


# --- people ---------------------------------------------------------------------------------


def test_adding_a_person_keeps_every_note_in_the_file(client, path) -> None:
    before = path.read_text()
    client.post("/people/add", data={"name": "Nour Ali", "limit": "", "limit_unit": "GB"})
    after = path.read_text()
    assert [ln for ln in after.splitlines() if ln not in before.splitlines()] == [
        '    "nour-ali": {label: "Nour Ali", quota: "household"}'
    ]
    assert all(ln in after for ln in before.splitlines())
    assert "Nour Ali" in _rows(client)


def test_a_limit_gives_someone_their_own_share(client, path) -> None:
    _use(client, Alex_phone=(B, 95 * GB))
    client.post("/people/alex/edit", data={"name": "Alex", "limit": "100", "limit_unit": "GiB"})
    quota = client.app.state.services.attribution(None, None).get("alex")
    assert quota.allocation == 100 * 1024**3 and quota.used == 95 * GB and quota.tone == "warn"
    assert "# everyone else counts to the pot" in path.read_text()

    client.post("/people/alex/edit", data={"name": "Alex", "limit": "", "limit_unit": "GiB"})
    assert client.app.state.services.attribution(None, None).get("alex").allocation == 0


def test_changing_a_limit_keeps_the_note_beside_it(client, path) -> None:
    client.post("/people/sam/edit", data={"name": "Sam", "limit": "250", "limit_unit": "GB"})
    assert _quotas(path)["quotas"]["sam"] == {"label": "Sam", "allocation": "250 GB"}
    for note in ("# watch a full period first", "# has their own", "# the pot is"):
        assert note in path.read_text()
    assert "${HOOK:-s3cret}" in path.read_text()


def test_a_new_limit_can_warn_again(client) -> None:
    s = client.app.state.services
    period = s.quota_periods.add(start_date="2026-12-18", limit_bytes=400 * GB)
    s.quota_periods.set_quota_alerted(period, "sam", 100)
    client.post("/people/sam/edit", data={"name": "Sam", "limit": "400", "limit_unit": "GB"})
    assert s.quota_periods.alerted_quotas(period) == {"sam": 100}  # nothing changed
    client.post("/people/sam/edit", data={"name": "Sam", "limit": "500", "limit_unit": "GB"})
    assert s.quota_periods.alerted_quotas(period) == {}


def test_renaming_a_person_keeps_their_devices(client) -> None:
    _use(client, Server=(A, GB))
    client.post("/people/sam/edit", data={"name": "Samir", "limit": "400", "limit_unit": "GB"})
    assert _rows(client)["Samir"] == GB


def test_removing_a_person_frees_their_devices(client, path) -> None:
    _use(client, Server=(A, 20 * GB))
    _download(client, "alex")
    client.post("/people/alex/delete")
    assert "alex" not in _quotas(path)["people"]
    assert "Alex-phone" not in _quotas(path)["devices"]
    assert _rows(client) == {"Sam": 20 * GB, "Robin": 0}
    client.post("/people/add", data={"name": "Alex"})
    assert _rows(client)["Alex"] == 10 * GB  # the mark on the download was kept


def test_the_last_person_can_go(client) -> None:
    for key in ("sam", "alex", "robin"):
        assert client.post(f"/people/{key}/delete").status_code == 200
    assert client.app.state.services.config.quotas.people == {}
    assert client.post("/people/add", data={"name": "Sam"}).status_code == 200


@pytest.mark.parametrize(("url", "data", "error"), [
    ("/people/add", {"name": " "}, "name"),
    ("/people/add", {"name": "SAM"}, "taken"),
    ("/people/add", {"name": "Nour", "limit": "lots", "limit_unit": "GB"}, "share"),
    ("/people/sam/edit", {"name": "Alex"}, "taken"),
])
def test_a_form_that_makes_no_sense_changes_nothing(client, path, url, data, error) -> None:
    before = path.read_text()
    r = client.post(url, data=data, follow_redirects=False)
    assert r.headers["location"] == f"/internet?error={error}"
    assert "Nothing was changed" in client.get(r.headers["location"]).text
    assert path.read_text() == before


@pytest.mark.parametrize("name", ["نور", "Shared", "Household", 'A "b" # c: {d}', "<b>x</b>"])
def test_any_name_is_safe(client, name) -> None:
    client.post("/people/add", data={"name": name})
    cfg = client.app.state.services.config.quotas
    assert name in [cfg.person_name(k) for k in cfg.people]
    assert "shared" not in cfg.people and "household" not in cfg.people
    assert "<b>x" not in client.get("/ui/net-setup").text


def test_a_hand_edit_nobody_loaded_is_not_undone(client, path) -> None:
    path.write_text(path.read_text().replace("    robin:", "    nour: {quota: household}\n    robin:"))
    client.post("/people/add", data={"name": "Kim"})
    assert set(_quotas(path)["people"]) == {"sam", "alex", "robin", "nour", "kim"}


def test_a_limit_as_big_as_the_plan_says_so(client) -> None:
    client.app.state.services.quota_periods.add(
        start_date=_dt.date.today().isoformat(), limit_bytes=400 * 1024**3)
    assert client.get("/ui/net-setup").text.count("Close to the whole plan") == 1


# --- the limit of a shared pot --------------------------------------------------------------


def test_the_household_limit_is_edited_on_the_page(client, path) -> None:
    client.app.state.services.quota_periods.add(start_date="2026-12-18", limit_bytes=800 * 1024**3)
    html = client.get("/ui/net-setup").text
    assert "Household, shared" in html and "/quota/household/limit" in html
    client.post("/quota/household/limit", data={"limit": "400", "limit_unit": "GiB"})
    assert _quotas(path)["quotas"]["household"] == {
        "label": "Household", "shared": True, "allocation": "400 GiB"}
    text = path.read_text()
    assert "# watch a full period first" in text and "${HOOK:-s3cret}" in text
    assert "400 GiB" in client.get("/ui/net-setup").text

    client.post("/quota/household/limit", data={"limit": "", "limit_unit": "GiB"})
    assert _quotas(path)["quotas"]["household"] == {"label": "Household", "shared": True}


@pytest.mark.parametrize("key, limit", [("household", "lots"), ("sam", "10"), ("nobody", "10")])
def test_a_limit_that_makes_no_sense_changes_nothing(client, path, key, limit) -> None:
    """``sam`` is one person's own quota: that limit belongs to the person's form."""
    before = path.read_text()
    r = client.post(f"/quota/{key}/limit", data={"limit": limit, "limit_unit": "GB"},
                    follow_redirects=False)
    assert r.status_code == 303 and path.read_text() == before


def test_a_pot_nobody_wrote_down_can_be_given_a_limit(client, path) -> None:
    path.write_text(path.read_text().replace("default_quota: household", "default_quota: home"))
    client.app.state.services.reload_config()
    client.post("/quota/home/limit", data={"limit": "50", "limit_unit": "GB"})
    assert _quotas(path)["quotas"]["home"] == {"shared": True, "allocation": "50 GB"}
