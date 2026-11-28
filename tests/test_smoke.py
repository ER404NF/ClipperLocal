"""Smoke tests: the engine imports, the crew is Agent + production only, and a hand-off works without a real AI model."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import brain, db, server, team, tools  # noqa: E402


def test_crew_is_agent_plus_production():
    assert list(team.ROLES) == ["agent", "clipper_a", "clipper_b"]
    assert set(team.TEAM_OF_ROOM) == {"agent", "production"}
    assert set(brain.TEAMS) == {"shared", "production", "learning"}


def test_handoff_only_targets_existing_crews():
    assert tools.SCHEMAS["handoff"][1]["properties"]["to"]["enum"] == ["agent", "production"]


def test_agent_cannot_use_production_tools():
    res, _ = tools.run("agent", "start_hunt", {})
    assert "Not your job" in res["error"]


def test_no_coding_crew_routes_left():
    paths = [getattr(r, "path", "") for r in server.app.routes]
    assert not [p for p in paths if "/api/changes" in p]


def test_agent_hands_work_to_production(monkeypatch):
    answers = iter([
        {"content": "", "tool_calls": [{"function": {"name": "handoff", "arguments": {"to": "production", "request": "hunt clips"}}}]},
        {"content": "Handed to the production crew."},
        {"content": "On it."},
    ])
    monkeypatch.setattr(team, "call_model", lambda *a, **k: next(answers))
    team.run("agent", "please clip today's best moments", room="agent")
    events = db.rows("SELECT content FROM chat WHERE room='production' AND role='event'")
    assert any("hunt clips" in e["content"] for e in events)
