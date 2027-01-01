"""Downloads, what airs next, who is watching, and the app links."""

from __future__ import annotations

import datetime as _dt
import re
import time

import pytest
from fastapi.testclient import TestClient
from orchestrator import hub as hubmod
from orchestrator.hub import movies_ahead, shows_ahead
from orchestrator.web.routes.hub import away, time_left

GB = 1_000_000_000
PACK, FILM, BAD = "A" * 40, "B" * 40, "C" * 40


def _episode(n: int, **kw) -> dict:
    return {"id": 100 + n, "downloadId": PACK, "seriesId": 7, "seasonNumber": 3, "size": 20 * GB,
            "sizeleft": 20 * GB, "status": "paused", "trackedDownloadState": "downloading",
            "trackedDownloadStatus": "ok", "series": {"title": "Glass Mountain"},
            "episode": {"episodeNumber": n}, **kw}


def _film(**kw) -> dict:
    return {"id": 5, "downloadId": FILM, "movieId": 9, "size": 10 * GB, "sizeleft": 4 * GB,
            "status": "downloading", "trackedDownloadState": "downloading",
            "trackedDownloadStatus": "ok", "movie": {"title": "Paper <Boats>", "year": 2026}, **kw}


STUCK = _episode(4, id=400, downloadId=BAD, sizeleft=0, status="completed",
                 trackedDownloadState="importPending", trackedDownloadStatus="warning",
                 statusMessages=[{"title": "x", "messages": ["No files found are eligible"]}])


class Arr:
    def __init__(self, rows=(), calendar=(), titles=()) -> None:
        self.rows, self._calendar, self._titles = list(rows), list(calendar), list(titles)
        self.replaced: list[int] = []
        self.asked = 0
        self.timeout = 0.0

    def queue(self):
        self.asked += 1
        return self.rows

    def calendar(self, start, end, every=False):
        return self._calendar

    def titles(self):
        return self._titles

    def title(self, item_id):
        return next(t for t in self._titles if t["id"] == item_id)

    def episodes(self, series_id, season):
        return []

    def replace_download(self, queue_id):
        self.replaced.append(queue_id)

    def picture(self, item_id, name):
        return b"jpeg" if item_id == 7 else None


class Qbit:
    def __init__(self, torrents=None, ok=True) -> None:
        self._torrents, self.ok, self.calls = torrents or {}, ok, []

    def torrents(self):
        return self._torrents

    def start(self, h):
        self.calls.append(("start", h))
        return self.ok

    def stop(self, h):
        self.calls.append(("stop", h))
        return self.ok

    def speed(self):
        return {"slow": True, "down": 2_000_000, "up": 100_000, "until": "08:00"} if self.ok else None

    def set_slow(self, slow):
        self.calls.append(("slow", slow))
        return self.ok


class DummyWorker:
    def __init__(self, *a, **k) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"""
audit: {{state_dir: {tmp_path / 'state'}}}
webhook_secret: x
arr:
  sonarr: {{base_url: "http://s", api_key: k}}
  radarr: {{base_url: "http://r", api_key: k}}
apps:
  - {{name: Sonarr, url: "https://sonarr.example.com", container: sonarr}}
  - {{name: Photo Box, url: "http://photos.example.com"}}
""")
    monkeypatch.setenv("ORCHESTRATOR_CONFIG", str(cfg))
    import orchestrator.app as appmod

    monkeypatch.setattr(appmod, "Worker", DummyWorker)
    arrs = {"sonarr": Arr([_episode(1), _episode(2)]), "radarr": Arr([_film()])}
    monkeypatch.setattr(hubmod, "client_for", lambda app, inst: arrs[app])
    with TestClient(appmod.app, follow_redirects=False) as c:
        c.services = c.app.state.services
        c.services.qbit = Qbit()
        c.arrs = arrs
        yield c


def test_a_season_pack_is_one_download(client) -> None:
    pack, film = client.services.hub.downloads()
    assert (pack.title, pack.episodes, pack.state) == ("Glass Mountain S03", 2, "paused")
    assert (film.title, film.pct, film.state) == ("Paper <Boats> (2026)", 60.0, "running")


@pytest.mark.parametrize(("seen", "left", "state"), [
    ("stoppedDL", 1, "paused"), ("pausedDL", 1, "paused"), ("downloading", 1, "running"),
    ("stalledDL", 1, "stalled"), ("queuedDL", 1, "waiting"), ("stoppedUP", 0, "done"),
])
def test_qbittorrent_knows_better_than_the_arr(client, seen, left, state) -> None:
    client.services.qbit = Qbit({FILM.lower(): {
        "state": seen, "size": 8 * GB, "amount_left": left * GB, "eta": 8_640_000}})
    film = client.services.hub.find(FILM)
    assert (film.state, film.size, film.eta_s) == (state, 8 * GB, None)


def test_the_queue_page_says_what_a_resume_costs(client) -> None:
    paused = client.get("/ui/queue-paused").text
    assert "1 paused, 20 GB to download" in paused and "2 episodes, 20 GB" in paused
    assert "Download Glass Mountain S03? It uses 20 GB" in paused
    running = client.get("/ui/queue").text
    assert "Paper &lt;Boats&gt; (2026)" in running and "60% of 10 GB" in running
    assert "Glass" not in running
    assert client.get("/ui/queue-paused?q=boats").text.strip() == ""
    assert "No running download matches" in client.get("/ui/queue?app=sonarr").text
    assert "<strong>Paper &lt;Boats&gt; (2026)</strong> 60%. 1 paused" in client.get("/ui/ov-downloading").text


def test_the_answer_is_shared_between_panels(client) -> None:
    for _ in range(5):
        client.get("/ui/queue")
    assert client.arrs["sonarr"].asked == 1


def test_an_arr_that_is_down_is_named_and_asked_once(client, monkeypatch) -> None:
    def down():
        client.arrs["sonarr"].asked += 1
        raise OSError("no route")

    monkeypatch.setattr(client.arrs["sonarr"], "queue", down)
    for _ in range(3):
        html = client.get("/ui/queue").text
    assert "Sonarr is not answering." in html and "Paper" in html
    assert client.arrs["sonarr"].asked == 1


def test_start_and_stop_only_touch_what_is_in_the_queue(client) -> None:
    assert client.post(f"/queue/{PACK}/start").headers["location"] == "/jobs"
    assert client.post(f"/queue/{FILM}/stop").status_code == 303
    assert client.post(f"/queue/{'D' * 40}/start").status_code == 303
    assert client.services.qbit.calls == [("start", PACK.lower()), ("stop", FILM.lower())]


def test_a_refusal_is_told(client) -> None:
    client.services.qbit = Qbit(ok=False)
    r = client.post(f"/queue/{PACK}/start")
    assert r.status_code == 502 and "qBittorrent did not accept it" in r.text


def test_a_change_from_another_website_is_refused(client) -> None:
    r = client.post(f"/queue/{PACK}/start", headers={"sec-fetch-site": "cross-site"})
    assert r.status_code == 403 and client.services.qbit.calls == []


def test_only_a_stuck_download_can_be_replaced(client) -> None:
    assert client.get("/ui/queue-stuck").text.strip() == ""
    client.post(f"/queue/{PACK}/replace")
    assert client.arrs["sonarr"].replaced == []
    client.arrs["sonarr"].rows.append(STUCK)
    client.services.hub.refresh()
    html = client.get("/ui/queue-stuck").text
    assert "Glass Mountain S03E04" in html and "No files found are eligible" in html
    assert "https://sonarr.example.com/activity/queue" in html
    client.post(f"/queue/{BAD}/replace")
    assert client.arrs["sonarr"].replaced == [400]


NOW = _dt.datetime.now(_dt.UTC)


def _airs(days: int, n: int = 1, series: int = 7, **kw) -> dict:
    return {"seriesId": series, "seasonNumber": 2, "episodeNumber": n, "hasFile": False,
            "airDateUtc": (NOW + _dt.timedelta(days=days)).isoformat(), "series": {"title": f"Show {series}"}, **kw}


def test_each_show_appears_once_with_its_next_missing_episode() -> None:
    rows = shows_ahead([_airs(9, 2), _airs(2, 1), _airs(1, 9, hasFile=True), _airs(5, 1, 8)], [], lambda *_: [])
    assert [r.title for r in rows] == ["Show 7 S02E01", "Show 8 S02E01"]


def test_a_season_without_a_date_is_announced() -> None:
    def season(n, **stats):
        return {"seasonNumber": n, "monitored": True, "statistics": {"totalEpisodeCount": 1, **stats}}

    show = {"id": 7, "title": "Show", "monitored": True, "status": "continuing", "seasons": [
        season(0), season(1, previousAiring="2026-01-01"), season(2, nextAiring="2027-01-01"), season(3), season(4)]}
    # season 3 aired long ago, but its episodes are not wanted, so Sonarr's numbers say nothing
    episodes = {3: [{"monitored": False, "airDateUtc": "2025-01-01T00:00:00Z"}], 4: [{"monitored": True}]}
    rows = shows_ahead([], [show], lambda series, number: episodes[number])
    assert [(r.title, r.when) for r in rows] == [("Show S04", None)]
    assert shows_ahead([], [show | {"monitored": False}], lambda *_: [{"monitored": True}]) == []


def test_movies_show_their_next_release() -> None:
    today = _dt.date(2027, 1, 1)
    film = {"id": 9, "title": "Boats", "year": 2026, "monitored": True, "hasFile": False, "status": "inCinemas",
            "inCinemas": "2026-12-01T00:00:00Z", "physicalRelease": "2027-04-01T00:00:00Z",
            "digitalRelease": "2027-03-01T00:00:00Z"}
    [row] = movies_ahead([film], today)
    assert (row.what, row.when.date()) == ("Out to stream or buy", _dt.date(2027, 3, 1))
    [row] = movies_ahead([film | {"digitalRelease": None, "physicalRelease": None}], today)
    assert (row.what, row.when) == ("In cinemas now", None)
    assert movies_ahead([film | {"status": "released"}, film | {"hasFile": True}], today) == []


def test_the_coming_up_pages(client) -> None:
    client.arrs["sonarr"]._calendar = [_airs(3), _airs(-3, 1, 8), _airs(60, 1, 9)]
    html = client.get("/ui/ov-upcoming").text
    assert "Show 7 S02E01" in html and "in 3 days" in html and "in 9 weeks" in html
    assert "Show 8" not in html
    assert '/picture/sonarr/7/banner' in html and '/picture/sonarr/9/poster' in html
    assert "Show 7" not in client.get("/ui/upcoming?app=radarr").text
    assert "Coming up" in client.get("/upcoming").text


@pytest.mark.parametrize(("days", "text"), [
    (0, "today"), (1, "tomorrow"), (17, "in 17 days"), (47, "in 7 weeks"), (91, "in 3 months"), (273, "in 9 months")])
def test_how_far_away(days, text) -> None:
    assert away(days) == text


@pytest.mark.parametrize(("seconds", "text"), [
    (5, "1 min"), (250, "4 min"), (7500, "2 h 5 min"), (7200, "2 h"), (400_000, "5 days")])
def test_time_left(seconds, text) -> None:
    assert time_left(seconds) == text


def test_watching_now_is_hidden_when_nobody_is(client) -> None:
    class Jellyfin:
        sessions = ()

        def local(self, path):
            return path.replace("/media/", "/data/")

        def playing(self):
            return self.sessions

    client.services.jellyfin = Jellyfin()
    assert client.get("/ui/ov-watching").text.strip() == ""
    Jellyfin.sessions = [{"UserName": "Zoe", "DeviceName": "TV", "PlayState": {
        "PositionTicks": 6_000_000_000, "PlayMethod": "Transcode"}, "NowPlayingItem": {
        "Id": "ab1", "SeriesId": "cd2", "SeriesName": "Show", "ParentIndexNumber": 1, "IndexNumber": 4,
        "RunTimeTicks": 12_000_000_000}}]
    client.services.hub._playing.forget()
    html = client.get("/ui/ov-watching").text
    assert "Show S01E04" in html and "10 min left" in html and "Zoe on TV, converted while playing" in html
    assert "/picture/jellyfin/cd2/poster" in html


def test_the_time_left_is_right_from_the_first_second(client, monkeypatch) -> None:
    """A player that resumes says it is at the start for a few seconds."""
    from mediacore.jellyfin import JellyfinClient
    jellyfin, play = JellyfinClient("http://j", "k"), {"PositionTicks": 0}
    monkeypatch.setattr(jellyfin, "playing", lambda: [{"UserId": "u1", "PlayState": play, "NowPlayingItem": {
        "Id": "ab1", "Name": "Film", "RunTimeTicks": 12_000_000_000}}])
    asked = []
    monkeypatch.setattr(jellyfin, "_get", lambda path: asked.append(path) or {"UserData": {"PlaybackPositionTicks": 9_000_000_000}})
    client.services.jellyfin = jellyfin
    left = lambda: client.services.hub._read_playing()[0].left_s  # noqa: E731
    assert left() == 300 and asked == ["/Users/u1/Items/ab1"]
    play["PositionTicks"] = 6_000_000_000  # its own word counts as soon as there is one
    assert left() == 600 and len(asked) == 1


def test_what_is_being_watched_leads_to_its_title(client, monkeypatch) -> None:
    from mediacore.jellyfin import JellyfinClient
    from orchestrator.titles import TitleInfo
    jellyfin = JellyfinClient("http://j", "k", path_map={"/data/Shows": "/media/tv"})
    monkeypatch.setattr(jellyfin, "playing", lambda: [{"NowPlayingItem": {
        "Id": "ab1", "SeriesName": "Show", "ParentIndexNumber": 1, "IndexNumber": 4, "Path": "/media/tv/Show/a.mkv"}}])
    client.services.jellyfin = jellyfin
    info = TitleInfo("sonarr", "Show", None, frozenset(), 7)
    monkeypatch.setattr(client.services.titles, "lookup", lambda path: info if path == "/data/Shows/Show/a.mkv" else None)
    [row] = client.get("/ui/ov-watching", headers={"accept": "application/json"}).json()["rows"]
    assert (row["w"]["at"], row["w"]["number"]) == ("sonarr/7", [1, 4])


def test_the_links_of_one_episode(client, monkeypatch) -> None:
    client.arrs["sonarr"]._titles = [{"id": 7, "title": "Glass Mountain", "tmdbId": 5}]
    links = lambda: dict(client.get("/ui/title/sonarr/7?season=1&episode=4").json()["links"])  # noqa: E731
    assert links()["TMDb"].endswith("/tv/5")
    monkeypatch.setattr(type(client.services.numbering), "on", True)
    assert links()["TMDb"].endswith("/tv/5/season/1/episode/4")


def test_app_links_show_the_icon_they_have(client) -> None:
    icons = client.services.config_path.parent / "icons"
    icons.mkdir()
    (icons / "photobox.png").write_bytes(b"png")
    (icons.parent / "secret.png").write_bytes(b"no")
    html = client.get("/ui/ov-apps").text
    assert 'href="https://sonarr.example.com"' in html and "/app-icon/photobox.png" in html
    assert "/app-icon/sonarr" not in html and "-dark" not in html
    assert client.get("/app-icon/photobox.png").content == b"png"
    for bad in ("sonarr", "..%2Fsecret", "%2e%2e%2fsecret"):
        assert client.get(f"/app-icon/{bad}.png").status_code == 404


def test_pictures_are_shrunk_once_and_kept(client, monkeypatch) -> None:
    made = []
    monkeypatch.setattr(hubmod, "_shrink", lambda data, width: made.append(width) or data)
    for _ in range(2):
        r = client.get("/picture/sonarr/7/poster")
        assert r.content == b"jpeg" and "max-age=604800" in r.headers["cache-control"]
    assert made == [120]
    for bad in ("sonarr/x/poster", "sonarr/7%2F..%2F8/poster"):
        assert client.get(f"/picture/{bad}").status_code == 404
    assert client.get("/picture/plex/7/poster").status_code == 422


def test_a_title_without_a_picture_gets_an_empty_one(client, monkeypatch) -> None:
    monkeypatch.setattr(hubmod, "_shrink", lambda data, width: data)
    r = client.get("/picture/radarr/9/poster")
    assert r.status_code == 200 and r.headers["content-type"] == "image/svg+xml"


def test_a_job_shows_the_poster_of_its_title(client) -> None:
    queue = client.services.queue
    queue.enqueue("arr_event", {"app": "sonarr", "payload": {
        "eventType": "Download", "series": {"id": 7, "title": "Show"}}}, label="Show S01E01")
    queue.enqueue("library_scan", {"root": None}, label="library scan")
    html = client.get("/ui/active").text
    assert len(re.findall("<img", html)) == 1 and "/picture/sonarr/7/poster" in html


def test_an_unreachable_arr_is_not_asked_for_every_row(client, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(client.services.titles, "_fetch", lambda: asked.append(time.time()) or [])
    for _ in range(5):
        client.services.titles.lookup("/data/a.mkv")
    assert len(asked) == 1


def test_styles_and_scripts_change_address_with_their_content(client) -> None:
    for page in ("/", "/jobs", "/library", "/internet", "/config"):
        links = re.findall(r'"(/static/[a-z]+\.(?:css|js)(?:\?[^"]*)?)"', client.get(page).text)
        assert links and all(re.search(r"\?v=[0-9a-f]{10}$", a) for a in links)
        assert all(client.get(a).status_code == 200 for a in links)


#: a week from a Monday, two weeks ahead
DAYS = [str((NOW + _dt.timedelta(days=14 - NOW.weekday() + n)).date()) for n in range(8)]


def _on(day: str, n: int, series: int, **kw) -> dict:
    return {"seriesId": series, "seasonNumber": 1, "episodeNumber": n, "airDateUtc": f"{day}T22:30:00Z",
            "hasFile": False, "monitored": True, "series": {"title": f"Show {series}"}, **kw}


def _calendar(client, rows, **params) -> str:
    client.arrs["sonarr"]._calendar = rows
    return client.get("/ui/calendar", params={"week": DAYS[0], **params}).text


def _cell(html: str, day: str) -> str:
    return re.search(rf'<button type="button" data-day="{day}".*?</button>', html, re.S)[0]


def test_the_calendar_splits_a_day_and_counts_the_rest(client) -> None:
    html = _calendar(client, [
        _on(DAYS[0], 1, 1), _on(DAYS[1], 1, 1), _on(DAYS[1], 1, 2),
        *(_on(DAYS[2], 1, n) for n in (1, 2, 3)), _on(DAYS[3], 1, 1), _on(DAYS[3], 2, 1)])

    def drawn(day):
        cell = _cell(html, DAYS[day])
        return cell.count("<img"), cell.count("half"), re.findall(r"<i>(.*?)</i>", cell)

    assert drawn(0) == (1, 0, [])
    assert drawn(1) == (2, 2, [])
    assert drawn(2) == (2, 2, ["+1"])
    assert drawn(3) == (1, 0, ["2"])  # two episodes of one show
    assert html.count("data-day=") == 7 and html.count("Nothing on this day.") == 3


def test_the_calendar_uses_the_viewers_days(client) -> None:
    client.cookies.set("tz", "Africa/Cairo")
    html = _calendar(client, [_on(DAYS[0], 1, 1)])
    assert "<img" in _cell(html, DAYS[1]) and "<img" not in _cell(html, DAYS[0])


def test_the_calendar_leaves_out_what_nobody_wants(client) -> None:
    html = _calendar(client, [_on(DAYS[0], 1, 1, monitored=False),
                              _on(DAYS[1], 1, 2, monitored=False, hasFile=True)])
    assert "Show 1" not in html and "Show 2 S01E01" in html and "In your library" in html


def test_a_movie_is_on_the_calendar_on_the_day_it_comes_home(client) -> None:
    client.arrs["radarr"]._calendar = [{"id": 9, "title": "Boats", "year": 2026, "monitored": True, "hasFile": False,
                                        "inCinemas": f"{DAYS[2]}T00:00:00Z", "digitalRelease": f"{DAYS[4]}T00:00:00Z"}]
    html = _calendar(client, [])
    assert "<img" in _cell(html, DAYS[4]) and "<img" not in _cell(html, DAYS[2])
    assert "Boats" not in _calendar(client, [], app="sonarr")


@pytest.mark.parametrize("week", ["junk", "2027-13-01", "1950-01-01", "9999-12-31"])
def test_an_impossible_week_stays_within_reach(client, week) -> None:
    html = client.get("/ui/calendar", params={"week": week}).text
    days = re.findall(r'data-day="(\d{4})', html)
    assert len(days) == 7 and abs(int(days[0]) - NOW.year) <= 2


def test_the_week_starts_where_the_config_says(client) -> None:
    client.services.config.web.week_start = "saturday"
    assert re.findall(r"<b>(\w+)</b>", _calendar(client, [])) == ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]


def test_this_week_opens_on_today_and_the_arrows_move_a_week(client) -> None:
    html = client.get("/ui/calendar").text
    assert f'data-chosen="{NOW.date()}"' in html
    later = re.findall(r'data-week="([^"]+)"', html)[1]
    assert f'data-day="{later}"' in client.get("/ui/calendar", params={"week": later}).text
    html = _calendar(client, [_on(DAYS[2], 1, 1)])
    assert f'data-chosen="{DAYS[2]}"' in html  # another week opens on its first release


def test_forms_that_act_in_place_answer_with_the_page_they_were_on(client) -> None:
    """actions.js stays on the page only when the redirect leads back to it."""
    for path in ("/", "/jobs"):
        r = client.post("/worker/pause", headers={"referer": f"http://testserver{path}"}, follow_redirects=False)
        assert r.headers["location"] == path
    assert "actions.js" in client.get("/").text and 'id="note"' in client.get("/").text


def test_the_speed_says_its_limit_and_when_it_changes(client) -> None:
    assert client.get("/ui/speed").json() == {
        "enabled": True, "slow": True, "text": "Up to 2 MB/s down and 100 KB/s up. Full again from 08:00."}
    client.post("/speed", data={"slow": "0"})
    assert client.services.qbit.calls == [("slow", False)]
    client.services.qbit = Qbit(ok=False)
    assert client.get("/ui/speed").json()["text"] == "qBittorrent is not answering."
    assert client.post("/speed", data={"slow": "1"}).status_code == 502


def test_pausing_all_leaves_out_what_is_not_running(client) -> None:
    client.arrs["radarr"].rows.append(_film(id=6, downloadId="D" * 40, movieId=10))
    assert client.post("/queue/stop-all").status_code == 303
    (what, hashes), = client.services.qbit.calls
    assert what == "stop" and {h.upper() for h in hashes.split("|")} == {FILM, "D" * 40}


def test_pausing_all_with_nothing_running_asks_nothing(client) -> None:
    client.arrs["radarr"].rows.clear()
    assert client.post("/queue/stop-all").status_code == 303 and not client.services.qbit.calls


def test_a_month_is_six_whole_weeks(client) -> None:
    client.arrs["sonarr"]._calendar = [_on("2027-02-14", 1, 1), _on("2027-02-14", 2, 1)]
    month = client.get("/ui/calendar", params={"month": "2027-02-20"}, headers={"accept": "application/json"}).json()
    assert (month["title"], month["at"], month["earlier"], month["later"]) == (
        "February 2027", "2027-02-01", "2027-01-01", "2027-03-01")
    assert len(month["cells"]) == len(month["lists"]) == 42 and len(month["names"]) == 7
    assert sum(not c["outside"] for c in month["cells"]) == 28
    assert month["chosen"] == "2027-02-14" and next(c for c in month["cells"] if c["date"] == "2027-02-14")["count"] == 2


@pytest.mark.parametrize("month", ["junk", "1950-01-01", "9999-12-31", ""])
def test_an_impossible_month_stays_within_reach(client, month) -> None:
    at = client.get("/ui/calendar", params={"month": month}, headers={"accept": "application/json"}).json()["at"]
    assert abs(int(at[:4]) - NOW.year) <= 1


def test_out_but_not_here(client) -> None:
    client.arrs["sonarr"]._calendar = [e | {"monitored": True} for e in (
        _airs(-9, 1, 8), _airs(-2, 2, 8), _airs(-3, 1, 5, hasFile=True), _airs(3, 1, 4))]
    day = lambda n: f"{(NOW + _dt.timedelta(days=n)).date()}T00:00:00Z"  # noqa: E731
    film = {"monitored": True, "hasFile": False, "year": 2026}
    client.arrs["radarr"]._calendar = [film | {"id": 9, "title": "Paper Boats", "digitalRelease": day(-20)},
                                       film | {"id": 10, "title": "Only Shown", "inCinemas": day(-20)}]
    show, boats = client.get("/ui/missing").json()["rows"]
    assert (show["more"], show["state"]) == (1, "Not found yet") and show["title"].startswith("Show 8 ")
    assert boats["title"] == "Paper Boats (2026)" and boats["state"] == "Downloading, 60%"


@pytest.mark.parametrize(("have", "out", "text"), [
    (0, 0, "Nothing out yet"), (1, 1, "In your library, 1 episode so far"), (0, 1, "Not in your library"),
    (8, 8, "All 8 released episodes are in your library"), (1, 8, "1 of 8 released episodes are in your library")])
def test_the_details_of_a_show(client, have, out, text) -> None:
    client.arrs["sonarr"]._titles = [{"id": 7, "title": "Glass Mountain", "tvdbId": 5, "titleSlug": "glass-mountain",
                                      "statistics": {"episodeFileCount": have, "episodeCount": out}}]
    found = client.get("/ui/title/sonarr/7").json()
    assert found["here"]["text"] == text
    assert found["links"][0] == ["Sonarr", "https://sonarr.example.com/series/glass-mountain"]
    [pack] = found["downloads"]
    assert (pack["title"], pack["state"], pack["going"]) == ("Glass Mountain S03", "paused", False)


def test_the_details_of_a_title_nobody_can_describe(client) -> None:
    found = client.get("/ui/title/radarr/9").json()
    assert found["here"] is None and found["links"] == [] and found["downloads"][0]["going"]
    assert client.get("/ui/title/other/9").status_code == 422


class Sent:
    def __init__(self) -> None:
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)
        return True


@pytest.mark.parametrize(("app", "item", "payload", "title", "page"), [
    ("radarr", {"id": 9, "title": "Paper Boats", "year": 2026, "titleSlug": "123"}, {"movie": {"id": 9, "title": "Paper Boats"}},
     "Paper Boats (2026) - download found", "https://radarr.example.com/movie/123"),
    ("sonarr", {"id": 7, "title": "Glass Mountain", "titleSlug": "glass-mountain"},
     {"series": {"id": 7, "title": "Glass Mountain"}, "episodes": [{"id": n, "seasonNumber": 3, "episodeNumber": n} for n in (1, 2)]},
     "Glass Mountain S03 - download found", "https://sonarr.example.com/series/glass-mountain")])
def test_a_grab_is_said_with_a_link_to_the_title(client, app, item, payload, title, page) -> None:
    from orchestrator.config import AppLink
    client.services.config.apps.append(AppLink(name="Radarr", url="https://radarr.example.com"))
    client.services.notifier = Sent()
    client.arrs[app]._titles = [item]
    grab = payload | {"eventType": "Grab", "release": {"quality": "WEBDL-2160p", "size": 5 * GB, "releaseTitle": "x.y", "indexer": "Some"}}
    for _ in range(2):  # the second time the arr does not answer, and the webhook has to do
        r = client.post(f"/arr/{app}", json=grab, headers={"X-Webhook-Token": "x"})
        assert r.status_code == 200
        client.arrs[app]._titles = []
    first, second = client.services.notifier.sent
    assert (first.title, first.click) == (title, page) and "WEBDL-2160p" in first.body and "x.y" in first.body
    assert second.click.startswith(page.rsplit("/", 2)[0])
    assert client.services.queue.list(limit=5) == []


def test_a_torrent_with_two_hashes_is_found_by_either(client) -> None:
    """It goes by the new one as soon as it starts; Radarr speaks of the old one a while longer."""
    new = "d" * 64
    client.services.qbit = Qbit({new[:40]: {
        "hash": new[:40], "infohash_v1": FILM.lower(), "infohash_v2": new, "state": "downloading",
        "size": 10 * GB, "amount_left": 9 * GB, "dlspeed": 1_000_000, "eta": 60}})
    client.arrs["radarr"].rows = [_film(status="paused", size=0, sizeleft=0)]
    [film] = [d for d in client.services.hub.downloads() if d.app == "radarr"]
    assert (film.state, film.left, film.hash) == ("running", 9 * GB, new[:40])
    client.post(f"/queue/{FILM}/stop")  # from a page drawn before it changed
    assert client.services.qbit.calls == [("stop", new[:40])]
