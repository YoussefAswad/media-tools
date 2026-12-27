"""Activity: failed first, then now and next, then what finished, in words."""

from __future__ import annotations

import datetime as _dt

import pytest
from fastapi.testclient import TestClient
from mediacore.audit import ActionRecord
from orchestrator.web.outcomes import did, step_text, would_do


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


@pytest.fixture()
def services(client):
    return client.app.state.services


def _finished(services, label: str, result: str = "ok", detail: str = "remux → mkv",
              error: str | None = None) -> str:
    job = services.queue.enqueue("arr_event", {"app": "radarr"}, label=label)
    services.queue.claim_next()
    services.audit.record(ActionRecord("mkvprune", "prune", result, job_id=job, error=error,
                                       after={"detail": detail}))
    services.queue.mark_done(job)
    return job


def _set(services, job: str, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    services.queue.db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job))
    services.queue.db.commit()


def test_nothing_failed_takes_no_space(client) -> None:
    assert client.get("/ui/failed").text.strip() == ""


def test_failed_jobs_say_why_and_can_be_tried_again(client, services) -> None:
    for name in ("One", "Two"):
        job = services.queue.enqueue("arr_event", {}, label=name)
        _set(services, job, status="dead", attempts=3, error=f"<{name}> broke")
    html = client.get("/ui/failed").text
    assert "2 failed" in html and "Tried 3 times. &lt;One&gt; broke" in html
    assert "Try all again" in html
    client.post("/jobs/retry-dead")
    assert client.get("/ui/failed").text.strip() == ""


def test_a_cancelled_job_is_history_and_not_a_failure(client, services) -> None:
    job = services.queue.enqueue("arr_event", {}, label="Changed My Mind")
    client.post(f"/jobs/{job}/cancel")
    assert client.get("/ui/failed").text.strip() == ""
    assert "Cancelled" in client.get("/ui/history").text


def test_waiting_jobs_come_in_the_order_they_will_run_and_a_long_queue_is_cut(client, services) -> None:
    for n in range(14):
        services.queue.enqueue("arr_event", {}, label=f"Film {n:02d}")
    html = client.get("/ui/active").text
    assert html.index("Film 00") < html.index("Film 01")
    assert "Film 13" not in html and "4 more waiting" in html
    assert "Film 13" in client.get("/ui/active", params={"q": "Film 13"}).text


def test_a_job_held_back_says_until_when(client, services) -> None:
    later = _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=30)
    retry = services.queue.enqueue("arr_event", {}, label="Retry")
    _set(services, retry, attempts=2, not_before=later.isoformat())
    assert f"Failed 2 times, trying again at {later:%H:%M}" in client.get("/ui/active").text
    _set(services, retry, attempts=0)
    assert f"On hold until {later:%H:%M}" in client.get("/ui/active").text
    client.cookies.set("tz", "Asia/Tokyo")
    assert f"{later + _dt.timedelta(hours=9):%H:%M}" in client.get("/ui/active").text


def test_history_narrows_by_what_happened(client, services) -> None:
    _finished(services, "Repackaged")
    _finished(services, "Untouched", "skip", "nothing to prune/re-encode")
    _finished(services, "Half Done", "fail", "", "disk went away")
    def names(**params) -> set[str]:
        html = client.get("/ui/history", params=params).text
        return {n for n in ("Repackaged", "Untouched", "Half Done") if f">{n}<" in html}
    assert len(names()) == 3
    assert names(result="changed") == {"Repackaged"}
    assert names(result="problem") == {"Half Done"}


def test_history_pages(client, services) -> None:
    for n in range(30):
        _finished(services, f"Film {n:02d}")
    first = client.get("/ui/history").text
    assert "1 to 25 of 30" in first
    second = client.get("/ui/history", params={"page": 2}).text
    assert second.count("<li>") == 5 and first.count("<li>") == 25


def test_a_rerun_goes_by_the_files_name(client, services) -> None:
    job = _finished(services, "re-run Some Show - S01E02.mkv")
    page = client.get(f"/jobs/{job}").text
    assert "<h1>Some Show - S01E02</h1>" in page and "re-run" not in page
    assert "File clean-up" in page and "Repackaged as MKV" in page
    assert client.get("/jobs/nope").status_code == 404


@pytest.mark.parametrize("tool, result, detail, text", [
    ("quality-check", "ok", "no findings", "No problems found"),
    ("quality-check", "ok", "findings: Too many audio tracks (3 > 2)",
     "Found: Too many audio tracks (3 > 2)"),
    ("seasonal-shift", "skip", "no offset config for show", "This show keeps its numbers"),
    ("mkvprune", "ok", "dropped 1 audio track(s) [fre]", "Removed 1 French audio track"),
    ("ledger", "ok", "↓671.38 MB ↑18.50 MB", "↓671.38 MB ↑18.50 MB"),
    ("mkvprune", "skip", "", "Skipped"),
])
def test_each_step_reads_as_words(tool, result, detail, text) -> None:
    assert step_text({"tool": tool, "action": "x", "result": result, "error": None,
                      "after": f'{{"detail": "{detail}"}}'}) == text


def test_the_library_says_what_would_happen_and_what_did() -> None:
    summary = "re-encode 1 audio track(s) [aac] → AC-3; dropped 2 foreign sub(s) [fre, spa]"
    assert would_do(summary) == "Convert AAC audio to AC-3, remove 2 French and Spanish subtitle tracks"
    assert did(summary).startswith("Converted AAC audio")
    assert would_do("") == ""
