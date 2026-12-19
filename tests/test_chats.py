"""Saved chats: a new chat keeps the old ones, deleting is by hand, and an answer lands in the chat that asked."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import config, discover, server, stop, team, tools  # noqa: E402

client = TestClient(server.app)


def _wait(what, seconds=5):
    end = time.time() + seconds
    while not what():
        assert time.time() < end
        time.sleep(0.05)


def test_new_chat_keeps_the_old_one_and_delete_removes_only_that_one(monkeypatch):
    monkeypatch.setattr(team, "call_model", lambda messages, *a, **k: {"content": f"seen {len(messages) - 1}"})
    first = client.post("/api/chat/threads").json()["id"]
    client.post("/api/chat", json={"text": "first topic", "thread": first})
    _wait(lambda: not stop.busy("agent"))
    second = client.post("/api/chat/threads").json()["id"]
    assert second != first and client.get("/api/chat").json() == []
    assert client.post("/api/chat/threads").json()["id"] == second  # an unused chat is reused, not piled up
    client.post("/api/chat", json={"text": "second topic", "thread": second})
    _wait(lambda: not stop.busy("agent"))
    assert client.get("/api/chat").json()[-1]["content"] == "seen 1"  # the model doesn't see the other chat
    titles = {t["id"]: t["title"] for t in client.get("/api/chat/threads").json()}
    assert titles[first] == "first topic" and titles[second] == "second topic"
    assert client.delete(f"/api/chat/threads/{second}").json()["ok"]
    assert [m["content"] for m in client.get(f"/api/chat?thread={first}").json()] == ["first topic", "seen 1"]
    assert second not in [t["id"] for t in client.get("/api/chat/threads").json()]
    assert client.post("/api/chat", json={"text": "hi", "thread": second}).status_code == 404


def test_an_answer_goes_to_the_chat_that_asked_even_after_a_new_one_is_opened(monkeypatch):
    go = []

    def slow(*a, **k):
        _wait(lambda: go)
        return {"content": "late answer"}
    monkeypatch.setattr(team, "call_model", slow)
    asked = client.post("/api/chat/threads").json()["id"]
    client.post("/api/chat", json={"text": "question", "thread": asked})
    other = client.post("/api/chat/threads").json()["id"]
    go.append(1)
    _wait(lambda: not stop.busy("agent"))
    assert client.get(f"/api/chat?thread={asked}").json()[-1]["content"] == "late answer"
    assert client.get(f"/api/chat?thread={other}").json() == []


def test_a_past_stream_is_cut_in_parts_not_whole():
    v = "https://www.twitch.tv/videos/123"
    assert discover.vod_window(v, None, None) == (0, 1800)
    assert discover.vod_window(v + "?t=1h2m3s", None, None) == (3723, 5523)
    assert discover.vod_window(v, 600, None) == (600, 2400)
    assert discover.vod_window(v, 600, 700) == (600, 700)
    assert discover.vod_window("https://youtu.be/abc", None, None) == (None, None)
    assert discover.clock(3723) == "1:02:03"


def test_the_crew_is_told_it_has_twitch_and_the_manager_hands_video_work_over():
    config.save_setting("twitch", "client_id", "abc")
    config.save_setting("twitch", "client_secret", "def")
    assert "You have it" in tools.context_for("clipper_a")
    assert "production crew uses it" in tools.context_for("agent")
    config.save_setting("twitch", "client_id", "")
    config.save_setting("twitch", "client_secret", "")
    assert "Not connected" in tools.context_for("clipper_b")
