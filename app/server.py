"""Engine API used by the desktop app (and by a normal browser as fallback).
Run: python -m app.server   ->  http://127.0.0.1:8765"""
import json
import shutil
import sys
import threading
import webbrowser

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, channels, config, db, discover, llm, phone, pipeline

app = FastAPI(title="GTA Clipper engine")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"],
    allow_methods=["*"], allow_headers=["*"],
)
app.mount("/media", StaticFiles(directory=config.CLIPS_DIR), name="media")


# ------------------------------------------------------------------ status / board
@app.get("/api/status")
def status():
    cfg = config.load()
    tw = cfg.get("twitch") or {}
    return {
        "config_file": "config.yaml" if (config.ROOT / "config.yaml").exists() else "config.example.yaml",
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ollama": llm.available(cfg),
        "model": (cfg.get("llm") or {}).get("model"),
        "twitch": bool(tw.get("client_id") and tw.get("client_secret")),
        "monetization_mode": bool((cfg.get("clipping") or {}).get("monetization_mode")),
        "layout": (cfg.get("render") or {}).get("layout", "blur"),
        "queue": pipeline.queue_size(),
        "channels": channels.all_channels(cfg),
        "streamers": [s.get("name") for s in cfg.get("streamers") or []],
        "assets": str(config.ASSETS),
    }


@app.get("/api/board")
def board():
    return pipeline.board()


class Setting(BaseModel):
    section: str
    key: str
    value: bool | str | int | float


@app.post("/api/settings")
def set_setting(s: Setting):
    if (s.section, s.key) not in {("clipping", "monetization_mode"), ("render", "layout"),
                                  ("render", "watermark"), ("clipping", "clips_per_source")}:
        raise HTTPException(400, "not changeable from the app")
    config.save_setting(s.section, s.key, s.value)
    return {"ok": True}


# ------------------------------------------------------------------ agent chat
def _chat_rows(after: int = 0):
    rows = db.rows("SELECT * FROM chat WHERE id>? ORDER BY id", (after,))
    actions = {a["id"]: a for a in db.rows("SELECT * FROM actions")}
    for r in rows:
        r["data"] = json.loads(r["data"] or "{}")
        aid = r["data"].get("action_id")
        if aid and aid in actions:
            a = actions[aid]
            r["action"] = {"id": aid, "status": a["status"], "summary": a["summary"],
                           "result": json.loads(a["result"] or "{}") if a["result"] else None}
    return rows


@app.get("/api/chat")
def get_chat(after: int = 0):
    return _chat_rows(after)


class Msg(BaseModel):
    text: str


@app.post("/api/chat")
def post_chat(m: Msg):
    if not m.text.strip():
        raise HTTPException(400, "empty message")
    first = agent.chat(m.text.strip())
    return _chat_rows(first - 1)


@app.delete("/api/chat")
def clear_chat():
    db.q("DELETE FROM chat")
    return {"ok": True}


@app.post("/api/actions/{aid}/confirm")
def confirm(aid: int):
    return agent.confirm(aid)


@app.post("/api/actions/{aid}/cancel")
def cancel(aid: int):
    agent.cancel(aid)
    return {"ok": True}


# ------------------------------------------------------------------ manual finding (fallback)
@app.get("/api/discover/{what}")
def find(what: str, streamer: str = ""):
    cfg = config.load()
    try:
        if what == "live":
            return discover.live_streams(cfg)
        if what == "clips":
            return discover.top_clips(cfg)
        if what == "vods":
            return discover.recent_vods(cfg, streamer)
    except Exception as e:
        raise HTTPException(400, str(e))
    raise HTTPException(404)


class NewSource(BaseModel):
    url: str
    kind: str = "vod"
    streamer: str = ""
    title: str = ""
    start: float | None = None
    end: float | None = None
    minutes: int | None = None


@app.post("/api/sources")
def add_source(s: NewSource):
    cfg = config.load()
    if cfg.get("only_listed_streamers", True) and s.kind != "file" and not config.streamer(cfg, s.streamer):
        raise HTTPException(400, f"'{s.streamer}' isn't in your streamers list in config.yaml")
    sid = db.add_source(s.url, s.kind, s.streamer.lower(), s.title,
                        {"start": s.start, "end": s.end, "minutes": s.minutes})
    pipeline.submit(pipeline.process_source, sid)
    return {"id": sid}


@app.post("/api/sources/{sid}/retry")
def retry(sid: int):
    db.set_source(sid, status="queued", message="")
    pipeline.submit(pipeline.process_source, sid)
    return {"ok": True}


# ------------------------------------------------------------------ clips
@app.get("/api/clips")
def list_clips(status: str = ""):
    sql = "SELECT c.*, s.streamer FROM clips c LEFT JOIN sources s ON s.id=c.source_id"
    r = (db.rows(sql + " WHERE c.status=? ORDER BY c.score DESC, c.id DESC", (status,)) if status
         else db.rows(sql + " ORDER BY c.id DESC LIMIT 300"))
    for c in r:
        c["posts"] = json.loads(c["posts"] or "{}")
        c["video"] = f"/media/{c['id']}/final.mp4" if c["render_path"] else None
        c["length"] = round((c["end"] or 0) - (c["start"] or 0), 1)
    return r


class ClipEdit(BaseModel):
    hook: str | None = None
    title: str | None = None
    description: str | None = None
    status: str | None = None
    start: float | None = None
    end: float | None = None


@app.patch("/api/clips/{cid}")
def edit_clip(cid: int, e: ClipEdit):
    old = db.one("SELECT * FROM clips WHERE id=?", (cid,))
    if not old:
        raise HTTPException(404)
    changes = {k: v for k, v in e.model_dump().items() if v is not None}
    if changes:
        db.set_clip(cid, **changes)
    needs = any(k in changes and changes[k] != old[k] for k in ("hook", "start", "end"))
    if needs and not old["is_compilation"]:
        pipeline.submit(pipeline.rerender, cid)
    return {"ok": True, "rerender": needs}


class Ids(BaseModel):
    clip_ids: list[int]


@app.post("/api/compilation")
def compile_(c: Ids):
    if len(c.clip_ids) < 2:
        raise HTTPException(400, "Pick at least 2 clips")
    pipeline.submit(pipeline.make_compilation, c.clip_ids)
    return {"ok": True}


class Publish(BaseModel):
    channels: list[str]


@app.post("/api/clips/{cid}/publish")
def publish(cid: int, p: Publish):
    """Clicked by the person in the app = already confirmed."""
    res = agent._publish(config.load(), [cid], p.channels)
    if res.get("error"):
        raise HTTPException(400, res["error"])
    return agent.confirm(res["action_id"])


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
    path = pipeline.export(cid)
    return phone.share(path, f"{c['title']}\n\n{pipeline.caption(config.load(), c)}")


# ------------------------------------------------------------------ channels
@app.get("/api/channels")
def list_channels():
    return channels.all_channels()


class Channel(BaseModel):
    platform: str
    name: str
    method: str = "browser"
    creds: dict = {}


@app.post("/api/channels")
def save_channel(c: Channel):
    try:
        channels.save(c.platform, c.name, c.method, c.creds)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/channels/{cid}")
def delete_channel(cid: int):
    channels.delete(cid)
    return {"ok": True}


# UI last, so it doesn't shadow the API (lets the app also work in a normal browser)
app.mount("/", StaticFiles(directory=config.UI_DIR, html=True), name="ui")


def main():
    import uvicorn

    pipeline.start()
    phone.start()
    url = f"http://127.0.0.1:{config.PORT}"
    print(f"\n  GTA Clipper engine running at {url}\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
