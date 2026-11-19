"""Web UI + API. Run: python -m app.server  then open http://127.0.0.1:8000"""
import json
import shutil
import threading
import webbrowser

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, discover, llm, pipeline

app = FastAPI(title="GTA Clipper")
STATIC = config.ROOT / "app" / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/media", StaticFiles(directory=config.CLIPS_DIR), name="media")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
def status():
    cfg = config.load()
    tw = cfg.get("twitch") or {}
    return {
        "config_file": "config.yaml" if (config.ROOT / "config.yaml").exists() else "config.example.yaml (copy it to config.yaml!)",
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ollama": llm.available(cfg),
        "model": (cfg.get("llm") or {}).get("model"),
        "twitch": bool(tw.get("client_id") and tw.get("client_secret")),
        "monetization_mode": bool((cfg.get("clipping") or {}).get("monetization_mode")),
        "queue": pipeline.queue_size(),
        "accounts": {p: [a.get("name") for a in (lst or [])]
                     for p, lst in (cfg.get("accounts") or {}).items()},
        "streamers": [s.get("name") for s in cfg.get("streamers") or []],
    }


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
    kind: str = "vod"          # clip | vod | live | file
    streamer: str = ""
    title: str = ""
    start: float | None = None  # vod: seconds
    end: float | None = None
    minutes: int | None = None  # live: how long to record


@app.post("/api/sources")
def add_source(s: NewSource):
    cfg = config.load()
    if cfg.get("only_listed_streamers", True) and s.kind != "file" and \
            not config.streamer(cfg, s.streamer):
        raise HTTPException(400, f"'{s.streamer}' isn't in your streamers list in config.yaml "
                                 "(only_listed_streamers is on).")
    opts = {"start": s.start, "end": s.end, "minutes": s.minutes}
    sid = db.add_source(s.url, s.kind, s.streamer.lower(), s.title, opts)
    pipeline.submit(pipeline.process_source, sid)
    return {"id": sid}


@app.get("/api/sources")
def list_sources():
    return db.rows("SELECT * FROM sources ORDER BY id DESC LIMIT 100")


@app.post("/api/sources/{sid}/retry")
def retry(sid: int):
    db.set_source(sid, status="queued", message="")
    pipeline.submit(pipeline.process_source, sid)
    return {"ok": True}


@app.get("/api/clips")
def list_clips(status: str = ""):
    sql = ("SELECT c.*, s.streamer FROM clips c LEFT JOIN sources s ON s.id=c.source_id")
    if status:
        r = db.rows(sql + " WHERE c.status=? ORDER BY c.score DESC, c.id DESC", (status,))
    else:
        r = db.rows(sql + " ORDER BY c.id DESC LIMIT 300")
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
    needs_render = any(k in changes and changes[k] != old[k] for k in ("hook", "start", "end"))
    if needs_render and not old["is_compilation"]:
        pipeline.submit(pipeline.rerender, cid)
    return {"ok": True, "rerender": needs_render}


class Compile(BaseModel):
    clip_ids: list[int]


@app.post("/api/compilation")
def compile_(c: Compile):
    if len(c.clip_ids) < 2:
        raise HTTPException(400, "Pick at least 2 clips")
    pipeline.submit(pipeline.make_compilation, c.clip_ids)
    return {"ok": True}


class Post(BaseModel):
    platform: str
    account: str


@app.post("/api/clips/{cid}/post")
def post(cid: int, p: Post):
    threading.Thread(target=pipeline.post, args=(cid, p.platform, p.account), daemon=True).start()
    return {"ok": True}


@app.post("/api/clips/{cid}/export")
def export(cid: int):
    return {"path": str(pipeline.export(cid))}


def main():
    import uvicorn

    pipeline.start()
    url = "http://127.0.0.1:8000"
    print(f"\n  GTA Clipper running at {url}\n")
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")


if __name__ == "__main__":
    main()
