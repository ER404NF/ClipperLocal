"""Saved chats: a new chat keeps the old ones, deleting is by hand, and an answer lands in the chat that asked."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import config, db, discover, server, stop, team, tools  # noqa: E402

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
    assert discover.part(v, "vod") == {"start": None, "end": None, "pick": 1800}  # the app finds the liveliest part
    assert discover.part(v, "vod", 600) == {"start": 600, "end": 2400, "pick": None}
    assert discover.clock(3723) == "1:02:03"


def test_every_agent_is_told_in_its_main_instructions_that_it_has_twitch(monkeypatch):
    seen = []
    monkeypatch.setattr(team, "call_model", lambda messages, *a, **k: seen.append(messages[0]["content"]) or {"content": "ok"})
    config.save_setting("twitch", "client_id", "abc")
    config.save_setting("twitch", "client_secret", "def")
    try:
        for role in ("agent", "clipper_a", "clipper_b"):
            seen.clear()
            team.run(role, "find past streams", room=team.ROLES[role]["room"], max_steps=1)
            rules = seen[0].split("Current state:")[0]  # in the rules themselves, not in the state data
            assert "You HAVE access to Twitch, YouTube and Kick" in rules and "Never say you can't" in rules
    finally:
        config.save_setting("twitch", "client_id", "")
        config.save_setting("twitch", "client_secret", "")
    without_key = tools.twitch_line(config.load())  # everything but the game-wide search works without a key
    assert "You HAVE access" in without_key and "scope=game) needs one" in without_key


def test_the_agent_can_find_and_queue_past_streams_as_the_operators_own(monkeypatch):
    for name in ("find_videos", "start_processing", "process_link"):
        assert name in tools.ALLOWED["agent"]
    assert "review_clip" not in tools.ALLOWED["agent"]  # reviewing, editing and posting stay with the crew
    queued = []
    monkeypatch.setattr(db, "add_source", lambda *a, crew="", **k: queued.append(crew) or 1)
    monkeypatch.setattr(tools.pipeline, "submit", lambda *a, **k: None)
    monkeypatch.setattr(tools.discover, "look", lambda cfg, url: {"kind": "vod", "streamer": "somebody", "title": "", "duration": 9000})
    monkeypatch.setattr(tools.config, "streamer", lambda cfg, name: {"name": name})
    res, _ = tools.run("agent", "process_link", {"url": "https://www.twitch.tv/videos/1"})
    assert res["part_of_stream"].startswith("the liveliest 30 minutes")
    tools.run("clipper_a", "process_link", {"url": "https://www.twitch.tv/videos/1"})
    assert queued == ["", "Clipper A"]  # the crew's Stop leaves the Agent's videos alone
