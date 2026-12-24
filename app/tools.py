"""Every tool the agents can use, and which agent may use which (job boundaries live here)."""
import json
import time

from . import brain, channels, config, db, discover, health, phone, pipeline, stop
from .team import ROLES

S = lambda **props: {"type": "object", "properties": props}
STR, INT, NUM, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}
ARR = lambda t: {"type": "array", "items": t}

SCHEMAS = {
    # --- shared
    "status": ("Overview: AI/Twitch/Italy box health, streamers, channels, clip counts, settings.", S()),
    "pipeline": ("What is in Finding, Clipping, Editing and Publishing right now.", S()),
    "setup_check": ("Everything in the app that isn't working or isn't set up yet, with the steps to fix it. Use it when "
                    "something fails or the operator asks why something doesn't work.", S()),
    "list_clips": ("List clips. status: ready (needs review), approved, posted, rejected, all.",
                   S(status={"type": "string", "enum": ["ready", "approved", "posted", "rejected", "all"]}, limit=INT)),
    "clip_details": ("Everything about ONE clip, with the words spoken in it. Use this before you judge, review or change a clip.",
                     {**S(clip_id=INT), "required": ["clip_id"]}),
    "handoff": ("Pass a request that isn't your job to the production crew or the agent.",
                {**S(to={"type": "string", "enum": ["agent", "production"]}, request=STR), "required": ["to", "request"]}),
    "brain_search": ("Search the shared brain (team memory).", {**S(query=STR), "required": ["query"]}),
    "brain_read": ("Read one brain note by its title.", {**S(title=STR), "required": ["title"]}),
    "brain_write": ("Create or replace a brain note in your team's area. Use [[Other note]] to link notes.",
                    {**S(title=STR, body=STR), "required": ["title", "body"]}),
    "brain_learn": ("Save a short lesson learned (goes in 'Hooks that worked' or another learning note).",
                    {**S(lesson=STR, note=STR), "required": ["lesson"]}),
    # --- agent: campaign scouting (own browser) and tracking
    "scout_campaigns": ("Look for clipping campaigns on the web now (web search + the sites in Settings) and report what you found. "
                        "Takes a few minutes; results appear in this chat and on the Campaigns page.", S(focus=STR)),
    "list_opportunities": ("Campaigns found so far with id, title, site, pay, platforms, status (found/interested/applied/active/submitted/paid/"
                           "rejected/expired/dismissed). Use this to find the id when the operator says 'I applied'.", S(status=STR)),
    "opportunity_update": ("Record where the operator is with a campaign: interested, applied, active (accepted), submitted (sent clips), paid, "
                           "rejected, expired, dismissed. 'applied' makes you study the rules and brief the production crew.",
                           {**S(id=INT, status={"type": "string", "enum": ["interested", "applied", "active", "submitted", "paid", "rejected", "expired", "dismissed"]},
                                note=STR, amount=NUM), "required": ["id", "status"]}),
    "study_campaign": ("Read a campaign's rules, FAQ and payout pages again and rewrite its playbook (how to clip, post, submit, get paid).",
                       {**S(id=INT), "required": ["id"]}),
    "agent_browse": ("Research with your own browser: open pages, search, read. Read-only: it never applies, logs in, buys or types personal details. "
                     "Give a clear goal and optionally a start url.", {**S(goal=STR, url=STR), "required": ["goal"]}),
    # --- production
    "find_videos": ("Search Twitch and YouTube: live streams, clips, or vods (past streams), newest or most viewed first. Leave streamer empty "
                    "for everyone on the streamer list. scope=game searches everyone who plays the game (needs the Twitch key). "
                    "Returns refs v1, v2... to give to start_processing.",
                    {**S(kind={"type": "string", "enum": ["live", "clips", "vods"]}, streamer=STR,
                         scope={"type": "string", "enum": ["list", "game"]}, limit=INT), "required": ["kind"]}),
    "start_processing": ("Download search results (refs like v1) and cut candidate clips from them. For a past stream, leave out vod_from_min and "
                         "vod_to_min to let the app find the liveliest 30 minutes; set them (minutes from the start) only when the operator names a part.",
                         {**S(refs=ARR(STR), vod_from_min=NUM, vod_to_min=NUM, live_minutes=INT), "required": ["refs"]}),
    "process_link": ("Download a pasted Twitch, Kick or YouTube link (clip, video, past stream or live channel) and cut clips from it. The app sees "
                     "itself what kind of video it is and whose. streamer: only if the operator said whose video it is.",
                     {**S(url=STR, streamer=STR, vod_from_min=NUM, vod_to_min=NUM, live_minutes=INT), "required": ["url"]}),
    "start_hunt": ("Start a crew hunt: both clippers search their share of the streamers, cut candidates and cross-review.",
                   S(request=STR, streamers=ARR(STR))),
    "review_clip": ("Give your verdict on a teammate's clip.",
                    {**S(clip_id=INT, verdict={"type": "string", "enum": ["keep", "fix", "drop"]}, note=STR), "required": ["clip_id", "verdict"]}),
    "edit_clip": ("Change a clip's hook, title, caption or cut points (seconds in source). Hook/cut changes re-render.",
                  {**S(clip_id=INT, hook=STR, title=STR, description=STR, start=NUM, end=NUM), "required": ["clip_id"]}),
    "set_clip_status": ("Approve or reject clips.", {**S(clip_ids=ARR(INT), status={"type": "string", "enum": ["approved", "rejected", "ready"]}),
                                                      "required": ["clip_ids", "status"]}),
    "choose_layout": ("Change a clip's layout and render it again: blur, facecam, split (our own filler footage below), crop, bubble.",
                      {**S(clip_id=INT, layout={"type": "string", "enum": ["blur", "facecam", "split", "crop", "bubble"]}, why=STR),
                       "required": ["clip_id", "layout"]}),
    "start_editing": ("Start parallel editing of chosen clips: each clipper edits one clip at a time and renders TikTok/Reels/Shorts versions.",
                      {**S(clip_ids=ARR(INT)), "required": ["clip_ids"]}),
    "make_compilation": ("Countdown compilation (#N..#1) from 2+ clips.", {**S(clip_ids=ARR(INT)), "required": ["clip_ids"]}),
    "publish_request": ("Ask the operator to confirm publishing clips to channels like 'tiktok:main'. Nothing is posted before Confirm.",
                        {**S(clip_ids=ARR(INT), channels=ARR(STR)), "required": ["clip_ids", "channels"]}),
    "send_to_phone_qr": ("QR code so the operator can download a clip on his own phone.", {**S(clip_id=INT), "required": ["clip_id"]}),
    "browser_task": ("Do a task in an account's browser tab (signed in, Italy box): open pages, click, type, drop a clip file, "
                     "schedule, read stats. Give a clear goal.",
                     {**S(channel=STR, goal=STR, clip_id=INT, platform_version={"type": "string", "enum": ["tiktok", "reels", "shorts"]}),
                      "required": ["channel", "goal"]}),
    "phone_task": ("Do a task on the Android phone (e.g. in Edits): copy a clip to it, tap through the app, post.",
                   {**S(goal=STR, clip_id=INT), "required": ["goal"]}),
    "check_stats": ("Open an account's dashboard in its tab and read followers / views / monetization progress.",
                    {**S(channel=STR), "required": ["channel"]}),
    "web_search": ("Search the web.", {**S(query=STR), "required": ["query"]}),
    "web_read": ("Read a web page's text.", {**S(url=STR), "required": ["url"]}),
    "save_trend": ("Save a trend finding for the Trends page.",
                   {**S(kind={"type": "string", "enum": ["format", "hook", "series", "captions", "sound", "timing"]},
                        title=STR, body=STR, sources=ARR(STR)), "required": ["kind", "title", "body"]}),
    "say_to_teammate": ("Tell your crew teammate something in the crew room.", {**S(text=STR), "required": ["text"]}),
    "set_mode": ("Clip length mode (monetization=true -> 61-90s) and default layout.", S(monetization=BOOL, layout=STR)),
    "autopilot_status": ("Tomorrow's plan, today's posts, autopilot on/off, Italy box status.", S()),
}

COMMON = ["status", "setup_check", "pipeline", "list_clips", "clip_details", "handoff", "brain_search", "brain_read", "brain_write", "brain_learn", "list_opportunities"]
AGENT_ONLY = ["scout_campaigns", "opportunity_update", "study_campaign", "agent_browse", "web_read"]
PRODUCTION = ["find_videos", "start_processing", "process_link", "start_hunt", "review_clip", "edit_clip", "set_clip_status",
              "choose_layout", "start_editing", "make_compilation", "publish_request", "send_to_phone_qr", "browser_task",
              "phone_task", "check_stats", "web_search", "web_read", "save_trend", "say_to_teammate", "set_mode", "autopilot_status"]
VIDEO_INTAKE = ["find_videos", "start_processing", "process_link"]
ALLOWED = {
    # the Agent can find videos (live, clips, past streams) and queue them for cutting; the crew reviews, edits and posts
    "agent": COMMON + AGENT_ONLY + ["autopilot_status", "set_mode", "send_to_phone_qr", "web_search"] + VIDEO_INTAKE,
    "clipper_a": COMMON + PRODUCTION,
    "clipper_b": COMMON + PRODUCTION,
}
OWNER_TEAM = {t: "production" for t in PRODUCTION}
OWNER_TEAM.update({t: "agent" for t in AGENT_ONLY if t != "web_read"})


def schemas_for(role: str) -> list[dict]:
    return [{"name": n, "description": SCHEMAS[n][0], "parameters": SCHEMAS[n][1]} for n in ALLOWED[role]]


def twitch_line(cfg) -> str:
    """What every agent is told about its access to videos, in its main instructions."""
    can = ("You HAVE access to Twitch, YouTube and Kick through your tools: find_videos lists the clips, live streams and past streams "
           "(vods) of the streamers on the list, start_processing and process_link download them and cut clips. Never say you can't "
           "open links, search or download videos, and never ask the operator for keys or passwords. To clip a past stream: find_videos "
           "with kind=vods, then start_processing with its ref. Without vod_from_min/vod_to_min the app finds the liveliest 30 minutes itself.")
    if discover.connected(cfg):
        return can + " The Twitch key is saved in the app, so you can also search everyone who plays the game (scope=game)."
    return can + (" No Twitch key is saved, and none is needed for this. Only searching everyone who plays the game (scope=game) needs one: "
                  "if the operator wants that, send them to the Setup check page.")


def context_for(role: str) -> str:
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) n FROM clips GROUP BY status")}
    busy = db.rows("SELECT status, COUNT(*) n FROM sources WHERE status NOT IN ('done','error') GROUP BY status")
    ctx = {"clips": counts, "sources_in_progress": {r["status"]: r["n"] for r in busy}}
    cfg = config.load()
    ctx["twitch_key_saved"] = discover.connected(cfg)
    ctx["streamers_you_may_clip"] = discover.listed_names(cfg)[:30]
    broken = [i["label"] for i in health._cache["items"] if not i["ok"] and i["group"] != "optional"]
    if broken:
        ctx["not_set_up (use setup_check)"] = broken
    opps = db.rows("SELECT id, title, site, status FROM opportunities WHERE status NOT IN ('dismissed','rejected','expired','paid') "
                   "ORDER BY updated_at DESC LIMIT 8")
    if opps:
        ctx["open_campaigns"] = opps
    return json.dumps(ctx)


# ------------------------------------------------------------------ implementations
def _status(cfg):
    from . import llm, network
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) n FROM clips GROUP BY status")}
    return {"ai_online": llm.available(cfg), "twitch_key_saved": discover.connected(cfg), "video_search": "works for the listed streamers, with or without a Twitch key",
            "italy_box": network.status(cached=True),
            "allowed_streamers": [{"name": s.get("name"), "campaign": s.get("campaign"), "allowed": s.get("allowed")}
                                  for s in cfg.get("streamers") or []],
            "channels": [{"key": c["key"], "method": c["method"], "ready": c["ready"]} for c in channels.all_channels(cfg)],
            "clips_by_status": counts, "monetization_mode": bool((cfg.get("clipping") or {}).get("monetization_mode")),
            "autopilot": bool(cfg["autopilot"].get("enabled"))}


def _crew(me) -> str:
    """Who a queued video is credited to. Videos the Agent queues count as the operator's own: the crew's Stop leaves them
    alone, and they have their own Stop button on the Pipeline page."""
    return me["name"] if me["team"] == "production" else ""


def _remember(items: list[dict]) -> list[str]:
    """Numbers search results v1, v2… The numbers never repeat and survive a restart, so an old chat can't point at the wrong video."""
    with db._lock:
        kept = db.recall("found", {"next": 1, "items": {}})
        refs = []
        for i in items:
            ref = f"v{kept['next']}"
            kept["next"] += 1
            kept["items"][ref] = {k: i.get(k) for k in ("url", "kind", "streamer", "title", "seconds", "duration")}
            refs.append(ref)
        kept["items"] = dict(list(kept["items"].items())[-300:])
        db.remember("found", kept)
    return refs


def find(cfg, kind, streamer="", limit=10, scope="list"):
    streamer = config.clean_login(streamer)
    names = discover.listed_names(cfg)
    try:
        res = discover.search(cfg, kind, streamer, mine=bool(names) and scope != "game")
    except Exception as e:  # noqa: BLE001
        return {"error": discover.explain(e)}
    items = res["items"][: max(1, min(int(limit or 10), 25))]
    out = [{"ref": ref, "streamer": i["streamer"], "kind": i["kind"], "title": i["title"][:90], "views": i.get("viewers"),
            "length": i.get("duration") if isinstance(i.get("duration"), str) else f"{round(i['duration'])}s" if i.get("duration") else None,
            "date": (i.get("created") or "")[:10] or None, "allowed": i["listed"]} for ref, i in zip(_remember(items), items)]
    out = [{k: v for k, v in o.items() if v is not None} for o in out]
    note = " ".join(res["notes"])
    if not names:
        note = ("The streamer list is empty, so nothing can be processed yet. Tell the operator to add streamers on the "
                "Find videos page. " + note)
    elif any(not i["allowed"] for i in out):
        note = "allowed=false: not on the list, don't process. " + note
    return {"results": out, "note": note.strip()}


def _minutes(x) -> float | None:
    """Minutes given by a model ('90', 90.0, '' or 'null') in seconds."""
    try:
        return float(x) * 60 if x not in (None, "") else None
    except (TypeError, ValueError):
        return None


def queue(cfg, url, kind="", streamer="", title="", vod_from_min=None, vod_to_min=None, live_minutes=None, crew="", duration=None):
    start, end = _minutes(vod_from_min), _minutes(vod_to_min)
    if not start and not end:  # a model that writes 0 to 0 means "no part given"
        start = end = None
    try:
        got = discover.add(cfg, url, kind, streamer, title, start, end, None, duration, int((_minutes(live_minutes) or 0) / 60) or None, crew)
    except RuntimeError as e:
        return {"error": str(e)}
    pipeline.submit(pipeline.process_source, got["id"])
    out = {"queued_source_id": got["id"], "streamer": got["streamer"], "kind": got["kind"]}
    if got["part"]:
        out["part_of_stream"] = got["part"] + " (vod_from_min/vod_to_min choose another part)"
    return out


def clips_list(status="ready", limit=15, clip_id=0):
    sql = "SELECT c.*, s.streamer FROM clips c LEFT JOIN sources s ON s.id=c.source_id"
    rows = (db.rows(sql + " WHERE c.id=?", (clip_id,)) if clip_id
            else db.rows(sql + " ORDER BY c.id DESC LIMIT ?", (limit or 15,)) if status in (None, "", "all")
            else db.rows(sql + " WHERE c.status=? ORDER BY c.score DESC LIMIT ?", (status, limit or 15)))
    return [{"id": c["id"], "streamer": c["streamer"] or "compilation", "status": c["status"], "found_by": c["found_by"],
             "seconds": round((c["end"] or 0) - (c["start"] or 0), 1) if not c["is_compilation"] else None,
             "score": round(c["score"] or 0, 1), "hook": c["hook"], "title": c["title"], "why": c["reason"],
             "review": json.loads(c["review"] or "{}"), "layout": c["layout"], "posts": json.loads(c["posts"] or "{}")}
            for c in rows]


def publish_request(cfg, clip_ids, chans):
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
    how = {"api": "API", "browser": "crew in the account tab", "phone": "crew on the phone"}
    lines = [f"#{c['id']} \"{c['title']}\" → " + ", ".join(f"{k} ({how.get(known[k]['method'], known[k]['method'])})" for k in chans)
             for c in clips]
    aid = db.q("INSERT INTO actions(kind,payload,summary,created_at) VALUES(?,?,?,?)",
               ("publish", json.dumps({"clip_ids": clip_ids, "channels": chans}), "\n".join(lines), time.time())).lastrowid
    return {"action_id": aid, "waiting_for": "operator to click Confirm", "plan": lines}


def run(role: str, name: str, args: dict) -> tuple[dict, dict]:
    """Runs a tool for an agent. Returns (result for the model, extra data for the UI)."""
    me = ROLES[role]
    if name not in SCHEMAS:
        return {"error": f"unknown tool {name}"}, {}
    if name not in ALLOWED[role]:
        team = OWNER_TEAM.get(name, "another")
        return {"error": f"Not your job: '{name}' belongs to the {team} crew. Tell the operator and use handoff."}, {}
    cfg = config.load()
    try:
        if name == "status":
            return _status(cfg), {}
        if name == "pipeline":
            b = pipeline.board()
            return {k: [f"{i['label']}: {i['status']} {i.get('detail') or ''}"[:120] for i in v][:15] for k, v in b.items()}, {}
        if name == "list_clips":
            return {"clips": clips_list(args.get("status", "ready"), args.get("limit", 15))}, {}
        if name == "clip_details":
            cid = int(args.get("clip_id") or 0)
            found = clips_list("all", 1, cid)
            if not found:
                return {"error": f"There is no clip #{cid}. list_clips shows the ones there are."}, {}
            from . import crew
            return {**found[0], "words_spoken": crew._clip_text(db.one("SELECT * FROM clips WHERE id=?", (cid,))) or "(no speech)"}, {}
        if name == "handoff":
            from . import team
            to, req = args["to"], args["request"]
            text = f"Handoff from {me['name']}: {req}"
            db.add_chat("event", text, room=to)
            responder = team.TEAM_OF_ROOM[to][0]
            team.answer(to, responder)
            return {"ok": True, "sent_to": to}, {}
        if name == "brain_search":
            return {"notes": [{"title": n["title"], "team": n["team"], "excerpt": n["body"][:300]}
                              for n in brain.search(args["query"], 6)]}, {}
        if name == "brain_read":
            n = brain.get(brain.slugify(args["title"]))
            return (n or {"error": "no such note"}), {}
        if name == "brain_write":
            team_area = "shared" if me["team"] == "manager" else me["team"]
            n = brain.write(args["title"], args["body"], team_area, me["name"], me["team"])
            return {"ok": True, "saved": n["title"], "team": n["team"]}, {}
        if name == "brain_learn":
            n = brain.append(args.get("note") or "Hooks that worked", f"{args['lesson']} ({me['name']}, {time.strftime('%d %b')})",
                             "learning", me["name"], me["team"])
            return {"ok": True, "note": n["title"]}, {}
        if name == "setup_check":
            items = health.refresh()
            bad = [{"what": i["label"], "problem": i["problem"],
                    "steps": (i["fix"] or {}).get("steps") or ([f"Press Fix next to it: {i['fix']['what']}"] if (i["fix"] or {}).get("what") else []),
                    "where": f"{(i['fix'] or {}).get('page') or 'setup'} page" if i["fix"] else "Setup check page",
                    "importance": i["group"]} for i in items if not i["ok"]]
            errors = [f"video {s['id']} ({s['streamer']}): {s['message'][:200]}" for s in
                      db.rows("SELECT id, streamer, message FROM sources WHERE status='error' ORDER BY id DESC LIMIT 3")]
            return {"problems": bad, "recent_video_errors": errors,
                    "all_good": not bad and not errors}, {}
        if name == "find_videos":
            return find(cfg, args.get("kind", "clips"), args.get("streamer", ""), args.get("limit", 10), args.get("scope") or "list"), {}
        if name == "start_processing":
            out = []
            refs = args.get("refs") or []
            known = db.recall("found", {"items": {}})["items"]
            for ref in [refs] if isinstance(refs, str) else refs:
                it = known.get(str(ref))
                out.append({"ref": ref, "error": "unknown ref - search again with find_videos"} if not it else
                           {"ref": ref, **queue(cfg, it["url"], it["kind"], it["streamer"], it["title"], args.get("vod_from_min"),
                                                args.get("vod_to_min"), args.get("live_minutes"), crew=_crew(me),
                                                duration=it.get("seconds") or discover.length_seconds(it.get("duration")))})
            return {"queued": out} if out else {"error": "give the refs from find_videos, for example [\"v1\"]"}, {}
        if name == "process_link":
            return queue(cfg, args["url"], "", args.get("streamer", ""), "", args.get("vod_from_min"),
                         args.get("vod_to_min"), args.get("live_minutes"), crew=_crew(me)), {}
        if name == "start_hunt":
            from . import crew
            stop.spawn("production", crew.hunt, args.get("request", ""), args.get("streamers") or [])
            return {"ok": True, "note": "hunt started; both clippers will report in the crew room"}, {}
        if name == "review_clip":
            from . import crew
            return crew.review(int(args["clip_id"]), me["name"], args["verdict"], args.get("note", "")), {}
        if name == "edit_clip":
            cid = int(args.pop("clip_id"))
            old = db.one("SELECT * FROM clips WHERE id=?", (cid,))
            if not old:
                return {"error": "no such clip"}, {}
            ch = {k: str(v) for k, v in args.items() if k in ("hook", "title", "description") and v not in (None, "")}
            for k in ("start", "end"):
                if args.get(k) not in (None, ""):
                    ch[k] = float(args[k])
            if ("start" in ch or "end" in ch) and not old["is_compilation"] and (problem := pipeline.check_cut(old, ch.get("start"), ch.get("end"))):
                return {"error": problem, "current_cut": [old["start"], old["end"]]}, {}
            redo = any(k in ch and ch[k] != old[k] for k in ("hook", "start", "end")) and not old["is_compilation"]
            db.set_clip(cid, **ch, **({"status": "rendering"} if redo else {}))
            if redo:
                from . import crew
                crew.redo(cid)
                return {"ok": True, "rerendering": True}, {}
            return {"ok": True}, {}
        if name == "set_clip_status":
            if args["status"] not in ("approved", "rejected", "ready"):
                return {"error": "status must be approved, rejected or ready"}, {}
            done, missing = [], []
            for cid in [int(i) for i in args.get("clip_ids") or []]:
                c = db.one("SELECT render_path FROM clips WHERE id=?", (cid,))
                (done if c and c["render_path"] else missing).append(cid)
                if c and c["render_path"]:
                    db.set_clip(cid, status=args["status"])
            return {"ok": bool(done), "changed": done, **({"no_such_clip_or_no_video_yet": missing} if missing else {})}, {}
        if name == "choose_layout":
            cid = int(args["clip_id"])
            old = db.one("SELECT * FROM clips WHERE id=?", (cid,))
            if not old or old["is_compilation"]:
                return {"error": "no such clip" if not old else "a compilation has no layout of its own"}, {}
            if args["layout"] not in ("blur", "facecam", "split", "crop", "bubble"):
                return {"error": "layout must be blur, facecam, split, crop or bubble"}, {}
            if args["layout"] == "split":
                from .edit import filler_file
                if not filler_file():
                    return {"error": f"split needs your own background gameplay videos in {config.FILLER_DIR}; there are none yet"}, {}
            if args["layout"] == old["layout"]:
                return {"ok": True, "layout": args["layout"], "note": "it already has this layout"}, {}
            db.set_clip(cid, layout=args["layout"], status="rendering")
            from . import crew
            crew.redo(cid)
            return {"ok": True, "layout": args["layout"], "rerendering": True}, {}
        if name == "start_editing":
            from . import crew
            ids = [int(i) for i in args.get("clip_ids") or []]
            stop.spawn("production", crew.edit_parallel, ids)
            return {"ok": True, "editing": ids}, {}
        if name == "make_compilation":
            ids = [int(i) for i in args.get("clip_ids") or []]
            if len(ids) < 2:
                return {"error": "need 2+ clips"}, {}
            pipeline.submit(pipeline.make_compilation, ids)
            return {"ok": True, "note": "building, appears as a new clip when done"}, {}
        if name == "publish_request":
            res = publish_request(cfg, [int(i) for i in args.get("clip_ids") or []], args.get("channels") or [])
            return res, ({"action_id": res["action_id"]} if res.get("action_id") else {})
        if name == "send_to_phone_qr":
            cid = int(args["clip_id"])
            c = db.one("SELECT * FROM clips WHERE id=?", (cid,))
            if not c or not c["render_path"]:
                return {"error": "clip not rendered"}, {}
            s = phone.share(pipeline.export(cid), f"{c['title']}\n\n{pipeline.caption(cfg, c)}")
            return {"qr_for_clip": cid, "url": s["url"]}, {"qr": s["qr_svg"], "url": s["url"]}
        if name == "browser_task":
            from . import browser_ctl
            files = [browser_ctl.clip_file(int(args["clip_id"]), args.get("platform_version"))] if args.get("clip_id") else []
            return browser_ctl.run_task(args["channel"], args["goal"], files, who=me["name"]), {}
        if name == "phone_task":
            from . import android
            files = [browser_ctl_clip(int(args["clip_id"]), "reels")] if args.get("clip_id") else []
            return android.run_task(args["goal"], files, who=me["name"]), {}
        if name == "check_stats":
            from . import money
            return money.check_channel(args["channel"], who=me["name"]), {}
        if name == "web_search":
            from . import research
            return {"results": research.search(args["query"])}, {}
        if name == "web_read":
            from . import research
            return {"text": research.read(args["url"])}, {}
        if name == "save_trend":
            tid = db.q("INSERT INTO trends(kind,title,body,sources,created_at) VALUES(?,?,?,?,?)",
                       (args["kind"], args["title"], args["body"], json.dumps(args.get("sources") or []), time.time())).lastrowid
            return {"ok": True, "trend_id": tid}, {}
        if name == "say_to_teammate":
            db.add_chat("assistant", args["text"], {"to_teammate": True}, room="production", author=me["name"])
            return {"ok": True}, {}
        if name == "set_mode":
            if args.get("monetization") is not None:
                config.save_setting("clipping", "monetization_mode", bool(args["monetization"]))
            if args.get("layout"):
                config.save_setting("render", "layout", args["layout"])
            return {"ok": True, "applies_to": "videos processed from now on"}, {}
        if name == "scout_campaigns":
            from . import opps
            if opps._scout_lock.locked():
                return {"ok": False, "note": "already searching"}, {}
            stop.spawn(None, opps.scout, args.get("focus", ""))
            return {"ok": True, "note": "searching the web now; I'll post what I find in this chat in a few minutes"}, {}
        if name == "list_opportunities":
            from . import opps
            rows = opps.listing(args.get("status") or None)
            return {"campaigns": [{"id": o["id"], "title": o["title"], "site": o["site"], "pay": o["payout_text"] or "not stated",
                                   "platforms": o["platforms"], "streamer": o["streamer"], "status": o["status"], "confidence": o["confidence"],
                                   "url": o["url"]} for o in rows[:20]]}, {}
        if name == "opportunity_update":
            from . import opps
            o = opps.set_status(int(args["id"]), args["status"], args.get("note", ""), args.get("amount"))
            return {"ok": True, "id": o["id"], "status": o["status"], "title": o["title"]}, {"opportunities": [o["id"]]}
        if name == "study_campaign":
            from . import opps
            stop.spawn(None, opps.study, int(args["id"]))
            return {"ok": True, "note": "reading the campaign pages now; the explanation will appear in this chat"}, {}
        if name == "agent_browse":
            from . import agent_browser, browser_ctl
            return browser_ctl.run_task(agent_browser.AGENT_TAB, args["goal"], who=me["name"], start_url=args.get("url") or None,
                                        max_steps=20, research=True), {}
        if name == "autopilot_status":
            from . import autopilot
            return autopilot.summary(), {}
    except PermissionError as e:
        return {"error": str(e)}, {}
    except stop.Stopped:
        raise
    except Exception as e:
        return {"error": f"{e.__class__.__name__}: {e}"[:400]}, {}
    return {"error": f"unhandled tool {name}"}, {}


def browser_ctl_clip(cid, version):
    from . import browser_ctl
    return browser_ctl.clip_file(cid, version)
