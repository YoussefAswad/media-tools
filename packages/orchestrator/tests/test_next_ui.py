"""The app reads the same panels as the other pages, as data."""

from __future__ import annotations

import pytest
from mediacore.audit import ActionRecord
from orchestrator.web import deps
from test_hub import client  # noqa: F401

PANELS = {
    "ov-state": "paused", "ov-attention": "items", "ov-now": "running", "ov-downloading": "running",
    "ov-upcoming": "rows", "ov-recent": "rows", "ov-watching": "rows", "ov-apps": "rows", "ov-internet": "v",
    "ov-server": "rows", "upcoming": "dated", "calendar": "cells", "worker": "paused", "failed": "jobs",
    "queue-stuck": "rows", "queue": "rows", "queue-paused": "rest", "active": "waiting", "history": "pager",
    "library": "matching", "library-summary": "c", "net-total": "v", "net-people": "sums", "net-downloads": "targets",
    "net-setup": "pots", "net-periods": "units", "ledger": "pager", "history-use": "enabled", "config-schema": "sections",
    "mon-alerts": "alerts", "mon-disks": "disks", "mon-system": "rows", "mon-smart": "rows", "mon-backups": "enabled",
    "mon-containers": "bad", "mon-wan": "today", "mon-events": "events",
}
DATA = {"accept": "application/json"}


@pytest.mark.parametrize("panel", PANELS)
def test_every_panel_the_app_reads_is_also_data(client, panel) -> None:  # noqa: F811
    r = client.get(f"/ui/{panel}", headers={"accept": "application/json"})
    assert r.status_code == 200 and PANELS[panel] in r.json()
    assert client.get(f"/ui/{panel}").headers["content-type"].startswith("text/html")


PAGES = ("/", "/jobs", "/library", "/internet", "/monitoring", "/config", "/upcoming", "/downloads")


def test_the_app_is_at_every_address_and_the_old_pages_are_one_setting_away(client, tmp_path, monkeypatch) -> None:  # noqa: F811
    assert "topbar" in client.get("/").text, "not built: the templates"
    (tmp_path / "index.html").write_text("<p>app</p>")
    monkeypatch.setattr(deps, "NEXT_DIR", tmp_path)
    for path in PAGES:
        r = client.get(path)
        assert r.text == "<p>app</p>" and r.headers["cache-control"] == "no-cache" and r.headers["vary"] == "Accept"
        assert client.get(path, headers=DATA).headers["content-type"] == "application/json"
    monkeypatch.setattr(client.app.state.services.config.web, "classic", True)
    assert all("topbar" in client.get(path).text for path in PAGES)


def test_the_address_from_the_trial_leads_to_the_page(client) -> None:  # noqa: F811
    for old, new in (("/next", "/"), ("/next/activity", "/jobs"), ("/next/settings", "/config"), ("/next/gone", "/")):
        assert client.get(old, follow_redirects=False).headers["location"] == new


@pytest.mark.parametrize("path,key", [("library", "roots"), ("internet", "default_iec"), ("downloads", "kinds"), ("config", "raw")])
def test_the_pages_themselves_are_also_data(client, path, key) -> None:  # noqa: F811
    assert key in client.get(f"/{path}", headers=DATA).json()
    assert client.get(f"/{path}").headers["content-type"].startswith("text/html")


def test_a_refused_form_says_why_to_the_app(client) -> None:  # noqa: F811
    for url, form in (("/quota/renew", {"limit": "a lot"}), ("/people/add", {"name": " "})):
        r = client.post(url, data=form, headers=DATA, follow_redirects=False)
        assert r.status_code == 400 and "Nothing was changed" in r.json()["detail"]
        assert client.post(url, data=form, follow_redirects=False).headers["location"].startswith("/internet?error=")
    r = client.post("/config", data={"raw": "web: ["}, headers=DATA)
    assert r.status_code == 400 and r.json()["error"]


def test_a_pull_asks_everything_again_and_names_the_installed_app(client, tmp_path, monkeypatch) -> None:  # noqa: F811
    asked = client.arrs["sonarr"].asked
    client.get("/ui/queue", headers=DATA)
    assert client.post("/refresh", headers=DATA).json() == {"app": None}
    client.get("/ui/queue", headers=DATA)
    assert client.arrs["sonarr"].asked == asked + 2
    (tmp_path / "index.html").write_text('<script src="/next-assets/index-Ab1.js"></script>')
    monkeypatch.setattr(deps, "NEXT_DIR", tmp_path)
    assert client.post("/refresh", headers=DATA).json() == {"app": "/next-assets/index-Ab1.js"}


def test_one_choice_of_unit_for_every_page(client) -> None:  # noqa: F811
    client.cookies.set("units", "iec")
    assert client.get("/ui/mon-disks", headers=DATA).json()["iec"] is True
    assert "1.91 MiB/s" in client.get("/ui/speed").json()["text"]
    client.cookies.set("units", "si")
    assert client.get("/ui/net-total", headers=DATA).json()["iec"] is False


def test_episodes_done_together_are_one_line(client, tmp_path) -> None:  # noqa: F811
    s = client.services
    last = tmp_path / "Paper Boats.mkv"
    last.write_bytes(b"x")
    for label in ("Glass Mountain - S03E01", "Glass Mountain - S03E02", "Paper Boats (2026)"):
        job = s.queue.enqueue("webhook", {"app": "radarr", "payload": {}}, label=label)
        s.audit.record(ActionRecord(job_id=job, tool="quality-check", action="check", path=str(last), result="ok"))
        s.queue.mark_done(job)
    film, show = client.get("/ui/ov-recent", headers=DATA).json()["rows"]
    assert (film["label"], film["many"]) == ("Paper Boats (2026)", False)
    assert show["label"] == "Glass Mountain" and show["text"].startswith("2 episodes")
    assert client.get(f"/ui/jobs/{job}", headers=DATA).json()["again"] == {"app": "radarr", "path": str(last)}
    last.unlink()
    assert client.get(f"/ui/jobs/{job}", headers=DATA).json()["again"] is None
