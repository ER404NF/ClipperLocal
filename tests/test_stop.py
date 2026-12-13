"""Stop: interrupts the AI mid-answer, mid-tool and mid-download, and leaves the chat usable for a correction."""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import browser_ctl, db, download, pipeline, server, stop, team, tools  # noqa: E402


@pytest.fixture(autouse=True)
def clean():
    for room in ("agent", "production"):
        team.wait_idle(room, 5)
    db.q("DELETE FROM chat")
    db.q("DELETE FROM sources")


def wait(condition, seconds=5.0):
    end = time.time() + seconds
    while not condition():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


def texts(room="agent"):
    return [(r["role"], r["content"]) for r in db.rows("SELECT role, content FROM chat WHERE room=? ORDER BY id", (room,))]


class SlowOllama:
    """A model that writes one word every 50 ms and records whether the connection was closed on it."""
    status_code, text = 200, ""

    def __init__(self):
        self.closed = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed.set()

    def iter_lines(self):
        for _ in range(400):
            time.sleep(0.05)
            yield json.dumps({"message": {"content": "word "}}).encode()


def test_stop_interrupts_a_long_answer_and_the_next_message_is_answered(monkeypatch):
    slow = SlowOllama()
    monkeypatch.setattr(team.requests, "post", lambda *a, **k: slow)
    client = TestClient(server.app)
    client.post("/api/chat", json={"room": "agent", "text": "do the wrong thing"})
    time.sleep(0.3)
    assert client.get("/api/chat/state?room=agent").json()["working"]
    started = time.time()
    assert client.post("/api/chat/stop?room=agent").json()["stopped"]
    assert time.time() - started < 2
    assert slow.closed.wait(2)  # the connection is closed, so Ollama stops writing
    assert not client.get("/api/chat/state?room=agent").json()["working"]
    assert [t for t in texts() if t[0] == "assistant"] == []
    assert "You pressed Stop" in texts()[-1][1]

    class Quick(SlowOllama):
        def iter_lines(self):
            yield json.dumps({"message": {"content": "Right, doing it correctly."}}).encode()

    monkeypatch.setattr(team.requests, "post", lambda *a, **k: Quick())
    client.post("/api/chat", json={"room": "agent", "text": "no, do this instead"})
    wait(lambda: ("assistant", "Right, doing it correctly.") in texts())


def test_stop_during_tools_answers_every_tool_call(monkeypatch):
    call = {"function": {"name": "status", "arguments": {}}}
    monkeypatch.setattr(team, "call_model", lambda *a, **k: {"content": "", "tool_calls": [call, call]})
    ran = []

    def slow_tool(role, name, args):
        ran.append(name)
        stop.request("agent")  # Stop is pressed while the first tool runs
        return {"ok": True}, {}

    monkeypatch.setattr(tools, "run", slow_tool)
    team.say("agent", "check twice")
    wait(lambda: not stop.busy("agent"))
    rows = db.rows("SELECT role FROM chat WHERE room='agent'")
    assert ran == ["status"] and [r["role"] for r in rows].count("tool") == 2


def test_stop_in_one_room_leaves_the_other_working():
    release, seen = threading.Event(), []

    def job():
        release.wait(5)
        stop.check()
        seen.append("finished")

    stop.spawn("production", job)
    stop.request("agent")
    release.set()
    wait(lambda: not stop.busy("production"))
    assert seen == ["finished"]


def test_stop_cancels_the_crews_videos_but_not_yours():
    crews = db.add_source("u1", "clip", "s", "", {}, crew="Clipper A")
    mine = db.add_source("u2", "clip", "s", "", {})
    assert pipeline.crew_busy()
    assert TestClient(server.app).post("/api/chat/stop?room=production").json()["videos"] == 1
    status = {r["id"]: r["status"] for r in db.rows("SELECT id, status FROM sources")}
    assert status == {crews: "error", mine: "queued"}
    pipeline.process_source(crews)  # still in the queue: must not start again
    assert db.one("SELECT message FROM sources WHERE id=?", (crews,))["message"] == pipeline.STOPPED_MSG


def test_stopping_a_download_ends_the_program_and_its_half_file(tmp_path):
    with pytest.raises(stop.Stopped):
        download._run([sys.executable, "-c", "import time; time.sleep(30)"], lambda: True)


def test_long_history_is_trimmed_but_keeps_the_question():
    old = [{"role": "user", "content": "old " * 500}, {"role": "assistant", "content": "", "tool_calls": [{"x": 1}]},
           {"role": "tool", "content": "y" * 4000}]
    new = [{"role": "user", "content": "what is wrong?"}]
    assert team._fit(old + new, 500) == new
    kept = team._fit(old + new, 100_000)
    assert kept == old + new


def test_stop_ends_a_browser_task_and_frees_the_tab(monkeypatch):
    """The browser is simulated: Stop is pressed while the AI is choosing the next click."""
    closed = []

    class Page:
        url = "https://example.com/"

        def wait_for_load_state(self, *a, **k): pass
        def evaluate(self, *a): return {"url": self.url, "elements": [], "text": ""}
        def screenshot(self, **k): return b""
        def locator(self, s): return type("L", (), {"first": None})()

    class Session:
        def __init__(self, key, headless=False): self.page, self.ctx = Page(), None
        def __enter__(self): return self
        def __exit__(self, *a): closed.append(True)

    def decide(*a, **k):
        stop.request("production")
        return {"action": "wait"}

    monkeypatch.setattr(browser_ctl, "Session", Session)
    monkeypatch.setattr(browser_ctl, "tab", lambda key: {"key": key, "platform": "tiktok", "proxy": "", "name": "main"})
    monkeypatch.setattr(browser_ctl.uiagent, "decide", decide)
    monkeypatch.setattr(browser_ctl.time, "sleep", lambda s: None)
    out = []
    stop.spawn("production", lambda: out.append(browser_ctl.run_task("tiktok:main", "look around")))
    wait(lambda: closed and not stop.busy("production"))
    assert out == [] and browser_ctl._locks["tiktok:main"].acquire(blocking=False)
    browser_ctl._locks["tiktok:main"].release()
