"""Setup checks and fixes: they report what's missing, run fixes as a job, and fail with a message that says what to do."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import config, health, llm, models, setup_steps  # noqa: E402
from app.setup_steps import StepFailed  # noqa: E402


def by_id(items):
    return {i["id"]: i for i in items}


def test_ai_engine_down_is_required_and_fixable(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda cfg: False)
    monkeypatch.setattr(health.winenv, "ollama_exe", lambda: None)
    it = by_id(health.checks())["ollama"]
    assert not it["ok"] and it["group"] == "required"
    assert it["fix"]["kind"] == "auto" and it["fix"]["action"] == "ollama" and it["fix"]["size_mb"] > 0


def test_missing_model_offers_installed_models_and_a_download(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda cfg: True)
    monkeypatch.setattr(models, "installed", lambda: [{"name": "big-model:70b", "size_gb": 40.0}, {"name": "nomic-embed-text:latest", "size_gb": 0.3}])
    monkeypatch.setattr(models, "capabilities", lambda n: ["completion", "tools", "vision"] if n == "big-model:70b" else ["embedding"])
    monkeypatch.setattr(health, "hardware", lambda: (8.0, 32.0))
    it = by_id(health.checks())["model"]
    assert not it["ok"] and it["fix"]["kind"] == "model"
    assert [m["name"] for m in it["fix"]["installed"]] == ["big-model:70b"]  # embedding models can't chat
    assert it["fix"]["recommended"]["name"] == "qwen3.5:9b"


def test_model_without_tools_is_rejected(monkeypatch):
    cfg = config.load()
    name = cfg["team"]["model"]
    monkeypatch.setattr(llm, "available", lambda c: True)
    monkeypatch.setattr(models, "installed", lambda: [{"name": name, "size_gb": 5.0}])
    monkeypatch.setattr(models, "capabilities", lambda n: ["completion"])
    monkeypatch.setattr(health, "hardware", lambda: (8.0, 32.0))
    it = by_id(health.checks())["model"]
    assert not it["ok"] and "can't use tools" in it["problem"]


def test_summary_counts_and_flag_colour_inputs(monkeypatch):
    items = [health._item("a", "required", "A", False, problem="x"), health._item("b", "recommended", "B", False, problem="y"),
             health._item("c", "recommended", "C", True), health._item("d", "optional", "D", False, problem="z")]
    s = health._summarize(items)
    assert (s["required_fail"], s["recommended_fail"], s["optional_fail"], s["total_fail"]) == (1, 1, 1, 3)
    assert s["first"] == "A"


def test_a_crashing_check_does_not_hide_the_others(monkeypatch):
    def boom(cfg):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(health, "CHECKS", [boom, lambda cfg: health._item("ok", "required", "Fine", True)])
    items = health.checks()
    assert {i["id"] for i in items} == {"boom", "ok"}
    assert not by_id(items)["boom"]["ok"] and "kaboom" in by_id(items)["boom"]["problem"]


def wait_job(timeout=10):
    end = time.time() + timeout
    while health.JOB["state"] == "running" and time.time() < end:
        time.sleep(0.05)
    return health.JOB


def test_fix_job_runs_in_order_reports_progress_and_failures(monkeypatch):
    calls = []

    def good(arg=None):
        setup_steps.say("    thing: 50%  (1 of 2 MB)")
        calls.append("good")

    def bad(arg=None):
        calls.append("bad")
        raise StepFailed("The download site refused the connection.")

    monkeypatch.setitem(health.ACTIONS, "adb", ("Phone tools", good))
    monkeypatch.setitem(health.ACTIONS, "ffmpeg", ("Video tools", bad))
    monkeypatch.setattr(health, "refresh", lambda force_phone=False: [])
    health.start_fix([{"action": "adb"}, {"action": "ffmpeg"}])
    job = wait_job()
    assert job["state"] == "done" and calls == ["bad", "good"]  # ffmpeg is ordered before adb
    states = {i["id"]: i for i in job["items"]}
    assert states["adb"]["state"] == "done" and states["adb"]["pct"] == 100
    assert states["ffmpeg"]["state"] == "failed" and "Try again" in states["ffmpeg"]["message"]
    assert setup_steps.SINK is None


def test_second_fix_is_refused_while_one_runs(monkeypatch):
    monkeypatch.setitem(health.ACTIONS, "adb", ("Phone tools", lambda arg=None: time.sleep(0.4)))
    monkeypatch.setattr(health, "refresh", lambda force_phone=False: [])
    health.start_fix([{"action": "adb"}])
    with pytest.raises(RuntimeError):
        health.start_fix([{"action": "adb"}])
    wait_job()


def test_unknown_fix_is_refused():
    with pytest.raises(ValueError):
        health.start_fix([{"action": "format-the-disk"}])


def test_errors_are_explained_in_plain_words():
    import requests
    assert "internet" in health.explain(requests.ConnectionError("x"))
    assert health.explain(StepFailed("Disk full.")).endswith("Press Try again.")
    assert health.explain(StepFailed("Nope. Press Try again.")).count("Try again") == 1


def test_italy_box_address_is_validated(monkeypatch):
    with pytest.raises(ValueError):
        health.save_input("italy_box", {"address": "100.1.2.3"})
    monkeypatch.setattr(health.network, "check", lambda cfg=None: {"ok": False, "error": "Italy box not reachable: Timeout"})
    res = health.save_input("italy_box", {"address": "socks5://100.1.2.3:1080"})
    assert res["ok"] is False and "Tailscale" in res["message"]
    assert config.load()["network"]["italy_box_proxy"] == "socks5://100.1.2.3:1080"


def test_twitch_keys_are_tested_before_they_are_saved(monkeypatch):
    class R:
        def __init__(self, code): self.status_code = code
    monkeypatch.setattr(health.requests, "post", lambda *a, **k: R(400))
    with pytest.raises(ValueError):
        health.save_input("twitch", {"client_id": "abc", "client_secret": "def"})
    assert not (config.load().get("twitch") or {}).get("client_id")
    monkeypatch.setattr(health.requests, "post", lambda *a, **k: R(200))
    def broken(cfg): raise RuntimeError("Twitch has no game called x")
    monkeypatch.setattr(health.discover, "live_streams", broken)
    res = health.save_input("twitch", {"client_id": "abc", "client_secret": "def"})
    assert not res["ok"] and "searching failed" in res["message"]  # a good token is not enough
    monkeypatch.setattr(health.discover, "live_streams", lambda cfg: [{}, {}])
    assert health.save_input("twitch", {"client_id": "abc", "client_secret": "def"})["ok"]
    assert config.load()["twitch"]["client_id"] == "abc"


def test_update_is_offered_only_when_a_newer_release_exists(monkeypatch):
    monkeypatch.setattr(health, "WINDOWS", True)
    monkeypatch.setattr(health, "current_version", lambda: "0.5.0")
    health._rel["data"] = {"tag": "v0.6.0", "version": "0.6.0", "installer_url": "https://example.invalid/x.exe", "sums_url": None, "page": ""}
    health._rel["at"] = time.time()
    it = health.check_update(config.load())
    assert not it["ok"] and it["fix"]["action"] == "update"
    health._rel["data"]["version"] = "0.5.0"
    assert health.check_update(config.load())["ok"]


def test_saved_keys_that_twitch_refuses_are_not_shown_as_set_up(monkeypatch):
    cfg = {"twitch": {"client_id": "abcd1234", "client_secret": "x"}}

    def refuse(_cfg):
        r = health.requests.Response()
        r.status_code = 403
        raise health.requests.HTTPError(response=r)
    monkeypatch.setattr(health.discover, "_headers", refuse)
    bad = health.check_twitch(cfg)
    assert not bad["ok"] and "refuses" in bad["problem"] and bad["fix"]["action"] == "twitch"
    monkeypatch.setattr(health.discover, "_headers", lambda c: {})
    good = health.check_twitch(cfg)
    assert good["ok"] and "1234" in str(good) and "abcd" not in str(good)
