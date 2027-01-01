"""The app at /next reads the same panels as the other pages, as data."""

from __future__ import annotations

import pytest
from orchestrator.web import deps
from orchestrator.web.routes import next_ui
from test_hub import client  # noqa: F401

PANELS = {
    "ov-state": "paused", "ov-attention": "items", "ov-now": "running", "ov-downloading": "running",
    "ov-upcoming": "rows", "ov-recent": "rows", "ov-watching": "rows", "ov-apps": "rows", "ov-internet": "v",
    "ov-server": "rows", "upcoming": "dated", "calendar": "cells", "worker": "paused", "failed": "jobs",
    "queue-stuck": "rows", "queue": "rows", "queue-paused": "rest", "active": "waiting", "history": "pager",
}


@pytest.mark.parametrize("panel", PANELS)
def test_every_panel_the_app_reads_is_also_data(client, panel) -> None:  # noqa: F811
    r = client.get(f"/ui/{panel}", headers={"accept": "application/json"})
    assert r.status_code == 200 and PANELS[panel] in r.json()
    assert client.get(f"/ui/{panel}").headers["content-type"].startswith("text/html")


def test_the_page_is_served_for_every_tab_and_says_when_it_is_not_built(client, tmp_path, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(next_ui, "NEXT_DIR", tmp_path)
    assert client.get("/next").status_code == 404
    (tmp_path / "index.html").write_text("<p>app</p>")
    for path in ("/next", "/next/activity"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert deps.NEXT_DIR.name == "next"
