"""A failing AI must never look like a working one: scoring failures are visible, and Setup check asks the model a real question."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import config, health, llm, models, pipeline  # noqa: E402


def test_a_failed_scoring_call_is_marked_with_its_error(monkeypatch):
    def boom(cfg, system, user):
        raise RuntimeError("model 'x' not found")
    monkeypatch.setattr(llm, "ask_json", boom)
    meta = llm.score_window(config.load(), "ninja", "oh my god no way", "loud")
    assert meta["fallback"] is True and "not found" in meta["error"] and meta["score"] == 0
    assert "failed" in meta["reason"]


def test_a_good_scoring_call_is_not_marked(monkeypatch):
    monkeypatch.setattr(llm, "ask_json", lambda cfg, s, u: {"score": 8, "hook": "H", "title": "T", "description": "d", "reason": "r"})
    assert "fallback" not in llm.score_window(config.load(), "ninja", "x", "y")


def test_the_operator_is_warned_when_clips_were_not_scored():
    assert pipeline.scoring_warning([{"score": 7}, {"score": 6}]) == ""
    w = pipeline.scoring_warning([{"fallback": True, "error": "HTTPError: 404"}, {"score": 7}, {"fallback": True, "error": "HTTPError: 404"}])
    assert "2 of 3" in w and "HTTPError: 404" in w and "placeholders" in w and "Setup check" in w


@pytest.fixture
def installed(monkeypatch):
    name = config.load()["team"]["model"]
    monkeypatch.setattr(llm, "available", lambda cfg: True)
    monkeypatch.setattr(models, "installed", lambda: [{"name": name, "size_gb": 6.0}])
    monkeypatch.setattr(models, "capabilities", lambda n: ["completion", "tools"])
    monkeypatch.setattr(health, "hardware", lambda: (8.0, 32.0))


def test_setup_check_fails_a_model_that_is_installed_but_does_not_answer(monkeypatch, installed):
    monkeypatch.setattr(llm, "ping_status", lambda cfg: (False, "Ollama has no model called 'x'"))
    it = health.check_model(config.load())
    assert not it["ok"] and "didn't answer a test question" in it["problem"] and it["fix"]["kind"] == "model"


def test_setup_check_passes_a_model_that_answers(monkeypatch, installed):
    monkeypatch.setattr(llm, "ping_status", lambda cfg: (True, "answers"))
    it = health.check_model(config.load())
    assert it["ok"] and "answers" in it["detail"]
    monkeypatch.setattr(llm, "ping_status", lambda cfg: (None, ""))
    assert health.check_model(config.load())["ok"]   # not tested yet: don't cry wolf


class R:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


def test_the_test_question_explains_each_kind_of_failure(monkeypatch):
    cfg = config.load()
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: R(404, "model not found"))
    ok, msg = llm._do_ping(cfg)
    assert not ok and "no model called" in msg
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: R(500, "boom"))
    assert "Ollama error 500" in llm._do_ping(cfg)[1]
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: R(200, "{}"))
    assert llm._do_ping(cfg) == (True, "answers")

    def refused(*a, **k):
        raise llm.requests.ConnectionError("refused")
    monkeypatch.setattr(llm.requests, "post", refused)
    assert "can't reach Ollama" in llm._do_ping(cfg)[1]


def test_the_cached_answer_is_reused_and_refreshed(monkeypatch):
    cfg = config.load()
    calls = []
    monkeypatch.setattr(llm, "_do_ping", lambda c: calls.append(1) or (True, "answers"))
    llm._ping.update(model=None, at=0.0, ok=None, msg="", busy=False)
    assert llm.ping_status(cfg)[0] in (None, True)       # the first call starts the background test
    end = time.time() + 3
    while llm._ping["busy"] and time.time() < end:
        time.sleep(0.02)
    assert llm.ping_status(cfg) == (True, "answers") and len(calls) == 1   # fresh: no second test
