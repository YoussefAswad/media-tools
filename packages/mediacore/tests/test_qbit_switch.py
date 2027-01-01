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
