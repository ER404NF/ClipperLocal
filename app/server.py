"""ClipperLocal engine API (used by the desktop app; also works in a normal browser).
Run: python -m app.server   ->  http://127.0.0.1:8765"""
import json
import os
import subprocess
import shutil
import sys
import threading
import time
import webbrowser
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (autopilot, brain, browser_ctl, channels, config, crew, db, discover, health, llm, models, fury, money, opps,
               network, phone, pipeline, stop, team, tools)

app = FastAPI(title="ClipperLocal engine")
TRUSTED_ORIGINS = {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
                   f"http://127.0.0.1:{config.PORT}", f"http://localhost:{config.PORT}", "null"}
app.add_middleware(CORSMiddleware, allow_origins=sorted(TRUSTED_ORIGINS - {"null"}), allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def only_our_screens(request, call_next):
    """Websites open in a normal browser can't drive the engine: requests that change things must come from the app."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin not in TRUSTED_ORIGINS:
        return Response("Forbidden", status_code=403)
    return await call_next(request)
app.mount("/media", StaticFiles(directory=config.CLIPS_DIR), name="media")


def _cfg():
    return config.load()


# ------------------------------------------------------------------ status
@app.get("/api/health")
def health_ok():
    return {"ok": True}


@app.get("/api/status")
def status():
    cfg = _cfg()
    tw = cfg.get("twitch") or {}
    return {"config_file": "config.yaml" if (config.ROOT / "config.yaml").exists() else "config.example.yaml",
            "ffmpeg": bool(shutil.which("ffmpeg")), "ollama": llm.available(cfg), "model": cfg["team"]["model"],
            "twitch": bool(tw.get("client_id") and tw.get("client_secret")),
            "monetization_mode": bool((cfg.get("clipping") or {}).get("monetization_mode")),
            "layout": (cfg.get("render") or {}).get("layout", "blur"), "queue": pipeline.queue_size(),
            "channels": channels.all_channels(cfg), "streamers": [s.get("name") for s in cfg.get("streamers") or []],
            "campaigns": {"new": db.one("SELECT COUNT(*) n FROM opportunities WHERE status='found'")["n"]},
            "setup": health.summary(), "version": health.current_version(), "update": health.update_info(),
            "assets": str(config.ASSETS), "italy_box": network.status(cached=True),
            "autopilot": {"enabled": bool(cfg["autopilot"].get("enabled")), "paused": browser_ctl.PAUSED.is_set()},
            "accent": (cfg.get("ui") or {}).get("accent", "#2F7BFF"),
            "review_count": db.one("SELECT COUNT(*) n FROM clips WHERE status IN ('ready','edited')")["n"]}


@app.post("/api/update")
def update_now():
    """Download the newest version, install it over this one and reopen the app."""
    if not health.update_info()["available"]:
        raise HTTPException(400, "There's no newer version to install.")
    try:
        health.start_fix([{"action": "update"}])
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


# ------------------------------------------------------------------ setup checklist + fixes
@app.get("/api/setup")
def setup_checks(refresh: bool = False):
    items = health.refresh(force_phone=True) if refresh or not health._cache["items"] else health._cache["items"]
    return {"items": items, "summary": health.summary(), "job": health.JOB, "version": health.current_version()}


class FixReq(BaseModel):
    fixes: list[dict]


@app.post("/api/setup/fix")
def setup_fix(f: FixReq):
    try:
        return health.start_fix(f.fixes)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.get("/api/setup/job")
def setup_job():
    return health.JOB


class SetupInput(BaseModel):
    values: dict


@app.post("/api/setup/input/{what}")
def setup_input(what: str, b: SetupInput):
    try:
        res = health.save_input(what, b.values)
    except ValueError as e:
        raise HTTPException(400, str(e))
    health.refresh()
    return res


# ------------------------------------------------------------------ campaigns (the Agent's scouting)
@app.get("/api/opps")
def opps_list(status: str = "", ids: str = ""):
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    return {"items": opps.listing(status or None, id_list or None), "scout": opps.SCOUT}


class ScoutReq(BaseModel):
    focus: str = ""


@app.post("/api/opps/scout")
def opps_scout(r: ScoutReq):
    if opps._scout_lock.locked():
        raise HTTPException(409, "Already searching. Wait for it to finish.")
    stop.spawn("agent", opps.scout, r.focus.strip())
    return {"ok": True}


class OppStatus(BaseModel):
    status: str
    note: str = ""
    amount: float | None = None


@app.post("/api/opps/{oid}/status")
def opps_status(oid: int, b: OppStatus):
    try:
        return opps.set_status(oid, b.status, b.note, b.amount)
    except ValueError as e:
        raise HTTPException(400, str(e))


class SubEdit(BaseModel):
    status: str | None = None
    link: str | None = None


@app.post("/api/opps/submissions/{sid}")
def opps_submission(sid: int, b: SubEdit):
    try:
        return opps.set_submission(sid, b.status, b.link)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/opps/{oid}/study")
def opps_study(oid: int):
    if not opps.get(oid):
        raise HTTPException(404)
    stop.spawn("agent", opps.study, oid)
    return {"ok": True}


class OppEdit(BaseModel):
    streamer: str | None = None
    credit_line: str | None = None
    notes: str | None = None


@app.patch("/api/opps/{oid}")
def opps_edit(oid: int, b: OppEdit):
    if not opps.get(oid):
        raise HTTPException(404)
    return opps.update_fields(oid, b.streamer, b.credit_line, b.notes)


@app.get("/api/board")
def board():
    return pipeline.board()


SETTABLE = {("clipping", "monetization_mode"), ("clipping", "clips_per_source"), ("render", "layout"), ("render", "watermark"),
            ("render", "captions"), ("team", "model"), ("team", "parallel"), ("network", "italy_box_proxy"),
            ("network", "expect_country"), ("network", "verify_tab_exit"), ("phone", "serial"), ("phone", "edits_package"), ("research", "provider"),
            ("research", "brave_key"), ("browser", "use_vision"), ("browser", "mode"), ("ui", "accent"),
            ("autopilot", "enabled"), ("autopilot", "timezone"), ("autopilot", "window_start"), ("autopilot", "window_end"),
            ("autopilot", "max_per_account_per_day"), ("autopilot", "require_italy_box"), ("autopilot", "min_score"),
            ("autopilot", "gap_minutes"), ("autopilot", "dry_run"), ("render", "engine"), ("scout", "enabled"), ("scout", "time"), ("scout", "focus"), ("scout", "sites"),
            ("scout", "max_pages")}


class Setting(BaseModel):
    section: str
    key: str
    value: bool | str | int | float


@app.post("/api/settings")
def set_setting(s: Setting):
    if (s.section, s.key) not in SETTABLE:
        raise HTTPException(400, "not changeable from the app")
    config.save_setting(s.section, s.key, s.value)
    return {"ok": True}


@app.get("/api/settings")
def get_settings():
    cfg = _cfg()
    return {sec: {k: cfg.get(sec, {}).get(k) for (s2, k) in SETTABLE if s2 == sec} for sec in {s for s, _ in SETTABLE}}


# ------------------------------------------------------------------ chat rooms
def _chat_rows(room: str, after: int = 0, thread: int = 0):
    rows = db.rows("SELECT * FROM chat WHERE room=? AND thread=? AND id>? ORDER BY id",
                   (room, thread or db.current_thread(room), after))
    actions = {a["id"]: a for a in db.rows("SELECT * FROM actions")}
    for r in rows:
        r["data"] = json.loads(r["data"] or "{}")
        aid = r["data"].get("action_id")
        if aid and aid in actions:
            a = actions[aid]
            r["action"] = {"id": aid, "status": a["status"], "summary": a["summary"]}
    return rows


@app.get("/api/chat")
def get_chat(room: str = "agent", after: int = 0, thread: int = 0):
    return _chat_rows(room, after, thread)


class Msg(BaseModel):
    text: str
    room: str = "agent"
    thread: int = 0


@app.post("/api/chat")
def post_chat(m: Msg):
    if m.room not in team.TEAM_OF_ROOM or not m.text.strip():
        raise HTTPException(400, "bad room or empty message")
    if m.thread:
        _thread(m.thread, m.room)
        db.open_thread(m.thread)
    first = team.say(m.room, m.text.strip())
    return {"ok": True, "id": first}


def _working(room: str) -> bool:
    return stop.busy(room) or (room == "production" and pipeline.crew_busy())


@app.get("/api/chat/state")
def chat_state(room: str = "agent"):
    if room not in team.TEAM_OF_ROOM:
        raise HTTPException(400, "bad room")
    return {"working": _working(room)}


@app.post("/api/chat/stop")
def stop_chat(room: str = "agent"):
    """Interrupts whatever this room is doing, so the operator can correct it."""
    if room not in team.TEAM_OF_ROOM:
        raise HTTPException(400, "bad room")
    if not _working(room):
        return {"ok": True, "stopped": False}
    stop.request(room)
    videos = pipeline.stop_crew() if room == "production" else 0
    team.wait_idle(room, 3)  # so the note below lands after the last thing the agent wrote
    db.add_chat("event", "You pressed Stop" + (f" ({videos} video{'s' if videos != 1 else ''} stopped)" if videos else "")
                + ". Send your correction.", room=room)
    return {"ok": True, "stopped": True, "videos": videos}


def _thread(tid: int, room: str = "") -> dict:
    t = db.one("SELECT * FROM threads WHERE id=?", (tid,))
    if not t or (room and t["room"] != room):
        raise HTTPException(404, "That chat was deleted.")
    return t


@app.get("/api/chat/threads")
def chat_threads(room: str = "agent"):
    if room not in db.THREADED:
        raise HTTPException(400, "bad room")
    return db.threads(room)


@app.post("/api/chat/threads")
def new_chat(room: str = "agent"):
    """A new empty chat. The old ones stay until the operator deletes them."""
    if room not in db.THREADED:
        raise HTTPException(400, "bad room")
    empty = db.one("SELECT id FROM threads t WHERE room=? AND NOT EXISTS (SELECT 1 FROM chat WHERE thread=t.id) LIMIT 1", (room,))
    tid = empty["id"] if empty else db.new_thread(room)
    db.open_thread(tid)
    return {"id": tid}


@app.post("/api/chat/threads/{tid}/open")
def open_chat(tid: int):
    _thread(tid)
    db.open_thread(tid)
    return {"ok": True}


@app.delete("/api/chat/threads/{tid}")
def delete_chat(tid: int):
    t = _thread(tid)
    if team.running_thread.get(t["room"]) == tid:  # don't leave the agent answering a chat that is gone
        stop.request(t["room"])
        team.wait_idle(t["room"], 3)
    db.delete_thread(tid)
    return {"ok": True}


@app.post("/api/actions/{aid}/confirm")
def confirm(aid: int):
    a = db.one("SELECT * FROM actions WHERE id=?", (aid,))
    if not a or a["status"] != "pending":
        raise HTTPException(400, "already handled")
    p = json.loads(a["payload"])
    db.q("UPDATE actions SET status='confirmed' WHERE id=?", (aid,))
    db.add_chat("event", f"Operator confirmed publish request {aid}.", room="production")
    return autopilot.publish_now(p["clip_ids"], p["channels"])


@app.post("/api/actions/{aid}/cancel")
def cancel(aid: int):
    db.q("UPDATE actions SET status='cancelled' WHERE id=? AND status='pending'", (aid,))
    db.add_chat("event", f"Operator cancelled publish request {aid}.", room="production")
    return {"ok": True}


# ------------------------------------------------------------------ production crew
class Hunt(BaseModel):
    request: str = ""
    streamers: list[str] = []


@app.post("/api/crew/hunt")
def crew_hunt(h: Hunt):
    stop.spawn("production", crew.hunt, h.request, h.streamers)
    return {"ok": True}


class Ids(BaseModel):
    clip_ids: list[int]


@app.post("/api/crew/edit")
def crew_edit(i: Ids):
    stop.spawn("production", crew.edit_parallel, i.clip_ids)
    return {"ok": True}


class Feedback(BaseModel):
    text: str
    clip_id: int | None = None
    target: str = ""


@app.post("/api/crew/feedback")
def crew_feedback(f: Feedback):
    if f.clip_id:
        stop.spawn("production", crew.feedback, f.clip_id, f.text)
    else:
        db.q("INSERT INTO feedback(target,text,created_at) VALUES(?,?,?)", (f.target, f.text, time.time()))
        team.say("production", f"Feedback{' on ' + f.target if f.target else ''}: {f.text}")
    return {"ok": True}


# ------------------------------------------------------------------ the streamer list
class Streamer(BaseModel):
    name: str
    credit: str = ""
    allowed: list[str] = []


@app.get("/api/streamers")
def list_streamers():
    return [{"name": s["name"], "credit": s.get("credit") or "", "allowed": s.get("allowed") or db.PLATFORMS,
             "campaign": s.get("campaign") or "", "origin": s.get("origin", "file")} for s in _cfg().get("streamers") or []]


@app.post("/api/streamers")
def add_streamer(s: Streamer):
    name = config.clean_login(s.name)
    if not name:
        raise HTTPException(400, "Type the streamer's Twitch name or channel link.")
    cfg = _cfg()
    try:
        exists = bool(discover.user(cfg, name))
    except Exception:
        exists = None  # Twitch not connected or unreachable: take the operator's word
    if exists is False:
        raise HTTPException(400, f"Twitch has no channel called '{name}'. Check the spelling.")
    db.save_streamer(name, s.credit.strip() or f"twitch.tv/{name}", s.allowed)
    return {"ok": True, "name": name}


@app.delete("/api/streamers/{name}")
def remove_streamer(name: str):
    name = config.clean_login(name)
    entry = config.streamer(_cfg(), name)
    if entry and entry.get("origin") == "campaign":
        raise HTTPException(400, "This one comes from a campaign. Close that campaign on the Campaigns page instead.")
    db.delete_streamer(name)
    left = config.streamer(_cfg(), name)
    if left:
        raise HTTPException(400, f"{name} is also written in config.yaml. Remove it there.")
    return {"ok": True}


# ------------------------------------------------------------------ discovery + sources
@app.get("/api/discover/{what}")
def find(what: str, streamer: str = "", mine: bool = False):
    """what: live | clips | vods. mine = only the streamers on your list. Returns {items, notes}."""
    if what not in ("live", "clips", "vods"):
        raise HTTPException(404)
    cfg = _cfg()
    streamer = config.clean_login(streamer)
    try:
        return discover.search(cfg, what, streamer, mine)
    except Exception as e:
        raise HTTPException(400, discover.explain(e))


class NewSource(BaseModel):
    url: str
    kind: str = ""
    streamer: str = ""
    title: str = ""
    start: float | None = None
    end: float | None = None
    minutes: int | None = None


@app.post("/api/sources")
def add_source(s: NewSource):
    cfg = _cfg()
    url, kind, streamer, minutes = s.url.strip(), s.kind, config.clean_login(s.streamer), s.minutes
    if kind != "file":
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(400, "Paste the full link, starting with https://")
        seen_kind, seen_streamer = discover.identify(cfg, url)
        kind, streamer = kind or seen_kind, seen_streamer or streamer
        if not streamer:
            raise HTTPException(400, "I can't tell whose video this is. Pick the streamer next to the link.")
        if cfg.get("only_listed_streamers", True) and not config.streamer(cfg, streamer):
            raise HTTPException(400, f"'{streamer}' isn't on your streamer list. Add them on the Find videos page first.")
        if kind == "live":
            minutes = minutes or 20
    start, end, part = s.start, s.end, ""
    if kind == "vod":
        start, end = discover.vod_window(url, start, end)
        if end is not None:
            part = f"{discover.clock(start or 0)} to {discover.clock(end)}"
    sid = db.add_source(url, kind, streamer, s.title, {"start": start, "end": end, "minutes": minutes})
    pipeline.submit(pipeline.process_source, sid)
    return {"id": sid, "streamer": streamer, "kind": kind, "part": part}


@app.get("/api/sources")
def list_sources():
    return db.rows("SELECT id,url,kind,streamer,title,status,message,created_at FROM sources ORDER BY id DESC LIMIT 20")


@app.post("/api/sources/{sid}/stop")
def stop_source(sid: int):
    return {"ok": True, "stopped": pipeline.cancel(sid)}


@app.post("/api/sources/{sid}/retry")
def retry(sid: int):
    pipeline.resume(sid)
    db.set_source(sid, status="queued", message="")
    pipeline.submit(pipeline.process_source, sid)
    return {"ok": True}


# ------------------------------------------------------------------ clips
@app.get("/api/clips")
def list_clips(status: str = ""):
    sql = "SELECT c.*, s.streamer FROM clips c LEFT JOIN sources s ON s.id=c.source_id"
    statuses = [x for x in status.split(",") if x]
    r = (db.rows(sql + f" WHERE c.status IN ({','.join('?' * len(statuses))}) ORDER BY c.score DESC, c.id DESC", tuple(statuses))
         if statuses else db.rows(sql + " ORDER BY c.id DESC LIMIT 300"))
    for c in r:
        c["posts"] = json.loads(c["posts"] or "{}")
        c["review"] = json.loads(c["review"] or "{}")
        variants = json.loads(c["variants"] or "{}")
        c["variants"] = {k: f"/media/{c['id']}/{Path(v).name}" for k, v in variants.items()}
        c["video"] = f"/media/{c['id']}/{Path(c['render_path']).name}" if c["render_path"] else None
        c["length"] = round((c["end"] or 0) - (c["start"] or 0), 1)
    return r


class ClipEdit(BaseModel):
    hook: str | None = None
    title: str | None = None
    description: str | None = None
    status: str | None = None
    start: float | None = None
    end: float | None = None
    layout: str | None = None


@app.patch("/api/clips/{cid}")
def edit_clip(cid: int, e: ClipEdit):
    old = db.one("SELECT * FROM clips WHERE id=?", (cid,))
    if not old:
        raise HTTPException(404)
    changes = {k: v for k, v in e.model_dump().items() if v is not None}
    db.set_clip(cid, **changes)
    needs = any(k in changes and changes[k] != old[k] for k in ("hook", "start", "end", "layout"))
    if needs and not old["is_compilation"]:
        if old["editor"]:
            role = crew.ROLE_OF.get(old["editor"], crew.A)
            stop.spawn("production", crew.edit_one, cid, role, changes.get("layout") or old["layout"] or None)
        else:
            pipeline.submit(pipeline.rerender, cid)
    return {"ok": True, "rerender": needs}


@app.post("/api/compilation")
def compile_(i: Ids):
    if len(i.clip_ids) < 2:
        raise HTTPException(400, "Pick at least 2 clips")
    pipeline.submit(pipeline.make_compilation, i.clip_ids)
    return {"ok": True}


class Publish(BaseModel):
    channels: list[str]


@app.post("/api/clips/{cid}/publish")
def publish(cid: int, p: Publish):
    res = tools.publish_request(_cfg(), [cid], p.channels)
    if res.get("error"):
        raise HTTPException(400, res["error"])
    db.q("UPDATE actions SET status='confirmed' WHERE id=?", (res["action_id"],))
    return autopilot.publish_now([cid], p.channels)


class Posted(BaseModel):
    key: str
    link: str = ""


@app.post("/api/clips/{cid}/mark_posted")
def mark_posted(cid: int, p: Posted):
    pipeline.mark_posted(cid, p.key, p.link)
    return {"ok": True}


@app.post("/api/clips/{cid}/export")
def export(cid: int):
    return {"path": str(pipeline.export(cid))}


@app.post("/api/clips/{cid}/phone")
def to_phone(cid: int):
    c = db.one("SELECT * FROM clips WHERE id=?", (cid,))
    if not c or not c["render_path"]:
        raise HTTPException(400, "clip not rendered yet")
    return phone.share(pipeline.export(cid), f"{c['title']}\n\n{pipeline.caption(_cfg(), c)}")


# ------------------------------------------------------------------ channels + tabs (browser)
@app.get("/api/channels")
def list_channels():
    out = channels.all_channels()
    for c in out:
        c["stats"] = money.latest(c["key"])
    return out


class Channel(BaseModel):
    platform: str
    name: str
    method: str = "browser"
    creds: dict = {}
    proxy: str = "italy"


@app.post("/api/channels")
def save_channel(c: Channel):
    try:
        channels.save(c.platform, c.name, c.method, c.creds, c.proxy)
    except ValueError as e:
        raise HTTPException(400, str(e))
    browser_ctl.APP_COMMANDS.append({"cmd": "reload_tabs"})
    return {"ok": True}


@app.delete("/api/channels/{cid}")
def delete_channel(cid: int):
    channels.delete(cid)
    browser_ctl.APP_COMMANDS.append({"cmd": "reload_tabs"})
    return {"ok": True}


@app.get("/api/fury")
def fury_overview():
    return fury.overview([t["key"] for t in browser_ctl.tabs()])


class FuryAssign(BaseModel):
    key: str
    profile: str = ""


@app.post("/api/fury/assign")
def fury_assign(a: FuryAssign):
    if a.key not in [t["key"] for t in browser_ctl.tabs()]:
        raise HTTPException(400, "unknown account")
    fury.assign(a.key, a.profile)
    return {"ok": True}


class FuryProfile(BaseModel):
    profile: str = ""


@app.post("/api/fury/{what}")
def fury_action(what: str, p: FuryProfile):
    try:
        if what == "open-app":
            fury.open_app()
        elif what == "start" and p.profile:
            fury.endpoint(p.profile)
        elif what == "stop" and p.profile:
            fury.stop(p.profile)
        else:
            raise HTTPException(400, "unknown action")
    except fury.FuryError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.get("/api/tabs")
def tabs():
    busy = {r["place"][4:]: r for r in db.rows(
        "SELECT * FROM activity WHERE id IN (SELECT MAX(id) FROM activity WHERE place LIKE 'tab:%' GROUP BY place)")}
    out = browser_ctl.tabs()
    for t in out:
        last = busy.get(t["key"])
        t["agent"] = last["who"] if last and last["state"] in ("now", "done", "retry") and time.time() - last["created_at"] < 120 else ""
        t["last"] = last
    return out


@app.get("/api/tabs/{key}/shot")
def tab_shot(key: str):
    f = config.DATA / "shots" / f"tab_{key.replace(':', '_')}.jpg"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "no-store"})


@app.get("/api/tabs/{key}/activity")
def tab_activity(key: str):
    return browser_ctl.activity(key)


@app.post("/api/tabs/{key}/takeover")
def tab_takeover(key: str):
    browser_ctl.take_over(key)
    return {"ok": True}


class Task(BaseModel):
    goal: str
    who: str = "Clipper A"


@app.post("/api/tabs/{key}/task")
def tab_task(key: str, t: Task):
    research = key == browser_ctl.agent_browser.AGENT_TAB   # the Agent's own tab is read-only research
    stop.spawn("agent" if research else "production", browser_ctl.run_task, key, t.goal,
               who="Agent" if research else t.who, research=research)
    return {"ok": True}


@app.get("/api/app/commands")
def app_commands():
    out = list(browser_ctl.APP_COMMANDS)
    browser_ctl.APP_COMMANDS.clear()
    return out


# ------------------------------------------------------------------ phone
_phone_cache = {"at": 0, "data": None}


@app.get("/api/phone/status")
def phone_status():
    from . import android
    if time.time() - _phone_cache["at"] > 10:
        _phone_cache.update(at=time.time(), data=android.status())
    return _phone_cache["data"]


@app.get("/api/phone/shot")
def phone_shot(fresh: bool = False):
    from . import android
    f = config.DATA / "shots" / "phone.png"
    if fresh:
        try:
            f = android.screenshot()
        except Exception:
            pass
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "no-store"})


@app.get("/api/phone/activity")
def phone_activity():
    return db.rows("SELECT * FROM activity WHERE place='phone' ORDER BY id DESC LIMIT 25")


@app.post("/api/phone/task")
def phone_task(t: Task):
    from . import android
    stop.spawn("production", android.run_task, t.goal, who=t.who, open_edits=False)
    return {"ok": True}


# ------------------------------------------------------------------ network
@app.get("/api/network")
def network_check():
    return network.check()


# ------------------------------------------------------------------ autopilot + report
@app.get("/api/autopilot")
def ap_summary():
    return autopilot.summary()


class Day(BaseModel):
    day: str | None = None


@app.post("/api/autopilot/plan")
def ap_plan(d: Day):
    return autopilot.build_plan(d.day)


@app.post("/api/autopilot/approve")
def ap_approve(d: Day):
    return autopilot.approve(d.day)


class Flag(BaseModel):
    on: bool


@app.post("/api/autopilot/pause")
def ap_pause(f: Flag):
    autopilot.pause_all(f.on)
    db.add_chat("event", "Operator paused everything." if f.on else "Operator resumed.", room="production")
    return {"ok": True, "paused": f.on}


@app.post("/api/autopilot/enabled")
def ap_enabled(f: Flag):
    config.save_setting("autopilot", "enabled", f.on)
    return {"ok": True}


class PlanEdit(BaseModel):
    at: str | None = None
    status: str | None = None


@app.patch("/api/autopilot/items/{pid}")
def ap_item(pid: int, e: PlanEdit):
    ch = {k: v for k, v in e.model_dump().items() if v is not None}
    if "status" in ch and ch["status"] not in ("skipped", "waiting", "draft"):
        raise HTTPException(400, "status can be skipped, waiting or draft")
    db._set("plan_items", pid, ch)
    return {"ok": True}


@app.get("/api/report")
def get_report(day: str | None = None, refresh: bool = False):
    return autopilot.write_report(day) if refresh else autopilot.report(day)


# ------------------------------------------------------------------ trends + money
@app.get("/api/trends")
def get_trends():
    r = db.rows("SELECT * FROM trends ORDER BY id DESC LIMIT 40")
    for t in r:
        t["sources"] = json.loads(t["sources"] or "[]")
    return r


class Q(BaseModel):
    question: str = ""


@app.post("/api/trends/research")
def research_now(q: Q):
    ask = q.question or ("Research how the biggest GTA 6 clip accounts are editing and posting short clips this week "
                         "(formats, hooks, captions, sounds, timing). Search the web, read 3-5 good sources, then save each "
                         "useful finding with save_trend including source links. Report briefly.")
    team.say("production", "@ClipperB " + ask)
    return {"ok": True}


@app.post("/api/trends/{tid}/use")
def trend_use(tid: int):
    t = db.one("SELECT * FROM trends WHERE id=?", (tid,))
    db.q("UPDATE trends SET status='used' WHERE id=?", (tid,))
    if t:
        brain.append("Formats", f"Trying: {t['title']} - {t['body'][:160]}", "production", "Clipper A", "production")
    return {"ok": True}


@app.get("/api/money")
def get_money():
    return money.summary()


class Camp(BaseModel):
    name: str
    streamer: str = ""
    rate: float = 0
    views: int = 0
    earned: float = 0
    status: str = "active"
    id: int | None = None


@app.post("/api/money/campaigns")
def save_campaign(c: Camp):
    money.save_campaign(c.name, c.streamer, c.rate, c.views, c.earned, c.status, c.id)
    return {"ok": True}


class ChanKey(BaseModel):
    channel: str


@app.post("/api/money/check")
def money_check(c: ChanKey):
    stop.spawn("production", money.check_channel, c.channel)
    return {"ok": True}


# ------------------------------------------------------------------ brain
@app.get("/api/brain/graph")
def brain_graph():
    return brain.graph()


@app.get("/api/brain/note/{slug}")
def brain_note(slug: str):
    n = brain.get(slug)
    if not n:
        raise HTTPException(404)
    return n


class Note(BaseModel):
    title: str
    body: str
    team: str = "shared"


@app.post("/api/brain/note")
def brain_save(n: Note):
    try:
        return brain.write(n.title, n.body, n.team, "Operator", n.team)  # the operator may edit any area
    except (ValueError, PermissionError) as e:
        raise HTTPException(400, str(e))


@app.delete("/api/brain/note/{slug}")
def brain_forget(slug: str):
    brain.forget(slug)
    return {"ok": True}


@app.post("/api/brain/note/{slug}/pin")
def brain_pin(slug: str, f: Flag):
    brain.pin(slug, f.on)
    return {"ok": True}


# ------------------------------------------------------------------ models + formats
@app.get("/api/models")
def get_models():
    return models.overview()


class Name(BaseModel):
    name: str


@app.post("/api/models/pull")
def pull_model(n: Name):
    models.pull(n.name)
    return {"ok": True}


@app.get("/api/formats")
def formats():
    from .edit import SAFE
    return {"platforms": {"tiktok": {"size": "1080x1920", "safe": SAFE["tiktok"]}, "reels": {"size": "1080x1920", "safe": SAFE["reels"]},
                          "shorts": {"size": "1080x1920", "safe": SAFE["shorts"]}},
            "layouts": ["blur", "facecam", "split", "crop", "bubble"],
            "filler": [p.name for p in config.FILLER_DIR.glob("*") if p.is_file()], "filler_dir": str(config.FILLER_DIR)}


@app.post("/api/restart")
def restart():
    """Restart the engine (used when the app runs without the desktop shell). The new engine waits for the port."""
    args = [a for a in sys.argv[1:] if a != "--no-browser"] + ["--no-browser"]
    subprocess.Popen([sys.executable, "-m", "app.server", *args], cwd=config.ROOT, env={**os.environ, "CLIPPERLOCAL_WAIT_PORT": "1"})
    threading.Timer(0.6, lambda: os._exit(0)).start()
    return {"ok": True}


@app.post("/api/shutdown")
def shutdown():
    threading.Timer(0.3, lambda: os._exit(0)).start()
    return {"ok": True}


@app.middleware("http")
async def fresh_screens(request, call_next):
    """The window must check the screen files each time, or it can keep showing the old ones after an update."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# UI last, so it doesn't shadow the API
app.mount("/", StaticFiles(directory=config.UI_DIR, html=True), name="ui")


def _wait_for_port(port: int, seconds: float = 15):
    import socket
    end = time.time() + seconds
    while time.time() < end:
        with socket.socket() as sk:
            if sk.connect_ex(("127.0.0.1", port)) != 0:
                return
        time.sleep(0.3)


def main():
    import uvicorn
    if os.environ.pop("CLIPPERLOCAL_WAIT_PORT", None):
        _wait_for_port(config.PORT)
    cfg = config.load()
    from . import winenv
    threading.Thread(target=winenv.ensure_ollama, kwargs={"url": cfg["llm"].get("ollama_url", "http://127.0.0.1:11434"),
                                                         "parallel": int(cfg["team"].get("parallel") or 2)},
                     daemon=True).start()
    if "--no-workers" not in sys.argv:
        health.start()
        opps.start()
        pipeline.start()
        phone.start()
        autopilot.start()
    url = f"http://127.0.0.1:{config.PORT}"
    print(f"\n  ClipperLocal engine running at {url}\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
