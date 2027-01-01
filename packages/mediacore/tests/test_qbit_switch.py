from __future__ import annotations

import pytest
from mediacore.qbit import QbitClient


class _Answer:
    def __init__(self, code: int) -> None:
        self.status_code, self.ok, self.text = code, code < 400, ""


@pytest.mark.parametrize(("codes", "asked", "ok"), [
    ([200], ["stop"], True),
    ([404, 200], ["stop", "pause"], True),  # before qBittorrent 5
    ([403, 200], ["stop", "stop"], True),  # the session had expired
    ([500], ["stop"], False),
])
def test_stop_works_on_old_and_new_versions(monkeypatch, codes, asked, ok) -> None:
    client, seen, left = QbitClient("http://q", "u", "p"), [], list(codes)

    def post(url, data=None, timeout=None):
        if url.endswith("/login"):
            return _Answer(204)
        seen.append(url.rsplit("/", 1)[1])
        assert data == {"hashes": "ab"}
        return _Answer(left.pop(0))

    monkeypatch.setattr(client.session, "post", post)
    assert client.stop("AB") is ok
    assert seen == asked


PREFS = {"dl_limit": 0, "up_limit": 500, "alt_dl_limit": 2000, "alt_up_limit": 100, "scheduler_enabled": True,
         "scheduler_days": 0, "schedule_from_hour": 14, "schedule_from_min": 0, "schedule_to_hour": 8, "schedule_to_min": 30}


@pytest.mark.parametrize(("mode", "prefs", "said"), [
    (1, PREFS, {"slow": True, "down": 2000, "up": 100, "until": "08:30"}),
    (0, PREFS, {"slow": False, "down": 0, "up": 500, "until": "14:00"}),
    (1, PREFS | {"scheduler_enabled": False}, {"slow": True, "down": 2000, "up": 100, "until": None}),
    (0, PREFS | {"scheduler_days": 2}, {"slow": False, "down": 0, "up": 500, "until": None}),
    (None, PREFS, None),
    (1, None, None),
])
def test_the_speed_in_use_and_when_it_changes(monkeypatch, mode, prefs, said) -> None:
    client = QbitClient("http://q", "u", "p")
    monkeypatch.setattr(client, "_get", lambda path, params: mode if path.endswith("Mode") else prefs)
    assert client.speed() == said
