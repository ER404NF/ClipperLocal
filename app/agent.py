"""The chat agent. Runs on the local Qwen model through Ollama and controls the
pipeline with tools. It reports only what tools return, asks when unsure, and can't
publish anything by itself: publish requests become a Confirm button for the person."""
import json
import threading
import time
from datetime import datetime

import requests

from . import channels, config, db, discover, pipeline, phone

_lock = threading.Lock()
_found: dict[str, dict] = {}  # ref -> search result, so the model can say "process v3, v5"

SYSTEM = """You are the manager of a GTA 6 clipping operation, running inside the GTA Clipper app.
You talk with the operator and run the pipeline with your tools:
1 Finding (find_videos, start_processing, process_link) -> 2 Clipping -> 3 Editing (automatic after processing)
-> 4 Publishing (publish, send_to_phone).

Rules:
- Never invent facts, numbers, streams, clips or results. Only state what your tools returned. If you don't know, say so or call a tool.
- If a request is unclear (which streamer? how many? which accounts? which clips?), ask ONE short question instead of guessing.
- Before start_processing, tell the operator what you'll process (streamer, type, time range) and get a yes, unless they already clearly told you to go ahead with those exact items.
- Only clip streamers on the allowed list (campaigns the operator joined). If asked to clip someone else, explain they must add them to config.yaml first.
- publish never posts directly: it creates a request the operator confirms with a button. Never say something is posted until list_clips shows it.
- For Instagram, suggest send_to_phone so they can add music in the Edits app (Edits videos get a small, temporary reach boost).
- Platforms don't pay for raw reposts. When asked about monetization, push countdown compilations, own hooks/commentary and 61s+ clips, and say campaigns are the main income early on.
- Keep answers short and practical. Answer in the operator's language.

Context right now:
{context}"""

TOOLS = [
    {"name": "status", "description": "Overview: AI/ffmpeg/Twitch health, allowed streamers, channels, clip counts per stage, current settings.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "find_videos", "description": "Search Twitch for GTA 6 content. kind=live (live now), clips (top viewer clips last 24h), vods (past streams of one streamer). Returns refs like v1, v2 to use with start_processing.",
     "parameters": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["live", "clips", "vods"]},
         "streamer": {"type": "string", "description": "login name, required for vods, optional filter otherwise"},
         "limit": {"type": "integer", "description": "max results, default 10"}},
         "required": ["kind"]}},
    {"name": "start_processing", "description": "Download the given search results into the assets folder and run clipping+editing on them.",
     "parameters": {"type": "object", "properties": {
         "refs": {"type": "array", "items": {"type": "string"}, "description": "refs from find_videos, e.g. ['v1','v4']"},
         "vod_from_min": {"type": "number", "description": "for VODs: start minute"},
         "vod_to_min": {"type": "number", "description": "for VODs: end minute (keep ranges <= 120 min)"},
         "live_minutes": {"type": "integer", "description": "for live: minutes to record, default 20"}},
         "required": ["refs"]}},
    {"name": "process_link", "description": "Process a link the operator pasted (Twitch/Kick/YouTube VOD, clip or live URL).",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string"}, "streamer": {"type": "string"},
         "kind": {"type": "string", "enum": ["vod", "clip", "live"]},
         "vod_from_min": {"type": "number"}, "vod_to_min": {"type": "number"}, "live_minutes": {"type": "integer"}},
         "required": ["url", "streamer", "kind"]}},
    {"name": "pipeline", "description": "What is currently in Finding, Clipping, Editing and Publishing.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "list_clips", "description": "List clips. status: ready (needs review), approved, posted, rejected, all.",
     "parameters": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["ready", "approved", "posted", "rejected", "all"]},
         "limit": {"type": "integer"}}}},
    {"name": "edit_clip", "description": "Change a clip's on-screen hook, title, caption or cut points (seconds in the source). Hook/cut changes re-render the video.",
     "parameters": {"type": "object", "properties": {
         "clip_id": {"type": "integer"}, "hook": {"type": "string"}, "title": {"type": "string"},
         "description": {"type": "string"}, "start": {"type": "number"}, "end": {"type": "number"}},
         "required": ["clip_id"]}},
    {"name": "set_clip_status", "description": "Approve or reject clips.",
     "parameters": {"type": "object", "properties": {
         "clip_ids": {"type": "array", "items": {"type": "integer"}},
         "status": {"type": "string", "enum": ["approved", "rejected", "ready"]}},
         "required": ["clip_ids", "status"]}},
    {"name": "make_compilation", "description": "Build a countdown compilation (#N..#1) from 2+ clips. Good for monetization (more original).",
     "parameters": {"type": "object", "properties": {
         "clip_ids": {"type": "array", "items": {"type": "integer"}}}, "required": ["clip_ids"]}},
    {"name": "publish", "description": "Request publishing clips to channels (keys like 'tiktok:main'). Creates a Confirm button for the operator; nothing is posted until they click it.",
     "parameters": {"type": "object", "properties": {
         "clip_ids": {"type": "array", "items": {"type": "integer"}},
         "channels": {"type": "array", "items": {"type": "string"}}},
         "required": ["clip_ids", "channels"]}},
    {"name": "send_to_phone", "description": "Make a QR code so the operator can download a clip on their phone (for the Instagram Edits app).",
     "parameters": {"type": "object", "properties": {"clip_id": {"type": "integer"}}, "required": ["clip_id"]}},
    {"name": "set_mode", "description": "Switch clip length mode. monetization=true -> 61-90s clips (TikTok rewards), false -> 20-60s (campaigns). Also layout blur|facecam.",
     "parameters": {"type": "object", "properties": {
         "monetization": {"type": "boolean"}, "layout": {"type": "string", "enum": ["blur", "facecam"]}}}},
]


# ------------------------------------------------------------------ tools
def _status(cfg):
    from . import llm
    tw = cfg.get("twitch") or {}
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) n FROM clips GROUP BY status")}
    return {
        "ai_online": llm.available(cfg), "twitch_keys": bool(tw.get("client_id") and tw.get("client_secret")),
        "allowed_streamers": [{"name": s.get("name"), "campaign": s.get("campaign"), "allowed": s.get("allowed")}
                              for s in cfg.get("streamers") or []],
        "channels": [{"key": c["key"], "method": c["method"], "ready": c["ready"]} for c in channels.all_channels(cfg)],
        "clips_by_status": counts, "queue": pipeline.queue_size(),
        "monetization_mode": bool((cfg.get("clipping") or {}).get("monetization_mode")),
        "layout": (cfg.get("render") or {}).get("layout", "blur"),
    }


def _find(cfg, kind, streamer="", limit=10):
    if kind == "vods" and not streamer:
        return {"error": "need a streamer name for vods"}
    items = {"live": discover.live_streams, "clips": discover.top_clips}.get(kind)
    items = items(cfg) if items else discover.recent_vods(cfg, streamer, n=10)
    if streamer:
        items = [i for i in items if i["streamer"].lower() == streamer.lower()]
    out = []
    for i in items[: max(1, min(int(limit or 10), 25))]:
        ref = f"v{len(_found) + 1}"
        _found[ref] = i
        out.append({"ref": ref, "streamer": i["streamer"], "kind": i["kind"], "title": i["title"][:90],
                    "views": i.get("viewers"), "duration": i.get("duration"), "allowed": i["listed"]})
    return {"results": out, "note": "allowed=false means not on the campaign list - don't process those"}


def _queue(cfg, url, kind, streamer, title="", vod_from_min=None, vod_to_min=None, live_minutes=None):
    if cfg.get("only_listed_streamers", True) and not config.streamer(cfg, streamer):
        return {"error": f"{streamer} is not on the allowed streamer list"}
    opts = {"start": vod_from_min * 60 if vod_from_min is not None else None,
            "end": vod_to_min * 60 if vod_to_min is not None else None,
            "minutes": live_minutes or (20 if kind == "live" else None)}
    sid = db.add_source(url, kind, streamer.lower(), title, opts)
    pipeline.submit(pipeline.process_source, sid)
    return {"queued_source_id": sid, "streamer": streamer, "kind": kind}


def _clips(status="ready", limit=15):
    sql = "SELECT c.*, s.streamer FROM clips c LEFT JOIN sources s ON s.id=c.source_id"
    rows = (db.rows(sql + " ORDER BY c.id DESC LIMIT ?", (limit or 15,)) if status in (None, "", "all")
            else db.rows(sql + " WHERE c.status=? ORDER BY c.score DESC LIMIT ?", (status, limit or 15)))
    return [{"id": c["id"], "streamer": c["streamer"] or "compilation", "status": c["status"],
             "seconds": round((c["end"] or 0) - (c["start"] or 0), 1) if not c["is_compilation"] else None,
             "score": round(c["score"] or 0, 1), "hook": c["hook"], "title": c["title"],
             "why": c["reason"], "posts": json.loads(c["posts"] or "{}")} for c in rows]


def _publish(cfg, clip_ids, chans):
    known = {c["key"]: c for c in channels.all_channels(cfg)}
    bad = [k for k in chans if k not in known]
    if bad:
        return {"error": f"unknown channels {bad}. Known: {list(known)}"}
    unready = [k for k in chans if not known[k]["ready"]]
    if unready:
        return {"error": f"{unready} are missing API keys - fill them in on the Channels page"}
    clips = []
    for cid in clip_ids:
        c = db.one("SELECT * FROM clips WHERE id=?", (cid,))
        if not c or not c["render_path"]:
            return {"error": f"clip {cid} doesn't exist or isn't rendered"}
        clips.append(c)
    lines = [f"#{c['id']} \"{c['title']}\" → " + ", ".join(
        f"{k} ({'auto API' if known[k]['method'] == 'api' else 'browser: you post it'})" for k in chans)
        for c in clips]
    aid = db.q("INSERT INTO actions(kind,payload,summary,created_at) VALUES(?,?,?,?)",
               ("publish", json.dumps({"clip_ids": clip_ids, "channels": chans}),
                "\n".join(lines), time.time())).lastrowid
    return {"action_id": aid, "waiting_for": "operator to click Confirm in the chat", "plan": lines}


def run_tool(name: str, args: dict) -> dict:
    cfg = config.load()
    try:
        if name == "status":
            return _status(cfg)
        if name == "find_videos":
            return _find(cfg, args.get("kind", "clips"), args.get("streamer", ""), args.get("limit", 10))
        if name == "start_processing":
            out = []
            for ref in args.get("refs") or []:
                it = _found.get(ref)
                if not it:
                    out.append({"ref": ref, "error": "unknown ref - search again"}); continue
                out.append(_queue(cfg, it["url"], it["kind"], it["streamer"], it["title"],
                                  args.get("vod_from_min"), args.get("vod_to_min"), args.get("live_minutes")))
            return {"queued": out}
        if name == "process_link":
            return _queue(cfg, args["url"], args.get("kind", "vod"), args.get("streamer", ""), "",
                          args.get("vod_from_min"), args.get("vod_to_min"), args.get("live_minutes"))
        if name == "pipeline":
            b = pipeline.board()
            return {k: [f"{i['label']}: {i['status']} {i.get('detail') or ''}"[:120] for i in v][:15] for k, v in b.items()}
        if name == "list_clips":
            return {"clips": _clips(args.get("status", "ready"), args.get("limit", 15))}
        if name == "edit_clip":
            cid = int(args.pop("clip_id"))
            old = db.one("SELECT * FROM clips WHERE id=?", (cid,))
            if not old:
                return {"error": "no such clip"}
            ch = {k: v for k, v in args.items() if k in ("hook", "title", "description", "start", "end") and v is not None}
            if ch:
                db.set_clip(cid, **ch)
            if any(k in ch for k in ("hook", "start", "end")) and not old["is_compilation"]:
                pipeline.submit(pipeline.rerender, cid)
                return {"ok": True, "rerendering": True}
            return {"ok": True}
        if name == "set_clip_status":
            for cid in args.get("clip_ids") or []:
                db.set_clip(int(cid), status=args["status"])
            return {"ok": True}
        if name == "make_compilation":
            ids = [int(i) for i in args.get("clip_ids") or []]
            if len(ids) < 2:
                return {"error": "need 2+ clips"}
            pipeline.submit(pipeline.make_compilation, ids)
            return {"ok": True, "note": "building in background, appears as a new clip when done"}
        if name == "publish":
            return _publish(cfg, [int(i) for i in args.get("clip_ids") or []], args.get("channels") or [])
        if name == "send_to_phone":
            cid = int(args["clip_id"])
            c = db.one("SELECT * FROM clips WHERE id=?", (cid,))
            if not c or not c["render_path"]:
                return {"error": "clip not rendered"}
            path = pipeline.export(cid)
            s = phone.share(path, f"{c['title']}\n\n{pipeline.caption(cfg, c)}")
            return {"qr_for_clip": cid, "url": s["url"], "note": "QR code is shown in the chat"}
        if name == "set_mode":
            if args.get("monetization") is not None:
                config.save_setting("clipping", "monetization_mode", bool(args["monetization"]))
            if args.get("layout"):
                config.save_setting("render", "layout", args["layout"])
            return {"ok": True, "applies_to": "videos processed from now on"}
        return {"error": f"unknown tool {name}"}
    except Exception as e:
        return {"error": f"{e.__class__.__name__}: {e}"[:400]}


# ------------------------------------------------------------------ chat loop
def _history(limit=40) -> list[dict]:
    rows = db.rows("SELECT * FROM (SELECT * FROM chat ORDER BY id DESC LIMIT ?) ORDER BY id", (limit,))
    msgs = []
    for r in rows:
        data = json.loads(r["data"] or "{}")
        if r["role"] == "user":
            msgs.append({"role": "user", "content": r["content"]})
        elif r["role"] == "assistant":
            m = {"role": "assistant", "content": r["content"]}
            if data.get("tool_calls"):
                m["tool_calls"] = data["tool_calls"]
            msgs.append(m)
        elif r["role"] == "tool":
            msgs.append({"role": "tool", "content": r["content"][:4000], "tool_name": data.get("name", "")})
        elif r["role"] == "event":  # button clicks etc. so the agent knows
            msgs.append({"role": "user", "content": f"[app event] {r['content']}"})
    while msgs and msgs[0]["role"] == "tool":  # don't start mid tool exchange
        msgs.pop(0)
    return msgs


def _context(cfg) -> str:
    s = _status(cfg)
    return json.dumps({"now": datetime.now().strftime("%Y-%m-%d %H:%M"), **s}, default=str)


def _call(cfg, messages):
    llm = cfg.get("llm") or {}
    url = llm.get("ollama_url", "http://localhost:11434")
    body = {"model": llm.get("model", "qwen3:8b"), "messages": messages, "stream": False,
            "tools": [{"type": "function", "function": t} for t in TOOLS],
            "think": False, "options": {"temperature": 0.3, "num_ctx": 16384}}
    r = requests.post(f"{url}/api/chat", json=body, timeout=600)
    if r.status_code == 400 and "think" in r.text:
        body.pop("think")
        r = requests.post(f"{url}/api/chat", json=body, timeout=600)
    if r.status_code >= 400:
        raise RuntimeError(f"Ollama error {r.status_code}: {r.text[:300]}")
    return r.json()["message"]


def chat(user_text: str) -> int:
    """Adds the user's message, runs the agent until it answers. Returns first new chat id."""
    import re
    first = db.add_chat("user", user_text)
    with _lock:
        cfg = config.load()
        for _step in range(8):
            msgs = [{"role": "system", "content": SYSTEM.format(context=_context(cfg))}] + _history()
            try:
                m = _call(cfg, msgs)
            except requests.ConnectionError:
                db.add_chat("assistant", "I can't reach the local AI. Start Ollama (open the Ollama app) and send that again.",
                            {"error": True})
                return first
            except Exception as e:
                db.add_chat("assistant", f"AI error: {e}", {"error": True})
                return first
            content = re.sub(r"<think>.*?</think>", "", m.get("content") or "", flags=re.S).strip()
            calls = m.get("tool_calls") or []
            if not calls:
                db.add_chat("assistant", content or "(no answer)")
                return first
            db.add_chat("assistant", content, {"tool_calls": calls})
            for tc in calls:
                fn = tc.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                result = run_tool(name, dict(args))
                extra = {"name": name, "args": args}
                if name == "publish" and result.get("action_id"):
                    extra["action_id"] = result["action_id"]
                if name == "send_to_phone" and result.get("url"):
                    c = db.one("SELECT render_path FROM clips WHERE id=?", (int(args["clip_id"]),))
                    extra["qr"] = phone._qr_svg(result["url"]) if c else None
                    extra["url"] = result["url"]
                db.add_chat("tool", json.dumps(result, default=str), extra)
        db.add_chat("assistant", "I stopped after several steps. Tell me what to do next.")
        return first


# ------------------------------------------------------------------ confirmations
def confirm(action_id: int) -> dict:
    a = db.one("SELECT * FROM actions WHERE id=?", (action_id,))
    if not a or a["status"] != "pending":
        return {"error": "already handled"}
    cfg = config.load()
    p = json.loads(a["payload"])
    known = {c["key"]: c for c in channels.all_channels(cfg)}
    auto, handoffs, errors = [], [], []
    for cid in p["clip_ids"]:
        for key in p["channels"]:
            ch = known.get(key)
            if not ch:
                errors.append(f"{key}: not connected"); continue
            try:
                if ch["method"] == "api":
                    threading.Thread(target=pipeline.post, args=(cid, key), daemon=True).start()
                    auto.append(f"#{cid}→{key}")
                else:
                    handoffs.append(pipeline.handoff(cid, key))
            except Exception as e:
                errors.append(f"#{cid}→{key}: {e}")
    result = {"uploading_via_api": auto, "handoffs": handoffs, "errors": errors}
    db.q("UPDATE actions SET status='confirmed', result=? WHERE id=?", (json.dumps(result), action_id))
    db.add_chat("event", f"Operator confirmed publish request {action_id}. API uploads started: {auto or 'none'}. "
                         f"Browser hand-offs: {[h['key'] for h in handoffs] or 'none'}. Errors: {errors or 'none'}")
    return result


def cancel(action_id: int):
    db.q("UPDATE actions SET status='cancelled' WHERE id=? AND status='pending'", (action_id,))
    db.add_chat("event", f"Operator cancelled publish request {action_id}.")
