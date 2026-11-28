"""Posting: links and proof are kept, dry runs don't publish, failures say what to do, campaigns get submit reminders,
and the optional Remotion engine falls back to ffmpeg."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import autopilot, browser_ctl, config, db, edit, health, opps, postlinks, remotion_engine, setup_steps  # noqa: E402

LINK = "https://www.tiktok.com/@ninjaclips/video/7301234567890123456"


# ------------------------------------------------------------------ links and advice
def test_post_links_are_found_in_pages_and_text():
    assert postlinks.find_link("tiktok", "https://www.tiktok.com/tiktokstudio/content", f"Posted! View it: {LINK}.") == LINK
    assert postlinks.find_link("youtube", "https://studio.youtube.com/video/abcDEF12345/edit") == "https://www.youtube.com/shorts/abcDEF12345"
    assert postlinks.find_link("instagram", "see https://www.instagram.com/reel/C8xYz_12/ now") == "https://www.instagram.com/reel/C8xYz_12"
    assert postlinks.find_link("tiktok", "https://www.tiktok.com/login") == ""
    assert postlinks.find_link_in_list("tiktok", ["https://x.test", LINK]) == LINK


def test_failures_come_with_something_to_do():
    assert "Setup check" in postlinks.advice("held: Italy box offline", "tiktok:main", "tab")
    assert "Resume" in postlinks.advice("paused by the operator")
    assert "tiktok:main" in postlinks.advice("too many steps without finishing", "tiktok:main", "tab")
    assert "Mark posted" in postlinks.advice("something odd")
    assert "log in" in postlinks.advice("Needs you: log in required", "youtube:gta")
    assert postlinks.is_transient("too many steps without finishing") and not postlinks.is_transient("paused by the operator")


# ------------------------------------------------------------------ browser: proof, link, dry run
class FakePage:
    url = "https://www.tiktok.com/tiktokstudio/content"

    def screenshot(self, path=None, **k):
        Path(path).write_bytes(b"jpg")

    def evaluate(self, js):
        return ["https://www.tiktok.com/", LINK]


def test_finishing_a_task_keeps_proof_and_reads_the_link():
    res = browser_ctl._finish(FakePage(), "tiktok:main", {"platform": "tiktok"}, "Posted", 7, "Clipper A", "goal")
    assert res["ok"] and res["link"] == LINK and Path(res["proof"]).exists()


def test_only_the_publishing_button_counts_as_final():
    for ok in ("Post", " Publish ", "Share", "Schedule"):
        assert browser_ctl.FINAL_BUTTON.match(ok)
    for no in ("Posts", "Post settings", "Share link options", "Next"):
        assert not browser_ctl.FINAL_BUTTON.match(no)


# ------------------------------------------------------------------ the autopilot run
@pytest.fixture
def world(monkeypatch):
    for t in ("plan_items", "clips", "sources", "opportunities", "submissions", "chat", "campaigns"):
        db.q(f"DELETE FROM {t}")
    config.save_setting("autopilot", "dry_run", False)
    monkeypatch.setattr(autopilot.network, "safe_to_post", lambda: (True, "ok"))
    monkeypatch.setattr(autopilot.time, "sleep", lambda s: None)
    sid = db.add_source("https://t.test/v", "clip", "ninja", "x", {})
    cid = db.add_clip(source_id=sid, start=0, end=30, score=9, hook="h", title="A clip", description="d", status="approved", render_path="x.mp4")
    oid, _ = opps._save(opps.grounded({"title": "Ninja Clips", "streamer": "ninja", "evidence": [], "is_campaign": True}, "x"), {"url": "https://c.test/n", "title": "Ninja Clips"})
    db.q("UPDATE opportunities SET status='active', playbook=? WHERE id=?", (json.dumps({"how_to_submit": ["Paste the link in the dashboard"]}), oid))
    pid = db.q("INSERT INTO plan_items(day,at,channel,clip_id,method,crew,status,updated_at) VALUES(?,?,?,?,?,?,?,?)",
               ("2026-01-01", "18:00", "tiktok:main", cid, "tab", "Clipper A", "waiting", time.time())).lastrowid
    return {"cid": cid, "oid": oid, "pid": pid, "calls": []}


def run(world, monkeypatch, results, schedule_for=None):
    seq = iter(results)

    def fake_post(*a, **k):
        world["calls"].append(k)
        return next(seq)
    monkeypatch.setattr(autopilot.browser_ctl, "post", fake_post)
    autopilot._run_item(db.one("SELECT * FROM plan_items WHERE id=?", (world["pid"],)), schedule_for=schedule_for)
    return db.one("SELECT * FROM plan_items WHERE id=?", (world["pid"],))


def test_a_post_keeps_its_link_and_reminds_the_operator_to_submit_it(world, monkeypatch):
    item = run(world, monkeypatch, [{"ok": True, "result": "Posted", "link": LINK, "proof": "p.jpg"}])
    assert item["status"] == "posted" and item["link"] == LINK
    clip = db.one("SELECT posts, status FROM clips WHERE id=?", (world["cid"],))
    posts = json.loads(clip["posts"])["tiktok:main"]
    assert clip["status"] == "posted" and posts["link"] == LINK and posts["proof"] == "p.jpg"
    sub = db.one("SELECT * FROM submissions")
    assert sub["link"] == LINK and sub["status"] == "to_submit"
    msg = db.rows("SELECT content FROM chat WHERE room='agent' ORDER BY id DESC")[0]["content"]
    assert LINK in msg and "Paste the link in the dashboard" in msg and "Ninja Clips" in msg
    opps.set_submission(sub["id"], "submitted")
    assert opps.get(world["oid"])["status"] == "submitted"


def test_a_dry_run_stops_before_posting(world, monkeypatch):
    config.save_setting("autopilot", "dry_run", True)
    item = run(world, monkeypatch, [{"ok": True, "dry_run": True, "result": "Dry run: stopped before 'Post'"}])
    assert item["status"] == "dry_run" and "stopped before" in item["message"]
    assert world["calls"][0]["dry_run"] is True
    assert db.one("SELECT status FROM clips WHERE id=?", (world["cid"],))["status"] == "approved"
    assert not db.rows("SELECT * FROM submissions")


def test_a_transient_failure_is_retried_once_then_explained(world, monkeypatch):
    item = run(world, monkeypatch, [{"ok": False, "error": "too many steps without finishing"}] * 2)
    assert len(world["calls"]) == 2
    assert item["status"] == "failed" and "What to do:" in item["message"] and "tiktok:main" in item["message"]
    said = db.rows("SELECT content, author FROM chat WHERE room='production' AND role='assistant'")
    assert said and "What to do" in said[-1]["content"]


def test_a_login_wall_is_not_retried(world, monkeypatch):
    item = run(world, monkeypatch, [{"ok": False, "needs_human": "Please log in"}])
    assert len(world["calls"]) == 1 and item["status"] == "needs_you" and "log in" in item["message"].lower()


def test_scheduled_posts_do_not_trigger_a_submit_reminder_yet(world, monkeypatch):
    item = run(world, monkeypatch, [{"ok": True, "result": "Scheduled", "link": ""}], schedule_for="2026-01-01 18:00")
    assert item["status"] == "scheduled" and not db.rows("SELECT * FROM submissions")


# ------------------------------------------------------------------ Remotion (optional) and the ffmpeg fallback
WORDS = [{"word": "no", "start": 10.0, "end": 10.4}, {"word": "way.", "start": 10.4, "end": 10.9}, {"word": "that", "start": 11.2, "end": 11.5},
         {"word": "was", "start": 11.5, "end": 11.8}, {"word": "insane", "start": 11.8, "end": 12.4}]


def test_props_follow_the_same_safe_areas_and_caption_grouping_as_ffmpeg():
    cfg = config.load()
    p = remotion_engine.build_props(cfg, "job_x/source.mp4", (1920, 1080), 10.0, 20.0, "WAIT FOR IT", WORDS, "Streamer: twitch.tv/ninja", "facecam", "reels")
    assert (p["hookTop"], p["capBottom"]) == (680, 560) and p["duration"] == 10.0
    assert [[w["text"] for w in c["words"]] for c in p["chunks"]] == [["no", "way."], ["that", "was", "insane"]]
    assert p["chunks"][0]["start"] == 0.0 and p["footer"].startswith("Streamer")
    split = remotion_engine.build_props(cfg, "j/s.mp4", (1920, 1080), 10.0, 20.0, "", [], "", "split", None, "j/filler.mp4")
    assert split["capBottom"] == 990 and split["filler"] == "j/filler.mp4"


def test_remotion_render_builds_the_cli_call_and_cleans_up(monkeypatch, tmp_path):
    proj = tmp_path / "remotion"
    (proj / "src").mkdir(parents=True)
    monkeypatch.setattr(remotion_engine, "PROJECT", proj)
    monkeypatch.setattr(remotion_engine, "ready", lambda: True)
    monkeypatch.setattr(remotion_engine, "node_exe", lambda: "node")
    monkeypatch.setattr(remotion_engine, "cli_js", lambda: proj / "cli.js")
    monkeypatch.setattr(remotion_engine, "_probe_size", lambda p: (1920, 1080))
    monkeypatch.setattr(remotion_engine, "_cache_bytes", lambda: 1 << 30)   # would otherwise ask nvidia-smi
    calls = []

    def fake_run(cmd, **k):
        calls.append(cmd)
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"v")
        else:
            Path([a for a in cmd if a.endswith(".mp4")][0]).write_bytes(b"v")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(remotion_engine.subprocess, "run", fake_run)
    out = remotion_engine.render(config.load(), Path("src.mp4"), 5, 25, tmp_path / "out", "HOOK", WORDS, "credit", "blur", "tiktok", "tiktok.mp4")
    assert out.exists() and calls[0][0] == "ffmpeg" and "render" in calls[1] and "Clip" in calls[1]
    assert any(a.startswith("--props=") for a in calls[1]) and any(a.startswith("--public-dir=") for a in calls[1])
    assert not list((proj / "public").glob("job_*"))  # the temporary job folder is removed


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_broken_remotion_falls_back_to_ffmpeg(monkeypatch, tmp_path):
    src = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", "2", "-shortest", "-pix_fmt", "yuv420p", str(src)], check=True)
    monkeypatch.setattr(remotion_engine, "ready", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("Remotion render failed: kaboom")
    monkeypatch.setattr(remotion_engine, "render", boom)
    cfg = {**config.load(), "render": {"engine": "remotion", "layout": "blur", "captions": True}}
    out = edit.render(cfg, src, 0, 1.5, tmp_path / "o", "HOOK", [], "credit", out_name="final.mp4")
    assert out.exists() and out.stat().st_size > 1000
    assert [r for r in db.rows("SELECT step FROM activity WHERE place='edit'") if "used ffmpeg instead" in r["step"]]


def test_remotion_setup_row_and_node_download_lookup(monkeypatch):
    monkeypatch.setattr(setup_steps, "remotion_ready", lambda: False)
    it = health.check_remotion(config.load())
    assert it["group"] == "optional" and it["fix"]["action"] == "remotion" and "license" in it["problem"]
    assert "remotion" in health.ACTIONS

    class R:
        def raise_for_status(self): pass
        def json(self): return [{"version": "v25.0.0", "lts": False, "files": ["win-x64-zip"]}, {"version": "v22.9.0", "lts": "Jod", "files": ["win-x64-zip"]}]
    monkeypatch.setattr(setup_steps.requests, "get", lambda *a, **k: R())
    assert setup_steps._node_url() == "https://nodejs.org/dist/v22.9.0/node-v22.9.0-win-x64.zip"
