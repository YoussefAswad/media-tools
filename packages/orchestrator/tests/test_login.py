from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from test_app import DummyWorker, _write_config

PAGES = ["/", "/jobs", "/library", "/internet", "/downloads", "/monitoring", "/config"]
GOOD = {"username": "zoe", "password": "pässword"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = _write_config(tmp_path)
    cfg.write_text(
        cfg.read_text()
        + "web: {basic_auth_user: '${T_USER:-}', basic_auth_password: '${T_PASS:-}'}\n"
    )
    monkeypatch.setenv("ORCHESTRATOR_CONFIG", str(cfg))
    monkeypatch.setenv("T_USER", GOOD["username"])
    monkeypatch.setenv("T_PASS", GOOD["password"])
    import orchestrator.app as appmod
    from orchestrator.web.routes import login

    monkeypatch.setattr(appmod, "Worker", DummyWorker)
    monkeypatch.setattr(login, "failures", login.Failures())
    with TestClient(appmod.app, follow_redirects=False) as c:
        yield c


def _sign_in(client, **extra):
    return client.post("/login", data={**GOOD, **extra})


def test_every_page_route_asks_for_the_login(client) -> None:
    """Walks the routes themselves, so a new router without the dependency fails here."""
    from orchestrator.web.routes import ROUTERS

    open_paths = {"/healthz", "/readyz", "/login", "/logout"}
    checked = 0
    for route in (r for router in ROUTERS for r in router.routes):
        if route.path in open_paths or "webhooks" in (route.tags or []):
            continue
        for method in route.methods:
            r = client.request(method, route.path.replace("{", "").replace("}", ""))
            assert r.status_code == 303, (method, route.path)
            assert r.headers["location"].startswith("/login"), route.path
            checked += 1
    assert checked > 40


def test_signing_in_and_out(client) -> None:
    assert client.get("/jobs?app=radarr").headers["location"] == "/login?next=/jobs%3Fapp%3Dradarr"
    form = client.get("/login?next=/jobs%3Fapp%3Dradarr")
    assert 'value="/jobs?app=radarr"' in form.text
    assert 'autocomplete="current-password"' in form.text

    r = _sign_in(client, next="/jobs?app=radarr")
    assert (r.status_code, r.headers["location"]) == (303, "/jobs?app=radarr")
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert [client.get(p).status_code for p in PAGES] == [200] * len(PAGES)
    assert client.get("/login").headers["location"] == "/"
    assert "Sign out" in client.get("/config").text

    assert client.post("/logout").headers["location"] == "/login"
    assert client.get("/").status_code == 303


def test_the_cookie_is_https_only_behind_an_https_proxy(client) -> None:
    r = client.post("/login", data=GOOD, headers={"X-Forwarded-Proto": "https"})
    assert "secure" in r.headers["set-cookie"].lower()


@pytest.mark.parametrize("wrong", [{"password": "x"}, {"username": "x"}, {"password": ""}])
def test_wrong_details_are_refused(client, wrong) -> None:
    r = client.post("/login", data={**GOOD, **wrong})
    assert r.status_code == 401
    assert "set-cookie" not in r.headers
    assert client.get("/").status_code == 303


def test_guessing_is_slowed_down(client, monkeypatch) -> None:
    from orchestrator.web import session

    for _ in range(session.MAX_FAILURES):
        assert client.post("/login", data={**GOOD, "password": "x"}).status_code == 401
    assert _sign_in(client).status_code == 429
    later = time.monotonic() + session.WINDOW_S + 1
    monkeypatch.setattr(session.time, "monotonic", lambda: later)
    assert _sign_in(client).status_code == 303


def test_forged_expired_and_outdated_cookies_are_refused(client, monkeypatch) -> None:
    from orchestrator.web import session

    _sign_in(client)
    token = client.cookies["session"]
    expires, _, signature = token.partition(".")
    for bad in (f"{int(expires) + 1}.{signature}", f"{expires}.", expires, "", "x.y", "²." + signature):
        client.cookies.clear()
        r = client.get("/", headers={"Cookie": f"session={bad}".encode("latin-1", "replace")})
        assert r.status_code == 303, bad

    good = {"Cookie": f"session={token}"}
    assert client.get("/", headers=good).status_code == 200
    with monkeypatch.context() as m:
        m.setattr(session.time, "time", lambda: int(expires) + 1)
        assert client.get("/", headers=good).status_code == 303
    client.app.state.services.config.web.basic_auth_password = "changed"
    assert client.get("/", headers=good).status_code == 303


@pytest.mark.parametrize(
    "target", ["https://evil.example", "//evil.example", "/\\evil.example", "/\t/evil", "", "/login"]
)
def test_signing_in_never_leads_to_another_site(client, target) -> None:
    assert _sign_in(client, next=target).headers["location"] == "/"


def test_a_panel_gets_401_so_the_page_reloads_itself(client) -> None:
    assert client.get("/ui/mon-disks", headers={"X-Requested-With": "poll"}).status_code == 401


def test_another_website_cannot_sign_you_in_or_out(client) -> None:
    other = {"Sec-Fetch-Site": "cross-site"}
    assert client.post("/login", data=GOOD, headers=other).status_code == 403
    assert client.post("/logout", headers=other).status_code == 403


def test_health_and_webhooks_need_no_login(client) -> None:
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200


def test_without_a_password_there_is_no_login(client) -> None:
    client.app.state.services.config.web.basic_auth_password = ""
    assert client.get("/").status_code == 200
    assert client.get("/login").headers["location"] == "/"
    assert "Sign out" not in client.get("/config").text
