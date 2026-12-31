from __future__ import annotations

import json

import pytest
from mediacore.docker_status import DockerStatusClient, ImageStatus, _compute_stats

_SAMPLE = [
    {"Names": ["/radarr"], "State": "running", "Status": "Up 21 hours"},
    {"Names": ["/ntfy"], "State": "running", "Status": "Up 21 hours (healthy)"},
    {"Names": ["/yamtrack"], "State": "running", "Status": "Up 21 hours (unhealthy)"},
    {"Names": ["/booting"], "State": "running", "Status": "Up 2 seconds (health: starting)"},
    {"Names": ["/oldjob"], "State": "exited", "Status": "Exited (0) 3 hours ago"},
]


def test_parse_state_and_health() -> None:
    by_name = {c.name: c for c in (DockerStatusClient._parse(c) for c in _SAMPLE)}
    assert by_name["radarr"].up and by_name["radarr"].health is None
    assert by_name["ntfy"].health == "healthy"
    assert by_name["yamtrack"].health == "unhealthy"
    assert by_name["booting"].health == "starting"
    assert not by_name["oldjob"].up


def test_containers_sorted_and_parsed(monkeypatch) -> None:
    client = DockerStatusClient("/nonexistent.sock")
    monkeypatch.setattr(client, "_get", lambda path: json.dumps(_SAMPLE).encode())
    cs = client.containers()
    assert cs is not None
    assert [c.name for c in cs] == sorted(c.name for c in cs)  # stable order
    assert len(cs) == 5


def test_containers_unreachable_returns_none(monkeypatch) -> None:
    client = DockerStatusClient("/nonexistent.sock")
    monkeypatch.setattr(client, "_get", lambda path: None)
    assert client.containers() is None


def test_containers_bad_json_returns_none(monkeypatch) -> None:
    client = DockerStatusClient("/nonexistent.sock")
    monkeypatch.setattr(client, "_get", lambda path: b"not json")
    assert client.containers() is None


def test_get_on_dead_socket_is_best_effort() -> None:
    # a real connect() to a missing socket must be swallowed (OSError -> None), never raised.
    client = DockerStatusClient("/no/such/docker.sock", timeout=0.5)
    assert client.containers() is None


def test_compute_stats() -> None:
    body = {
        "cpu_stats": {
            "cpu_usage": {"total_usage": 200},
            "system_cpu_usage": 2000,
            "online_cpus": 4,
        },
        "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
        "memory_stats": {"usage": 100, "limit": 1000, "stats": {"inactive_file": 40}},
    }
    # cpu delta 100 / sys delta 1000 * 4 cpus * 100 = 40.0%; mem 100-40 = 60 of 1000
    assert _compute_stats(body) == (40.0, 60, 1000)


def test_compute_stats_malformed_returns_none() -> None:
    assert _compute_stats({}) is None
    assert _compute_stats({"cpu_stats": {}, "precpu_stats": {}, "memory_stats": {}}) is None


def test_enrich_stats_fills_running_only(monkeypatch) -> None:
    client = DockerStatusClient("/x.sock")
    monkeypatch.setattr(client, "stats", lambda cid: (12.5, 500, 1000))
    from mediacore.docker_status import ContainerStatus

    running = ContainerStatus("a", "running", "Up", None, True, id="a1")
    stopped = ContainerStatus("b", "exited", "Exited", None, False, id="b1")
    client.enrich_stats([running, stopped])
    assert running.cpu_pct == 12.5 and running.mem_used == 500
    assert stopped.cpu_pct is None  # stopped containers are skipped


def test_image_updates(monkeypatch) -> None:
    """One container per case; the daemon's answers are keyed by path."""
    refs = {
        "behind": "reg.io/a/behind", "current": "current:1", "pinned": "pinned:1@sha256:p",
        "built": "built:latest", "private": "private:latest",
    }
    answers: dict[str, object] = {
        "/containers/json?all=1": [
            {"Names": [f"/{n}"], "Id": n, "ImageID": f"sha256:{n}", "Image": "sha256:moved",
             "Labels": {"com.docker.compose.project": "stack"}}
            for n in refs
        ],
        "/distribution/reg.io/a/behind:latest/json": {"Descriptor": {"digest": "sha256:new"}},
        "/distribution/current:1/json": {"Descriptor": {"digest": "sha256:cur"}},
    }
    local = {"behind": ["reg.io/a/behind@sha256:old"], "current": ["x@sha256:0", "x@sha256:cur"],
             "pinned": ["pinned@sha256:p"], "built": [], "private": ["private@sha256:z"]}
    for n, ref in refs.items():
        answers[f"/containers/{n}/json"] = {"Config": {"Image": ref}}
        answers[f"/images/sha256:{n}/json"] = {"RepoDigests": local[n]}

    def get(path, *, timeout=None):
        return json.dumps(answers[path]).encode() if path in answers else None

    client = DockerStatusClient("/nonexistent.sock")
    monkeypatch.setattr(client, "_get", get)
    got = client.image_updates(retry_after=0)
    assert got is not None
    assert {i.name: i.update for i in got} == {
        "behind": True, "current": False, "pinned": False, "built": False, "private": None
    }
    assert got[0].image == "reg.io/a/behind" and got[0].project == "stack"

    monkeypatch.setattr(client, "_get", lambda path, *, timeout=None: None)
    assert client.image_updates() is None


@pytest.mark.parametrize(
    ("answers", "expected"),
    [([None, True], True), ([None, None, True], None)],
    ids=["second try works", "only one more try"],
)
def test_image_updates_asks_again_once(monkeypatch, answers, expected) -> None:
    asked: list[str] = []
    left = {"flaky": list(answers), "fine": [False]}

    def status(c):
        asked.append(c["Id"])
        return ImageStatus(c["Id"], "x", "", "", left[c["Id"]].pop(0))

    client = DockerStatusClient("/nonexistent.sock")
    monkeypatch.setattr(client, "_json", lambda path: [{"Id": "flaky"}, {"Id": "fine"}])
    monkeypatch.setattr(client, "_image_status", status)
    got = client.image_updates(retry_after=0)
    assert got is not None and {i.name: i.update for i in got} == {"flaky": expected, "fine": False}
    assert sorted(asked) == ["fine", "flaky", "flaky"]


def test_image_updates_does_not_retry_when_nothing_answered(monkeypatch) -> None:
    asked = []
    client = DockerStatusClient("/nonexistent.sock")
    monkeypatch.setattr(client, "_json", lambda path: [{"Id": "a"}, {"Id": "b"}])
    monkeypatch.setattr(
        client, "_image_status",
        lambda c: asked.append(c) or ImageStatus(c["Id"], "x", "", "", None),
    )
    client.image_updates(retry_after=0)
    assert len(asked) == 2
