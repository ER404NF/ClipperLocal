"""Getting videos and cutting them: links from any site, searching without keys, retries, and clips that keep what was chosen.
yt-dlp and Twitch are faked; no network."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import cam, config, crew, db, discover, download, edit, highlights, llm, pipeline, server, stop, tools, ytdlp  # noqa: E402

GAME = "Grand Theft Auto VI"
c = TestClient(server.app)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    end = time.time() + 20  # an earlier test's crew may still be finishing in the background
    while time.time() < end and (stop.busy("production") or crew._hunt_lock.locked()):
        time.sleep(0.05)
    for table in ("streamers", "sources", "chat", "clips", "notes", "opportunities"):
        db.q(f"DELETE FROM {table}")
    config.save_setting("twitch", "client_id", "")
    config.save_setting("twitch", "client_secret", "")
    discover._pages.clear()
    jobs = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a: jobs.append((fn, a)))
    monkeypatch.setattr(ytdlp, "probe", lambda url, timeout=60: pytest.fail(f"asked the network about {url}"))
    monkeypatch.setattr(ytdlp, "listing", lambda url, n, timeout=45: pytest.fail(f"asked the network for {url}"))
    yield jobs


def add_clip(**kw):
    sid = db.add_source("u", "vod", "bob", "", {})
    video = config.SOURCES_DIR / str(sid) / "source.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"video")
    db.set_source(sid, path=str(video), status="done")
    return db.add_clip(**{"source_id": sid, "start": 10.234567, "end": 30.987654, "score": 7, "hook": "h", "title": "t",
                          "description": "d", "reason": "loud", "status": "ready", "render_path": "x.mp4", **kw})


def status_of(cid):
    return db.one("SELECT status FROM clips WHERE id=?", (cid,))["status"]


# ------------------------------------------------------------------ downloading
def test_youtube_gets_a_javascript_engine_and_separate_sound_and_picture(monkeypatch, tmp_path):
    monkeypatch.setattr(ytdlp, "js_engine", lambda: ("deno", "/x/deno"))
    cmd = download._command("https://youtu.be/a", "vod", tmp_path / "v.mp4", {"start": 60, "end": 120})
    assert cmd[cmd.index("--js-runtimes") + 1] == "deno:/x/deno"
    assert "bv*[height<=1080]+ba" in cmd[cmd.index("-f") + 1]
    assert cmd[cmd.index("--download-sections") + 1] == "*60-120" and "--no-playlist" in cmd


def test_a_half_download_is_never_taken_for_a_finished_one(monkeypatch, tmp_path):
    def cut_off(cmd, **k):
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"x" * 90_000)
        raise KeyboardInterrupt
    monkeypatch.setattr(download.subprocess, "run", cut_off)
    with pytest.raises(KeyboardInterrupt):
        download.fetch("https://e.test/v", "vod", tmp_path, {})
    assert not list(tmp_path.glob("*.mp4"))


def test_an_old_ytdlp_is_updated_once_and_the_download_tried_again(monkeypatch, tmp_path):
    runs, updates = [], []

    def run(cmd, **k):
        runs.append(1)
        if len(runs) > 1:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"x" * 90_000)
        return subprocess.CompletedProcess(cmd, int(len(runs) == 1), "", "ERROR: Unable to extract nsig" if len(runs) == 1 else "")
    monkeypatch.setattr(download.subprocess, "run", run)
    monkeypatch.setattr(download, "duration", lambda p: 60.0)
    monkeypatch.setattr(ytdlp, "update", lambda: updates.append(1) or True)
    assert download.fetch("https://e.test/v", "vod", tmp_path, {}).name == "source.mp4"
    assert len(runs) == 2 and len(updates) == 1


def test_a_private_video_says_so_and_is_not_tried_again(monkeypatch, tmp_path):
    monkeypatch.setattr(download.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", "ERROR: [youtube] x: Private video. Sign in"))
    monkeypatch.setattr(ytdlp, "update", lambda: pytest.fail("a newer yt-dlp can't open a private video"))
    with pytest.raises(RuntimeError, match="This video is private"):
        download.fetch("https://e.test/v", "vod", tmp_path, {})


def test_the_size_of_a_live_recording_is_read_once(monkeypatch):
    monkeypatch.setattr(download.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "1920x1080\n\n1920x1080\n", ""))
    assert download.video_size(Path("x")) == (1920, 1080)


def test_the_liveliest_part_is_where_the_shouting_is_not_the_steady_music():
    loud = np.full(4 * 3600, 40.0)
    loud[1000:4000] = 60  # an hour of loud music
    loud[9000:9600:20] = 65  # shouts
    start, end = download.best_stretch(loud, 1800)
    assert end - start == 1800 and start <= 9000 and end >= 9581
    assert download.best_stretch(np.zeros(10), 1800) is None


def test_the_liveliest_part_is_searched_where_the_right_game_was_on():
    loud = np.full(4 * 3600, 40.0)
    loud[1000:1600:20] = 70  # wild, but while chatting
    loud[9000:9200:20] = 60
    assert download.best_stretch(loud, 1800)[0] <= 1000
    start, end = download.best_stretch(loud, 1800, [(8000, 12000)])
    assert start <= 9000 and end >= 9181
    assert download.best_stretch(loud, 1800, [(13000, 14000)])[0] <= 1000  # nothing happened there: the whole stream counts


def test_clips_stay_out_of_an_ad_screen(monkeypatch, tmp_path):
    loud = np.full(200, 40.0)
    loud[[5, 15, 33, 120]] = 90  # the loudest seconds are in and right after the ads
    monkeypatch.setattr(highlights, "loudness_per_second", lambda v: loud)
    monkeypatch.setattr(llm, "score_window", lambda *a: {"score": 5})
    cuts = highlights.find(config.load(), tmp_path / "v.mp4", 200.0, [], "bob", skip=[(0, 31.0)])
    assert cuts and all(m["start"] >= 31 and 19 <= m["end"] - m["start"] <= 60 for m in cuts)
    cuts = highlights.find(config.load(), tmp_path / "v.mp4", 200.0, [], "bob", skip=[(100, 130)])
    assert cuts and all(m["end"] <= 100 or m["start"] >= 130 for m in cuts)
    short = lambda **k: [(m["start"], m["end"]) for m in highlights.find(config.load(), tmp_path / "v.mp4", 60.0, [], "bob", **k)]
    assert short() == [(0.0, 60.0)] and short(skip=[(0, 31.0)]) == [(31.0, 60.0)] and short(skip=[(0, 60.0)]) == []


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_an_ad_screen_is_recognised_and_a_dark_game_is_not(tmp_path):
    def film(name, *source):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *source, "-t", "8", "-pix_fmt", "yuv420p", "-g", "30", str(tmp_path / name)], check=True)
        return tmp_path / name
    ad = film("ad.mp4", "-f", "lavfi", "-i", "gradients=size=640x360:rate=30:c0=0x05C2E5:c1=0xC425DD:speed=0.01")
    assert download.ad_screens(ad) and download.ad_screens(ad)[0][0] == 0
    assert download.ad_screens(film("dark.mp4", "-f", "lavfi", "-i", "color=0x120a04:size=640x360:rate=30")) == []
    assert download.ad_screens(film("wall.mp4", "-f", "lavfi", "-i", "color=0xC07020:size=640x360:rate=30")) == []
    assert download.ad_screens(film("game.mp4", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30")) == []


def test_the_ai_is_told_which_game_was_on(monkeypatch):
    chapters = [{"start_time": 0, "end_time": 6579, "title": "Just Chatting"}, {"start_time": 6579, "end_time": 11042, "title": "The Backrooms"}]
    monkeypatch.setattr(ytdlp, "probe", lambda url, timeout=60: {"chapters": chapters})
    played = discover.games("https://www.twitch.tv/videos/1")
    assert [discover.game_at(played, t) for t in (5, 8220, 99999)] == ["Just Chatting", "The Backrooms", ""]
    assert discover.games("https://youtu.be/a") == []  # YouTube doesn't say
    asked = []
    monkeypatch.setattr(llm, "ask_json", lambda cfg, system, user: asked.append(user) or {"score": 5})
    assert llm.score_window({}, "bob", "x", "y", "The Backrooms")["title"] == "bob in The Backrooms"
    assert "Game: The Backrooms" in asked[0] and "GTA" not in asked[0]


# ------------------------------------------------------------------ links
def test_the_part_of_a_long_stream():
    v = "https://www.twitch.tv/videos/123"
    pick = {"start": None, "end": None, "pick": 1800}
    assert discover.part(v, "vod") == pick and discover.part(v, "vod", duration=4 * 3600) == pick
    assert discover.part(v + "?t=1h2m3s", "vod") == {"start": 3723, "end": 5523, "pick": None}
    assert discover.part("https://youtu.be/a?t=600", "vod", duration=7200)["start"] == 600
    assert discover.part(v, "vod", 600, None, 900) == {"start": 600, "end": 1500, "pick": None}
    assert discover.part(v, "vod", 600, 700) == {"start": 600, "end": 700, "pick": None}
    assert discover.part(v, "vod", 3000, None, 1800, 3600)["end"] == 3600  # never past the end
    whole = {"start": None, "end": None, "pick": None}
    assert discover.part("https://youtu.be/a", "vod", duration=600) == whole and discover.part(v, "vod", duration=1200) == whole
    with pytest.raises(RuntimeError, match="past the end"):
        discover.part(v, "vod", 9000, duration=3600)


def test_a_youtube_link_is_recognised_by_its_channel(monkeypatch):
    info = {"live_status": "was_live", "duration": 20_000, "title": "irl", "uploader_id": "@IShowSpeed", "uploader": "IShowSpeed", "channel": "IShowSpeed"}
    monkeypatch.setattr(ytdlp, "probe", lambda url, timeout=60: info)
    r = c.post("/api/sources", json={"url": "https://www.youtube.com/watch?v=x"})
    assert r.status_code == 400 and "'ishowspeed' isn't on your streamer list" in r.json()["detail"]
    db.save_streamer("ishowspeed", link="https://www.youtube.com/@IShowSpeed")
    r = c.post("/api/sources", json={"url": "https://www.youtube.com/watch?v=x"}).json()
    assert (r["kind"], r["streamer"], r["part"]) == ("vod", "ishowspeed", "the liveliest 30 minutes")
    info["live_status"] = "is_live"
    assert c.post("/api/sources", json={"url": "https://www.youtube.com/watch?v=x"}).json()["kind"] == "live"


def test_a_twitch_clip_belongs_to_the_channel_not_to_the_viewer_who_made_it(monkeypatch):
    monkeypatch.setattr(ytdlp, "probe", lambda url, timeout=60: {"uploader": "SomeViewer", "uploader_id": "733", "channel": "bob", "duration": 30})
    assert discover.look(config.load(), "https://clips.twitch.tv/Abc") == {"kind": "clip", "streamer": "bob", "title": "", "duration": 30}


def test_links_that_cant_be_used_say_why():
    db.save_streamer("bob")
    for url, why in (("hello", "https://"), ("https://www.twitch.tv/", "front page"), ("https://www.twitch.tv/bob/videos", "list of videos")):
        r = c.post("/api/sources", json={"url": url})
        assert r.status_code == 400 and why in r.json()["detail"], url


def test_streamers_can_be_on_youtube_or_kick(monkeypatch):
    monkeypatch.setattr(ytdlp, "_json", lambda args, timeout: {"uploader_id": "@IShowSpeed"})
    assert c.post("/api/streamers", json={"name": "youtube.com/@ishowspeed/streams"}).json()["name"] == "ishowspeed"
    assert c.post("/api/streamers", json={"name": "https://kick.com/xQc"}).json()["name"] == "xqc"
    sites = {s["name"]: (s["site"], s["credit"]) for s in c.get("/api/streamers").json()}
    assert sites == {"ishowspeed": ("youtube", "youtube.com/@IShowSpeed"), "xqc": ("kick", "kick.com/xqc")}


# ------------------------------------------------------------------ searching without a Twitch key
def test_search_works_without_a_twitch_key(monkeypatch):
    db.save_streamer("bob")
    clips = [{"url": f"https://www.twitch.tv/bob/clip/{n}", "title": n, "view_count": v, "duration": 30, "timestamp": 1797478542} for n, v in (("a", 5), ("b", 9), ("chess", 99))]
    monkeypatch.setattr(ytdlp, "listing", lambda url, n, timeout=45: [] if "24hr" in url else clips if "clips" in url else [
        {"url": "https://www.twitch.tv/videos/1", "title": "stream", "duration": 14648.0, "thumbnail": "https://x/abc_bob__3217_1797994915//thumb/thumb0.jpg"}])
    monkeypatch.setattr(ytdlp, "probe_many", lambda urls, timeout=90: {u: {"categories": ["Chess" if "chess" in u else GAME]} for u in urls})
    assert [x["title"] for x in c.get("/api/discover/clips?mine=true").json()["items"]] == ["b", "a"]  # the game's, most viewed first
    vod = c.get("/api/discover/vods?mine=true").json()["items"][0]
    assert (vod["duration"], vod["seconds"], vod["created"][:10]) == ("4h04m", 14648.0, "2026-12-23")
    assert "Twitch key" in c.get("/api/discover/clips").json()["notes"][0]  # everyone who plays: needs a key, and says so
    monkeypatch.setattr(ytdlp, "probe", lambda url, timeout=60: (_ for _ in ()).throw(RuntimeError("This channel isn't live right now.")))
    assert c.get("/api/discover/live?mine=true").json()["notes"] == ["Not live right now: bob."]


def test_a_hunt_runs_without_a_twitch_key(monkeypatch, clean):
    db.save_streamer("bob")
    monkeypatch.setattr(ytdlp, "listing", lambda url, n, timeout=45: [{"url": "https://www.twitch.tv/bob/clip/a", "title": "a", "view_count": 5, "duration": 30}])
    monkeypatch.setattr(ytdlp, "probe_many", lambda urls, timeout=90: {u: {"categories": [GAME]} for u in urls})
    crew.hunt("", wait_minutes=0)
    said = [r["content"] for r in db.rows("SELECT content FROM chat")]
    assert [r["url"] for r in db.rows("SELECT url FROM sources")] == ["https://www.twitch.tv/bob/clip/a"], said


def test_search_numbers_survive_a_restart_and_never_repeat(monkeypatch):
    db.save_streamer("bob")
    monkeypatch.setattr(ytdlp, "listing", lambda url, n, timeout=45: [{"url": f"https://www.twitch.tv/videos/{i}", "title": str(i), "duration": 9000} for i in (1, 2)])
    first = tools.run("agent", "find_videos", {"kind": "vods"})[0]["results"]
    discover._pages.clear()
    second = tools.run("agent", "find_videos", {"kind": "vods"})[0]["results"]
    assert [r["ref"] for r in first + second] == ["v1", "v2", "v3", "v4"]
    got = tools.run("agent", "start_processing", {"refs": ["v2"]})[0]["queued"][0]
    assert got["part_of_stream"].startswith("the liveliest 30 minutes")
    assert db.one("SELECT url FROM sources")["url"].endswith("/2")


def test_the_model_can_name_a_part_or_write_nonsense(monkeypatch):
    db.save_streamer("bob")
    monkeypatch.setattr(ytdlp, "probe", lambda url, timeout=60: {"channel": "bob", "duration": 9000})
    link = {"url": "https://www.twitch.tv/videos/1"}
    part = lambda **k: tools.run("agent", "process_link", {**link, **k})[0]["part_of_stream"].split(" (")[0]
    assert part(vod_from_min="60", vod_to_min=75) == "1:00:00 to 1:15:00"
    assert part(vod_from_min=0, vod_to_min=0) == part(vod_from_min="", vod_to_min=None) == "the liveliest 30 minutes"


# ------------------------------------------------------------------ clips keep what was chosen
def test_approving_a_clip_really_approves_it(clean):
    cid = add_clip()
    r = c.patch(f"/api/clips/{cid}", json={"hook": "h", "title": "t", "description": "d", "layout": "", "start": 10.2, "end": 31.0, "status": "approved"})
    assert r.json()["rerender"] is False and status_of(cid) == "approved" and not clean


def test_an_approved_clip_with_a_new_hook_is_approved_again_when_its_ready(clean, monkeypatch):
    monkeypatch.setattr(pipeline.edit, "render", lambda *a, **k: Path("new.mp4"))
    cid = add_clip()
    c.patch(f"/api/clips/{cid}", json={"hook": "better", "status": "approved"})
    assert status_of(cid) == "rendering"
    fn, args = clean.pop()
    fn(*args)
    assert status_of(cid) == "approved"


def test_the_chosen_layout_is_the_one_rendered(clean, monkeypatch):
    used = []
    monkeypatch.setattr(pipeline.edit, "render", lambda *a, **k: used.append(k["layout"]) or Path("new.mp4"))
    cid = add_clip()
    assert tools.run("clipper_a", "choose_layout", {"clip_id": cid, "layout": "crop"})[0]["rerendering"]
    fn, args = clean.pop()
    fn(*args)
    assert used == ["crop"]


def test_changing_an_edited_clip_remakes_every_version(monkeypatch):
    made = []
    monkeypatch.setattr(crew, "render", lambda *a, **k: made.append(k["platform"]) or Path(k["out_name"]))
    cid = add_clip(status="edited", editor="Clipper B", variants='{"tiktok": "old.mp4", "reels": "old2.mp4"}', layout="blur")
    tools.run("clipper_b", "edit_clip", {"clip_id": cid, "hook": "new"})
    for _ in range(100):
        if not stop.busy("production"):
            break
        time.sleep(0.05)
    assert made == ["tiktok", "reels", "shorts"] and status_of(cid) == "edited"


def test_two_quick_changes_to_a_clip_are_made_one_after_the_other(monkeypatch):
    now, most = [], []

    def render(*a, **k):
        now.append(1)
        most.append(len(now))
        time.sleep(0.05)
        now.pop()
        return Path(k["out_name"])
    monkeypatch.setattr(crew, "render", render)
    monkeypatch.setattr(crew, "cam_region", lambda *a: None)
    cid = add_clip(status="edited", editor="Clipper A", variants='{"tiktok": "old.mp4"}')
    for layout in ("crop", "blur"):
        assert c.patch(f"/api/clips/{cid}", json={"layout": layout}).json()["rerender"]
    end = time.time() + 20
    while time.time() < end and (len(most) < 6 or stop.busy("production")):
        time.sleep(0.05)
    assert most == [1] * 6 and status_of(cid) == "edited"


def test_impossible_cuts_are_refused(monkeypatch, clean):
    monkeypatch.setattr(download, "duration", lambda p: 90.0)
    cid = add_clip()
    for cut in ({"start": 50, "end": 20}, {"start": 10, "end": 500}, {"start": 30.5}):
        assert c.patch(f"/api/clips/{cid}", json=cut).status_code == 400
        assert "error" in tools.run("clipper_a", "edit_clip", {"clip_id": cid, **cut})[0]
    row = db.one("SELECT start, end FROM clips WHERE id=?", (cid,))
    assert (row["start"], row["end"]) == (10.234567, 30.987654) and not clean


def test_bigger_captions_feedback_makes_them_bigger(monkeypatch, tmp_path):
    monkeypatch.setattr(crew.team, "ask_json", lambda *a, **k: {"captions": "bigger", "reply": "Bigger it is."})
    sizes = []
    monkeypatch.setattr(crew, "render", lambda *a, **k: sizes.append(k["caption_size"]) or Path("x.mp4"))
    monkeypatch.setattr(crew.brain, "append", lambda *a, **k: None)
    crew.feedback(add_clip(layout="blur"), "Bigger captions")
    assert sizes == [1.25] * 3
    edit.write_ass(tmp_path / "s.ass", 5, "", [], 0, "", "blur", True, None, 1.25)
    assert "Style: Cap,Arial,105," in (tmp_path / "s.ass").read_text(encoding="utf-8")


def test_the_camera_is_found_by_its_steady_place_and_border(monkeypatch):
    cv2 = pytest.importorskip("cv2")
    frames = np.random.default_rng(1).integers(0, 90, (12, cam.H, cam.W)).astype(np.uint8)
    frames[:, 340:540, 0:268] = 200  # the camera's picture, bottom left

    class Faces:  # the streamer in most frames, and once somebody in the game
        n = -1
        def detectMultiScale(self, *a, **k):
            self.n += 1
            return ([(70, 380, 90, 90)] if self.n % 3 else []) + ([(600, 100, 80, 80)] if self.n == 4 else [])
    monkeypatch.setattr(cv2, "CascadeClassifier", lambda path: Faces())
    found = cam._look(frames)
    assert (found["x"], found["y"], found["left"], found["top"], found["right"]) == (115, 425, 0, 340, 268)
    r = cam.region(found, 1080 / 640)
    assert r["x"] >= 0 and r["y"] * cam.H >= 339.9 and (r["x"] + r["w"]) * cam.W <= 268.1 and r["y"] + r["h"] <= 1.0001
    assert abs(r["w"] * cam.W / (r["h"] * cam.H) - 1080 / 640) < 0.01


def test_no_camera_means_no_camera_layout(monkeypatch):
    monkeypatch.setattr(cam, "find", lambda *a: None)
    assert edit.cam_region({}, Path("v.mp4"), 0, 9, "facecam") is None
    assert edit.cam_region({"render": {"facecam": {"x": 0.7, "y": 0, "w": 0.3, "h": 0.3}}}, Path("v.mp4"), 0, 9, "facecam")["x"] == 0.7
    monkeypatch.setattr(crew.team, "ask_json", lambda *a, **k: {"layout": "facecam"})
    assert crew._choose_layout(dict(db.one("SELECT * FROM clips WHERE id=?", (add_clip(),))), "Clipper A", camera=False)["layout"] == "blur"


def test_each_app_gets_its_own_version():
    clip = {"variants": '{"reels": "r.mp4", "shorts": "s.mp4"}', "render_path": "main.mp4"}
    assert [str(pipeline.file_for(clip, p)) for p in ("instagram", "youtube", "tiktok")] == ["r.mp4", "s.mp4", "main.mp4"]


def test_trying_a_video_again_doesnt_double_its_clips(monkeypatch, tmp_path):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"x")
    monkeypatch.setattr(pipeline.download, "fetch", lambda *a, **k: video)
    monkeypatch.setattr(pipeline.download, "duration", lambda p: 100.0)
    monkeypatch.setattr(pipeline.transcribe, "transcribe", lambda *a, **k: [])
    monkeypatch.setattr(pipeline.highlights, "find", lambda *a, **k: [{"start": 0.0, "end": 20.0, "score": 5}, {"start": 50.0, "end": 70.0, "score": 4}])
    monkeypatch.setattr(pipeline.edit, "render", lambda *a, **k: Path("x.mp4"))
    sid = db.add_source("u", "vod", "bob", "", {})
    pipeline.process_source(sid)
    ids = [r["id"] for r in db.rows("SELECT id FROM clips ORDER BY id")]
    db.set_clip(ids[0], status="approved")
    pipeline.process_source(sid)
    left = db.rows("SELECT id, status FROM clips ORDER BY id")
    assert len(left) == 2 and left[0] == {"id": ids[0], "status": "approved"}  # the operator's pick stays


def test_a_closed_app_doesnt_leave_clips_stuck(monkeypatch):
    monkeypatch.setattr(pipeline.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda s: None})())
    a, b = add_clip(status="editing"), add_clip(status="queued_edit", variants='{"tiktok": "x"}')
    pipeline.start()
    assert (status_of(a), status_of(b)) == ("ready", "edited")


def test_a_compilation_sent_to_the_editors_isnt_stuck():
    cid = db.add_clip(source_id=None, start=0, end=0, status="ready", render_path="x", is_compilation=1)
    crew.edit_parallel([cid])
    assert status_of(cid) == "ready"


# ------------------------------------------------------------------ the AI
def test_an_agent_that_only_announces_a_step_is_told_to_do_it(monkeypatch):
    answers = iter([{"content": "Now for clip 5, let me check the clips that are ready:"},
                    {"content": "", "tool_calls": [{"function": {"name": "list_clips", "arguments": {}}}]},
                    {"content": "Clip 5 is weak: nothing happens in it."}])
    seen = []
    monkeypatch.setattr(crew.team, "call_model", lambda messages, *a, **k: seen.append(messages) or next(answers))
    crew.team.run("clipper_a", "what do you think of clip 5?", room="production")
    assert "Call the tool for it now" in seen[1][-1]["content"]
    said = [r["content"] for r in db.rows("SELECT content FROM chat WHERE role='assistant' ORDER BY id")]
    assert said[-1].startswith("Clip 5 is weak") and not any("let me check" in t for t in said)
    assert not crew.team._unfinished("Done. Let me know if you want changes.") and not crew.team._unfinished("3 clips are ready.")


def test_an_agent_can_open_one_clip_and_read_its_words():
    cid = add_clip(hook="the right one")
    add_clip(hook="another", score=9)
    path = Path(db.one("SELECT path FROM sources WHERE id=(SELECT source_id FROM clips WHERE id=?)", (cid,))["path"])
    path.with_name("transcript.json").write_text('[{"start": 12, "end": 14, "text": "oh my god", "words": []}]', encoding="utf-8")
    got = tools.run("clipper_a", "clip_details", {"clip_id": str(cid)})[0]
    assert (got["id"], got["hook"], got["words_spoken"]) == (cid, "the right one", "oh my god")
    assert "no clip #99999" in tools.run("clipper_a", "clip_details", {"clip_id": 99999})[0]["error"]


def test_the_clipper_you_name_is_the_one_who_answers():
    who = lambda text: crew.team.pick_responder("production", text)
    assert who("Clipper B, what do you think of clip 5?") == who("hey @b look") == who("ask clipper b to edit 3") == "clipper_b"
    assert who("Clipper A and Clipper B, go") == who("drop Clipper B's clip") == who("edit clip 5") == "clipper_a"


def test_messy_ai_answers_become_clean_fields(monkeypatch):
    monkeypatch.setattr(llm, "ask_json", lambda *a: {"score": "8/10", "hook": ["NO", "WAY"], "title": None, "description": None})
    d = llm.score_window({}, "bob", "x", "y", "Grand Theft Auto VI")
    assert d["score"] == 8.0 and d["title"] == "bob in GTA 6" and all(isinstance(d[k], str) for k in ("hook", "title", "description", "reason"))


def test_every_ai_call_uses_the_same_memory_size(monkeypatch):
    """Ollama loads the whole model again whenever num_ctx changes."""
    sent = []

    class R:
        status_code, text, ok = 200, "", True
        def raise_for_status(self): pass
        def json(self): return {"message": {"content": "{}"}}
    monkeypatch.setattr(llm.requests, "post", lambda url, json, **k: sent.append(json["options"]["num_ctx"]) or R())
    cfg = config.load()
    llm.ask_json(cfg, "s", "u")
    llm._do_ping(cfg)
    crew.team.call_model([{"role": "user", "content": "x"}])
    assert len(sent) == 3 and len(set(sent)) == 1


def test_agents_take_turns_on_a_small_graphics_card(monkeypatch):
    """Two at once on 8 GB pushes part of the model onto the processor: a chat answer took over 100 seconds."""
    from app import winenv
    for vram, at_once in ((0, "1"), (8, "1"), (12, "2"), (24, "2")):
        monkeypatch.setattr(winenv, "vram_gb", lambda v=vram: v)
        assert winenv.ollama_settings()["OLLAMA_NUM_PARALLEL"] == at_once
    assert winenv.ollama_settings(3)["OLLAMA_NUM_PARALLEL"] == "3"  # the operator's own choice wins


def test_the_engine_says_who_it_is():
    assert c.get("/api/health").json() == {"ok": True, "app": "ClipperLocal"}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("layout", ["blur", "facecam", "crop", "bubble"])
def test_every_layout_renders(layout, tmp_path, monkeypatch):
    monkeypatch.setattr(cam, "find", lambda *a: {"x": 100, "y": 400, "size": 90, "left": 0, "top": 340, "right": 268, "bottom": 540})
    src = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi", "-i", "sine", "-t", "3", "-pix_fmt", "yuv420p", str(src)], check=True)
    words = [{"start": 0.5, "end": 1.0, "word": "hello"}]
    out = edit.render(config.load(), src, 0.2, 2.2, tmp_path / "o", "it's 100%: a {hook}", words, "twitch.tv/bob", layout=layout)
    assert download.video_size(out) == (1080, 1920) and 1.8 < download.duration(out) < 2.3
