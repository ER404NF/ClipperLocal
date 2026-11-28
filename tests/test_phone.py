"""Phone control with a simulated Android (no phone needed): reading the screen, tapping, typing, scrolling, copying the video in,
practice mode, and the Italy-box rule. Real-device behaviour (Edits' screens, USB debugging) still needs a real phone."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import android, config, uiagent  # noqa: E402

XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node class="android.widget.FrameLayout" bounds="[0,0][1080,2400]" clickable="false" text="">
    <node class="android.widget.TextView" text="Edits" bounds="[40,100][300,180]" clickable="false"/>
    <node class="android.widget.Button" text="New project" bounds="[100,400][500,520]" clickable="true"/>
    <node class="android.widget.EditText" text="" content-desc="Caption" bounds="[100,700][980,900]" clickable="true"/>
    <node class="android.widget.Button" text="Share" bounds="[600,2100][1000,2220]" clickable="true"/>
    <node class="android.view.View" text="" bounds="[0,0][2,2]" clickable="true"/>
  </node>
</hierarchy>"""


def test_the_screen_becomes_a_numbered_list_with_tap_points():
    els = android.parse_ui(XML)
    labels = {e["label"]: e for e in els}
    assert labels["New project"]["kind"] == "button" and (labels["New project"]["x"], labels["New project"]["y"]) == (300, 460)
    assert labels["Caption"]["kind"] == "input" and labels["Share"]["kind"] == "button"
    assert [e["id"] for e in els] == list(range(1, len(els) + 1))
    assert not [e for e in els if e["box"][2] - e["box"][0] < 4]   # tiny invisible views are skipped


@pytest.fixture
def phone(monkeypatch, tmp_path):
    cmds = {"shell": [], "adb": []}
    monkeypatch.setattr(android, "status", lambda: {"connected": True, "vpn": True, "error": "", "model": "Test phone"})
    monkeypatch.setattr(android, "shell", lambda c, timeout=60: cmds["shell"].append(c) or "")
    monkeypatch.setattr(android, "adb", lambda *a, **k: cmds["adb"].append(a) or "")
    monkeypatch.setattr(android, "edits_package", lambda: "com.instagram.edits")
    monkeypatch.setattr(android, "dump_ui", lambda: android.parse_ui(XML))
    png = tmp_path / "screen.png"
    png.write_bytes(b"png")
    monkeypatch.setattr(android, "screenshot", lambda: png)
    monkeypatch.setattr(android.time, "sleep", lambda s: None)
    config.save_setting("autopilot", "require_italy_box", True)
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"v" * 100)
    return {"cmds": cmds, "video": str(video)}


def scripted(monkeypatch, steps):
    it = iter(steps)
    monkeypatch.setattr(uiagent, "decide", lambda *a, **k: next(it)(a[4]))


def lab(els, name):
    return next(e["id"] for e in els if e["label"] == name)


def test_the_video_is_copied_in_edits_is_opened_and_the_crew_taps_types_and_scrolls(phone, monkeypatch):
    scripted(monkeypatch, [lambda e: {"action": "click", "id": lab(e, "New project")},
                           lambda e: {"action": "type", "id": lab(e, "Caption"), "text": "Insane clip è the best! #gta6"},
                           lambda e: {"action": "scroll", "direction": "up"},
                           lambda e: {"action": "scroll"},
                           lambda e: {"action": "click", "id": lab(e, "Share")},
                           lambda e: {"action": "done", "result": "Shared as a Reel"}])
    res = android.run_task("Post it", [phone["video"]], who="Clipper B")
    sh = phone["cmds"]["shell"]
    assert res["ok"] and res["result"] == "Shared as a Reel"
    assert any(a[0] == "push" and a[1] == phone["video"] for a in phone["cmds"]["adb"])            # the video went to the phone
    assert any("monkey -p com.instagram.edits" in c for c in sh)                                      # Edits was opened
    assert "input tap 300 460" in sh and "input tap 540 800" in sh and "input tap 800 2160" in sh     # New project, Caption, Share
    assert "input swipe 540 700 540 1500 300" in sh and "input swipe 540 1500 540 700 300" in sh      # up and down
    typed = [c for c in sh if c.startswith("input text")][0]
    assert "%s" in typed and "è" not in typed                                                         # spaces escaped; accents can't be typed by adb


def test_practice_mode_stops_before_the_share_button(phone, monkeypatch):
    scripted(monkeypatch, [lambda e: {"action": "click", "id": lab(e, "New project")},
                           lambda e: {"action": "click", "id": lab(e, "Share")}])
    res = android.run_task("Post it", [phone["video"]], who="Clipper B", dry_run=True)
    assert res["ok"] and res["dry_run"] and "Stopped before pressing 'Share'" in res["result"] and Path(res["proof"]).exists()
    assert "input tap 800 2160" not in phone["cmds"]["shell"]


def test_the_phone_must_be_on_the_italy_box(phone, monkeypatch):
    monkeypatch.setattr(android, "status", lambda: {"connected": True, "vpn": False, "error": ""})
    res = android.run_task("Post it", [phone["video"]])
    assert res["ok"] is False and "Italy box" in res["error"] and not phone["cmds"]["adb"]


def test_a_missing_phone_says_what_to_do(phone, monkeypatch):
    monkeypatch.setattr(android, "status", lambda: {"connected": False, "vpn": False, "error": "Tap 'Allow' on the phone's USB debugging prompt."})
    assert "Allow" in android.run_task("Post it", [phone["video"]])["error"]


def test_a_missing_edits_app_is_reported(phone, monkeypatch):
    monkeypatch.setattr(android, "edits_package", lambda: None)
    assert "Edits isn't installed" in android.run_task("Post it", [phone["video"]])["error"]
