"""The Overview's panels: what needs a person, and what each job did in words."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from mediacore.audit import ActionRecord
from orchestrator.util import parse_bytes
from orchestrator.web.outcomes import outcome


class DummyWorker:
    def __init__(self, *a, **k) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def is_alive(self) -> bool:
        return True

    def healthy(self) -> bool:
        return True


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"audit:\n  state_dir: {tmp_path / 'state'}\nwebhook_secret: x\n")
    monkeypatch.setenv("ORCHESTRATOR_CONFIG", str(cfg))
    import orchestrator.app as appmod

    monkeypatch.setattr(appmod, "Worker", DummyWorker)
    with TestClient(appmod.app) as c:
        yield c


def _act(tool: str, result: str, detail: str = "", error: str | None = None) -> dict:
    return {"tool": tool, "action": "x", "result": result, "error": error,
            "after": json.dumps({"detail": detail})}


@pytest.mark.parametrize("actions, text", [
    ([_act("mkvprune", "ok", "dropped 1 audio track(s) [fre]")], "Removed 1 French audio track"),
    ([_act("mkvprune", "ok", "dropped 2 foreign sub(s) [fre, spa]")],
     "Removed 2 French and Spanish subtitle tracks"),
    ([_act("mkvprune", "ok", "remux → mkv; re-encode 2 audio track(s) [aac, opus] → AC-3")],
     "Repackaged as MKV, converted AAC and Opus audio to AC-3"),
    ([_act("mkvprune", "skip", "nothing to prune/re-encode"), _act("ledger", "ok", "1 GB")],
     "Nothing to change"),
    ([_act("seasonal-shift", "ok", "A - S04E19 - B.mkv -> A - S01E85 - B.mkv")],
     "Renumbered to S01E85"),
    ([_act("mkvprune", "ok", "something new")], "Something new"),
])
def test_outcomes_read_as_words(actions, text) -> None:
    assert outcome(actions) == (text, False)


def test_a_step_that_later_worked_is_not_a_failure() -> None:
    failed = _act("mkvprune", "fail", error="disk went away")
    assert outcome([failed]) == ("Failed: disk went away", True)
    assert outcome([failed, _act("mkvprune", "ok", "remux → mkv")]) == ("Repackaged as MKV", False)


def test_nothing_wrong_means_no_attention_panel(client) -> None:
    assert client.get("/ui/ov-attention").text.strip() == ""


def test_a_failed_job_can_be_retried_from_the_overview(client) -> None:
    queue = client.app.state.services.queue
    job = queue.enqueue("arr_event", {}, label="Glass <Mountain>")
    queue.db.execute("UPDATE jobs SET status='dead', attempts=3, error='no luck' WHERE id=?", (job,))
    queue.db.commit()
    html = client.get("/ui/ov-attention").text
    assert "1 thing needs attention" in html and "Glass &lt;Mountain&gt; failed" in html
    assert "Tried 3 times. no luck" in html

    r = client.post(f"/jobs/{job}/retry", headers={"referer": "http://testserver/"},
                    follow_redirects=False)
    assert r.headers["location"] == "/"
    assert queue.get(job).status == "queued"


@pytest.mark.parametrize("referer", ["https://evil.example//evil.example", "https://x/other", ""])
def test_a_crafted_referer_never_decides_the_redirect(client, referer) -> None:
    r = client.post("/worker/pause", headers={"referer": referer}, follow_redirects=False)
    assert r.headers["location"] == "/jobs"


def test_the_running_job_shows_however_long_the_queue_is(client) -> None:
    queue = client.app.state.services.queue
    running = queue.enqueue("arr_event", {}, label="Running one")
    queue.claim_next()
    queue.set_progress(running, 40, "writing")
    for n in range(120):
        queue.enqueue("arr_event", {}, label=f"Waiting {n}")
    html = client.get("/ui/ov-now").text
    assert "Running one" in html and "40%" in html and "118 more" in html
    assert "Working, 120 waiting" in client.get("/ui/ov-state").text


def test_recent_shows_a_title_once_with_its_latest_run(client) -> None:
    services = client.app.state.services
    for detail in ("dropped 1 audio track(s) [fre]", "remux → mkv"):
        job = services.queue.enqueue("arr_event", {}, label="Night Ferry")
        services.queue.claim_next()
        services.audit.record(ActionRecord("mkvprune", "prune", "ok", job_id=job,
                                           after={"detail": detail}))
        services.queue.mark_done(job)
    html = client.get("/ui/ov-recent").text
    assert html.count("Night Ferry") == 1 and "Repackaged as MKV" in html


@pytest.mark.parametrize("text, size", [
    ("1,5 GB", 1_500_000_000), ("1,500 GB", 1_500_000_000_000), ("1,234.5 KB", 1_234_500),
    ("400 GiB", 400 * 1024**3), ("1.2.3 GB", 0),
])
def test_a_decimal_comma_is_not_a_thousands_separator(text, size) -> None:
    assert parse_bytes(text) == size
