"""Campaign scouting: facts must be grounded in the page, the lifecycle works, and applied campaigns unlock the streamer."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import agent_browser, brain, browser_ctl, config, db, llm, opps, team, tools  # noqa: E402

PAGE = ("Ninja Clips: a clipping campaign. Clip Ninja's streams and post to TikTok, Instagram Reels or YouTube Shorts. "
        "Earn $2.50 per 1,000 views. Minimum payout $50. Credit the streamer in every caption. Apply with the Join button.")
CAMPAIGN = {"is_campaign": True, "title": "Ninja Clips", "streamer": "Ninja", "payout_text": "Earn $2.50 per 1,000 views", "rate_per_1k": 2.5,
            "currency": "USD", "platforms": ["tiktok", "youtube"], "credit_line": "Streamer: twitch.tv/ninja",
            "how_to_apply": ["Press the Join button"], "evidence": ["Earn $2.50 per 1,000 views", "Minimum payout $50"]}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    db.q("DELETE FROM opportunities")
    db.q("DELETE FROM campaigns")
    db.q("DELETE FROM chat")
    monkeypatch.setattr(agent_browser, "pause", lambda: None)
    monkeypatch.setattr(llm, "available", lambda cfg: True)
    yield


def stub_web(monkeypatch, pages: dict, answers):
    monkeypatch.setattr(agent_browser, "read_page", lambda url, use_browser=None: {"url": url, "title": "", "text": pages[url], "links": []})
    monkeypatch.setattr(team, "ask_json", lambda system, user, images=None, role=None: answers(system, user))


def agent_messages():
    return db.rows("SELECT * FROM chat WHERE room='agent' AND role='assistant' ORDER BY id")


# ------------------------------------------------------------------ grounding
def test_real_facts_are_kept_and_marked_high_confidence():
    g = opps.grounded(CAMPAIGN, PAGE)
    assert g["rate_per_1k"] == 2.5 and g["confidence"] == "high" and len(g["evidence"]) == 2


def test_invented_pay_and_quotes_are_dropped():
    made_up = {**CAMPAIGN, "payout_text": "Earn $9 per 1,000 views plus a weekly bonus", "rate_per_1k": 9,
               "evidence": ["The streamer pays every Friday without exception"]}
    g = opps.grounded(made_up, PAGE)
    assert g["rate_per_1k"] is None and g["payout_text"] == "" and g["evidence"] == []
    assert g["confidence"] == "low" and g["unverified"]


def test_urls_are_canonical():
    assert opps.canon("https://Whop.com/c/ninja/?utm_source=x&ref=y#top") == "https://whop.com/c/ninja"


# ------------------------------------------------------------------ scouting
def test_scout_saves_campaigns_posts_a_card_and_does_not_duplicate(monkeypatch):
    monkeypatch.setattr(opps, "_candidates", lambda cfg, focus, hint: ["https://example.test/ninja", "https://example.test/blog"])
    stub_web(monkeypatch, {"https://example.test/ninja": PAGE, "https://example.test/blog": "A long blog post about gaming. " * 20},
             lambda system, user: CAMPAIGN if "example.test/ninja" in user else {"is_campaign": False})
    res = opps.scout(daily=True)
    assert res["ok"] and len(res["new"]) == 1
    o = opps.get(res["new"][0])
    assert o["status"] == "found" and o["streamer"] == "ninja" and o["confidence"] == "high" and o["rate_per_1k"] == 2.5
    msgs = agent_messages()
    assert "Today I found 1 new campaign" in msgs[-1]["content"] and '"opportunities"' in msgs[-1]["data"]
    again = opps.scout()
    assert again["new"] == [] and len(opps.listing()) == 1
    assert "nothing new" in agent_messages()[-1]["content"]


def test_scout_without_ai_says_so(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda cfg: False)
    assert opps.scout()["ok"] is False
    assert "AI engine isn't running" in agent_messages()[-1]["content"]


# ------------------------------------------------------------------ lifecycle
def seed(status="found"):
    oid, _ = opps._save(opps.grounded(CAMPAIGN, PAGE), {"url": "https://example.test/ninja", "title": "x"})
    if status != "found":
        db.q("UPDATE opportunities SET status=? WHERE id=?", (status, oid))
    return oid


def test_applying_unlocks_the_streamer_and_tracks_money(monkeypatch):
    monkeypatch.setattr(opps.threading, "Thread", lambda target=None, args=(), **k: type("T", (), {"start": lambda self: None})())
    oid = seed()
    assert not [s for s in config.load()["streamers"] if s["name"] == "ninja"]
    opps.set_status(oid, "applied")
    s = next(x for x in config.load()["streamers"] if x["name"] == "ninja")
    assert s["allowed"] == ["tiktok", "youtube"] and s["credit"] == "Streamer: twitch.tv/ninja"
    assert db.one("SELECT status, rate FROM campaigns")["status"] == "in review"
    opps.set_status(oid, "paid", amount=120)
    assert db.one("SELECT earned FROM campaigns")["earned"] == 120
    assert not [s for s in config.load()["streamers"] if s["name"] == "ninja"]  # paid campaigns no longer unlock clipping
    opps.set_status(seed_other := seed(), "dismissed")
    with pytest.raises(ValueError):
        opps.set_status(seed_other, "banana")


def test_interested_explains_how_to_apply():
    oid = seed()
    opps.set_status(oid, "interested")
    text = agent_messages()[-1]["content"]
    assert "Press the Join button" in text and "applied" in text


def test_study_writes_a_playbook_tells_what_is_missing_and_briefs_the_crew(monkeypatch):
    oid = seed("applied")
    playbook = {"summary": "Clip Ninja and post.", "what_to_clip": ["funny moments"], "allowed_platforms": ["tiktok", "youtube"],
                "credit_and_tags": "Streamer: twitch.tv/ninja", "how_to_submit": ["Paste the post link in the campaign dashboard"],
                "min_payout": "$50", "evidence": ["Minimum payout $50", "A quote that is not on the page at all"]}
    stub_web(monkeypatch, {"https://example.test/ninja": PAGE}, lambda system, user: playbook)
    res = opps.study(oid)
    assert res["ok"]
    pb = opps.get(oid)["playbook"]
    assert pb["evidence"] == ["Minimum payout $50"]  # the made-up quote was dropped
    assert any("How you get paid isn't stated" in q for q in pb["open_questions"])
    text = agent_messages()[-1]["content"]
    assert "Not stated on the pages" in text and "Paste the post link" in text and "$50" in text
    note = brain.get(brain.slugify("Campaign - Ninja Clips"))
    assert note and note["team"] == "shared" and "funny moments" in note["body"]
    assert [e for e in db.rows("SELECT content FROM chat WHERE room='production' AND role='event'") if "Ninja Clips" in e["content"]]


# ------------------------------------------------------------------ safety and job boundaries
def test_research_browser_never_applies_logs_in_or_types_outside_search():
    assert browser_ctl.research_blocked("click", "Apply now")
    assert browser_ctl.research_blocked("click", "Join campaign")
    assert browser_ctl.research_blocked("click", "Log in")
    assert not browser_ctl.research_blocked("click", "Read the rules")
    assert browser_ctl.research_blocked("type", "Email address")
    assert not browser_ctl.research_blocked("type", "Search campaigns")
    assert browser_ctl.research_blocked("upload", "")


def test_payment_and_login_pages_are_refused():
    assert not agent_browser.host_ok("https://www.paypal.com/checkout")
    assert not agent_browser.host_ok("https://accounts.google.com/signin")
    assert agent_browser.host_ok("https://whop.com/discover")
    assert not agent_browser.host_ok("file:///C:/secrets.txt")


def test_only_the_agent_scouts_but_everyone_can_read_campaigns():
    res, _ = tools.run("clipper_a", "scout_campaigns", {})
    assert "Not your job" in res["error"]
    assert "campaigns" in tools.run("clipper_a", "list_opportunities", {})[0]
    assert "campaigns" in tools.run("agent", "list_opportunities", {})[0]


def test_agent_records_progress_through_the_tool(monkeypatch):
    monkeypatch.setattr(opps.threading, "Thread", lambda target=None, args=(), **k: type("T", (), {"start": lambda self: None})())
    oid = seed()
    res, extra = tools.run("agent", "opportunity_update", {"id": oid, "status": "applied"})
    assert res["status"] == "applied" and extra == {"opportunities": [oid]}
    ctx = tools.context_for("agent")
    assert "open_campaigns" in ctx
