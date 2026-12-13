"""Finding and clipping: the streamer list, searches that reach smaller streamers, and clear reasons when there's nothing.
Twitch is faked; no network."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import browser_ctl, config, crew, db, discover, fury, health, pipeline, server, tools, transcribe  # noqa: E402

GTA, OTHER_GAME = "111", "222"
USERS = {"smallguy": "1", "quietguy": "2", "biggest": "3"}


def clip(uid, slug, views, game=GTA):
    return {"id": slug, "url": f"https://clips.twitch.tv/{slug}", "title": slug, "view_count": views, "duration": 30,
            "game_id": game, "broadcaster_name": "x", "thumbnail_url": "", "created_at": ""}


CLIPS = {"1": [clip("1", "small-a", 50), clip("1", "small-b", 90), clip("1", "small-c", 10), clip("1", "other-game", 999, OTHER_GAME)],
         "2": []}


def fake_get(cfg, path, params):
    if path == "games":
        return [{"id": GTA, "name": "Grand Theft Auto VI"}]
    if path == "users":
        logins = params["login"] if isinstance(params["login"], list) else [params["login"]]
        return [{"login": n, "id": USERS[n]} for n in logins if n in USERS]
    if path == "clips":
        return CLIPS.get(params.get("broadcaster_id"), [])
    if path == "streams":
        return []
    return []


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for table in ("streamers", "sources", "chat", "clips"):
        db.q(f"DELETE FROM {table}")
    monkeypatch.setattr(discover, "_get", fake_get)
    discover._game_id.clear()
    submitted = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a: submitted.append(a))
    config.save_setting("twitch", "client_id", "id")
    config.save_setting("twitch", "client_secret", "secret")
    yield submitted
    config.save_setting("twitch", "client_id", "")
    config.save_setting("twitch", "client_secret", "")


def client():
    return TestClient(server.app)


def said():
    return " ".join(r["content"] for r in db.rows("SELECT content FROM chat WHERE room='production'"))


def test_names_and_links_mean_the_same_login():
    for text in ("SmallGuy", "@smallguy", "twitch.tv/SmallGuy", "https://www.twitch.tv/smallguy?tt=1", " smallguy/videos "):
        assert config.clean_login(text) == "smallguy"


def test_adding_a_streamer_in_the_app_lets_the_crew_clip_them():
    c = client()
    assert c.post("/api/streamers", json={"name": "https://twitch.tv/SmallGuy"}).json()["name"] == "smallguy"
    entry = config.streamer(config.load(), "SmallGuy")
    assert entry["origin"] == "app" and entry["credit"] == "twitch.tv/smallguy"
    assert c.post("/api/streamers", json={"name": "nosuchperson"}).status_code == 400
    assert c.delete("/api/streamers/smallguy").status_code == 200
    assert config.streamer(config.load(), "smallguy") is None


def test_hunt_cuts_a_small_streamers_own_clips(clean):
    db.save_streamer("smallguy")
    crew.hunt("", per_streamer=2, wait_minutes=0)
    urls = [r["url"] for r in db.rows("SELECT url FROM sources ORDER BY id")]
    # best two GTA clips for Clipper A, the next one for Clipper B: never the same clip twice, never another game
    assert urls == [f"https://clips.twitch.tv/{n}" for n in ("small-b", "small-a", "small-c")]
    assert len(clean) == 3


def test_hunt_says_why_there_is_nothing():
    db.save_streamer("quietguy")
    db.save_streamer("tpyoguy")
    crew.hunt("", wait_minutes=0)
    assert "quietguy has no Grand Theft Auto VI clips" in said()
    assert "no Twitch channel called 'tpyoguy'" in said()


def test_hunt_with_an_empty_list_points_to_the_page():
    crew.hunt("")
    assert "Find videos page" in said()


def test_crew_search_tells_the_model_the_list_is_empty(monkeypatch):
    monkeypatch.setattr(discover, "top_clips", lambda cfg: [])
    res = tools.find(config.load(), "clips")
    assert "Find videos" in res["note"]


def test_crew_search_shows_listed_streamers_clips():
    db.save_streamer("smallguy")
    res = tools.find(config.load(), "clips")
    assert [r["title"] for r in res["results"]][:1] == ["small-b"] and all(r["allowed"] for r in res["results"])


def test_pasted_links_are_recognised_and_checked(clean):
    c = client()
    link = "https://www.twitch.tv/smallguy/clip/FunnyThing"
    r = c.post("/api/sources", json={"url": link})
    assert r.status_code == 400 and "streamer list" in r.json()["detail"]
    db.save_streamer("smallguy")
    r = c.post("/api/sources", json={"url": link}).json()
    assert r["kind"] == "clip" and r["streamer"] == "smallguy"
    assert c.post("/api/sources", json={"url": "not a link"}).status_code == 400


def test_a_new_key_does_not_reuse_the_old_token(monkeypatch):
    calls = []

    class R:
        def raise_for_status(self): pass
        def json(self): return {"access_token": f"t{len(calls)}", "expires_in": 3600}

    monkeypatch.setattr(discover.requests, "post", lambda url, params, timeout: calls.append(params) or R())
    discover._token.update(value=None, key=None)
    discover._headers({"twitch": {"client_id": "a", "client_secret": "1"}})
    h = discover._headers({"twitch": {"client_id": "b", "client_secret": "2"}})
    assert len(calls) == 2 and h["Authorization"] == "Bearer t2"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_captions_read_the_sound_without_pyav(tmp_path):
    video = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:a", "aac", str(video)], check=True)
    samples = transcribe.audio_samples(video)
    assert 30_000 < len(samples) < 36_000 and 0.05 < abs(samples).max() <= 1.0


def test_captions_fall_back_to_the_processor_when_the_graphics_card_fails(monkeypatch, tmp_path):
    class Gpu:
        def transcribe(self, *a, **k):
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")

    class Cpu:
        def transcribe(self, *a, **k):
            return [type("S", (), {"start": 0.0, "end": 1.0, "text": " hello", "words": []})()], None

    monkeypatch.setattr(transcribe, "audio_samples", lambda v: [])
    monkeypatch.setattr(transcribe, "_load", lambda cfg: Cpu() if transcribe._gpu["broken"] else Gpu())
    monkeypatch.setitem(transcribe._gpu, "broken", False)
    assert transcribe.transcribe({}, tmp_path / "v.mp4")[0]["text"] == "hello"


def test_a_captions_failure_is_told_to_the_operator(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise TypeError("open() got an unexpected keyword argument")

    monkeypatch.setattr(pipeline.transcribe, "transcribe", boom)
    monkeypatch.setattr(pipeline.download, "fetch", lambda *a, **k: tmp_path / "source.mp4")
    monkeypatch.setattr(pipeline.download, "duration", lambda p: 10.0)
    monkeypatch.setattr(pipeline.highlights, "find", lambda *a, **k: [])
    sid = db.add_source("u", "clip", "smallguy", "", {})
    pipeline.process_source(sid)
    assert "no captions" in db.one("SELECT message FROM sources WHERE id=?", (sid,))["message"]
    assert "Captions failed" in db.one("SELECT content FROM chat WHERE room='agent'")["content"]


def test_a_new_video_never_reuses_an_old_videos_files():
    first = db.add_source("u1", "clip", "s", "", {})
    old = config.SOURCES_DIR / str(first + 1)
    old.mkdir(parents=True, exist_ok=True)
    try:
        second = db.add_source("u2", "clip", "s", "", {})
        assert second > first + 1 and db.add_source("u3", "clip", "s", "", {}) == second + 1
    finally:
        old.rmdir()


def test_the_update_bar_offers_only_newer_versions_and_installs_on_request(monkeypatch):
    monkeypatch.setattr(health, "WINDOWS", True)
    monkeypatch.setattr(health, "_refresh_release_async", lambda: None)
    monkeypatch.setattr(health, "current_version", lambda: "0.8.1")
    started = []
    monkeypatch.setattr(health, "start_fix", lambda fixes: started.append(fixes))
    client = TestClient(server.app)
    monkeypatch.setitem(health._rel, "data", {"version": "0.8.1", "installer_url": "x"})
    assert not health.update_info()["available"] and client.post("/api/update").status_code == 400
    monkeypatch.setitem(health._rel, "data", {"version": "0.10.0", "installer_url": "x"})
    assert health.update_info()["available"] and client.post("/api/update").status_code == 200
    assert started == [[{"action": "update"}]]


def test_accounts_use_their_fury_profile(monkeypatch):
    """Fury's local port is simulated. A profile named like the account is picked up; a shared one can be chosen."""
    asked = []

    def call(method, path, body=None, cfg=None):
        asked.append((method, path, body))
        if path == "/profiles":
            return [{"id": "p1", "name": "tiktok:main", "origin": "local", "running": False, "proxy": {}},
                    {"id": "p2", "name": "insta one", "origin": "team", "in_use_on": None}]
        return {"ws_endpoint": "ws://127.0.0.1:9/devtools/browser/x"}

    monkeypatch.setattr(fury, "_call", call)
    fury._endpoints.clear()
    seen = fury.overview(["tiktok:main", "instagram:main"])
    assert seen["connected"] and seen["assigned"] == {"tiktok:main": "p1"}
    fury.assign("instagram:main", "p2")
    assert fury.assigned("instagram:main") == "p2"
    fury.assign("tiktok:main", "")   # cleared by hand: not re-picked by name
    assert "tiktok:main" not in fury.overview(["tiktok:main"])["assigned"]
    assert fury.endpoint("p2").startswith("ws://")
    assert asked[-1] == ("POST", "/profiles/start", {"id": "p2", "cdp": True})


def test_an_account_without_a_fury_profile_never_opens_elsewhere(monkeypatch):
    opened = []
    session = browser_ctl.Session.__new__(browser_ctl.Session)
    session.t = {"key": "tiktok:other", "platform": "tiktok"}
    session.pw = type("PW", (), {"chromium": type("C", (), {"launch_persistent_context": lambda *a, **k: opened.append(1)})()})()
    monkeypatch.setattr(browser_ctl.fury, "installed", lambda: True)
    with pytest.raises(RuntimeError, match="no Fury profile"):
        session._open()
    assert not opened


def test_setup_check_tool_gives_the_steps():
    res, _ = tools.run("agent", "setup_check", {})
    streamers = [p for p in res["problems"] if "streamers" in p["what"].lower()]
    assert streamers and streamers[0]["where"] == "find page" and streamers[0]["steps"]
