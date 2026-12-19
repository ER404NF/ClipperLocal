"""Campaign scouting and the campaign lifecycle.

The Agent looks for clipping campaigns on the web (daily, or when you ask), reads the pages with its own browser, and
reports what it found. Every fact it reports must be on the page it read: quotes are checked against the page text, a pay
rate that isn't on the page is dropped, and anything the pages don't say is listed as "not stated" instead of guessed.

Lifecycle (status):  found -> interested -> applied -> active -> submitted -> paid
                     (or rejected / expired / dismissed at any point)
You do the applying yourself. When you say "I applied", the Agent studies the campaign's rules and payout terms, writes a
playbook into the brain, explains how to clip / post / submit / get paid, and briefs the production crew. From "applied" on,
the campaign's streamer is on the allowed list (see db.campaign_allowlist) so the crew may clip them."""
import json
import re
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from . import agent_browser, brain, config, db, research, stop, team

STATUSES = ("found", "interested", "applied", "active", "submitted", "paid", "rejected", "expired", "dismissed")
SOCIAL_HOSTS = ("youtube.com", "youtu.be", "tiktok.com", "instagram.com", "facebook.com", "twitter.com", "x.com", "twitch.tv",
                "pinterest.com", "linkedin.com")
LINK_WORDS = ("campaign", "clip", "reward", "creator", "cpm", "bounty", "earn", "gta", "apply")
STUDY_WORDS = ("rule", "term", "faq", "how", "payout", "paid", "submit", "guideline", "getting-started", "requirements")

SCOUT: dict = {"state": "idle", "done": 0, "total": 0, "current": "", "found": 0, "error": "", "started": 0.0, "finished": 0.0}
_scout_lock = threading.Lock()


# ------------------------------------------------------------------ small helpers
def canon(url: str) -> str:
    p = urlparse(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith(("utm_", "ref", "fbclid", "gclid"))]
    return urlunparse((p.scheme, p.netloc.lower(), p.path.rstrip("/") or "/", "", urlencode(q), ""))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9$%.]+", " ", (s or "").lower()).strip()


def _jl(s, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def public(o: dict) -> dict:
    return {"id": o["id"], "url": o["url"], "site": o["site"], "title": o["title"], "streamer": o["streamer"],
            "credit_line": o["credit_line"], "payout_text": o["payout_text"], "rate_per_1k": o["rate_per_1k"],
            "currency": o["currency"], "platforms": _jl(o["platforms"], []), "info": _jl(o["info"], {}),
            "evidence": _jl(o["evidence"], []), "confidence": o["confidence"], "playbook": _jl(o["playbook"], {}),
            "status": o["status"], "notes": o["notes"], "found_at": o["found_at"], "updated_at": o["updated_at"],
            "studied": bool(o["studied_at"]),
            "submissions": db.rows("SELECT * FROM submissions WHERE opp_id=? ORDER BY id DESC LIMIT 30", (o["id"],))}


def listing(status: str | None = None, ids: list[int] | None = None) -> list[dict]:
    if ids:
        rows = db.rows(f"SELECT * FROM opportunities WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))
    elif status:
        rows = db.rows("SELECT * FROM opportunities WHERE status IN (%s) ORDER BY updated_at DESC" % ",".join("?" * len(status.split(","))),
                       tuple(status.split(",")))
    else:
        rows = db.rows("SELECT * FROM opportunities ORDER BY updated_at DESC LIMIT 200")
    return [public(r) for r in rows]


def get(oid: int) -> dict | None:
    r = db.one("SELECT * FROM opportunities WHERE id=?", (oid,))
    return public(r) if r else None


def _say(text: str, data: dict | None = None):
    team.post("agent", text, data or {}, room="agent")


# ------------------------------------------------------------------ reading a page: extraction that must be grounded
EXTRACT_SYSTEM = """You read one web page and decide whether it describes a CLIPPING CAMPAIGN: a program where creators are paid for
posting short clips of a streamer's or creator's content (often paid per 1,000 views).
Reply with JSON only:
{"is_campaign": true|false, "title": "campaign name as written", "streamer": "the streamer/creator whose content is clipped, as their
 Twitch name without spaces, or ''", "about_gta": true|false, "payout_text": "the payout wording COPIED from the page",
 "rate_per_1k": number or null (payment per 1,000 views in the currency shown), "currency": "USD", "platforms": ["tiktok","instagram",
 "youtube"] (only the ones the page allows), "min_payout": "", "requirements": [..], "how_to_apply": ["step", ..],
 "how_to_submit": ["step", ..], "credit_line": "credit/tag text the page requires, or ''", "deadline": "",
 "evidence": ["up to 5 short quotes, each COPIED EXACTLY from the page, max 20 words, that support the facts above"]}
Rules: use only what the page says. Unknown = "" / null / []. Never guess pay, rules or dates. If the page is not a clipping
campaign (an article, a login wall, a list of unrelated things), reply {"is_campaign": false}."""

PLAYBOOK_SYSTEM = """You read the pages of one clipping campaign (the campaign page plus its rules / FAQ / payout pages) and write the
playbook a clipping team needs. Reply with JSON only:
{"summary": "2 sentences: what the campaign is", "what_to_clip": [..], "allowed_sources": [where clips may come from],
 "allowed_platforms": ["tiktok","instagram","youtube"], "credit_and_tags": "required credit line, hashtags, mentions",
 "length_and_format": [..], "rules_dont": [..], "how_to_submit": ["step", ..], "how_views_counted": "",
 "how_paid": ["step", ..], "payout_timing": "", "min_payout": "", "payout_method": "", "review_process": "",
 "open_questions": ["things a clipper needs to know that the pages do NOT say"],
 "evidence": ["up to 8 short quotes COPIED EXACTLY from the pages (max 20 words) that support the rules and payout facts"]}
Rules: use only what the pages say. Unknown = "" / []. Never guess. If the pages don't explain how to submit clips or how and when
you get paid, leave those empty and put the question in open_questions."""


def _rate_on_page(rate, payout_text: str, text: str, payout_ok: bool) -> bool:
    if rate is None:
        return False
    forms = {f"{rate:g}", f"{rate:.2f}", f"{rate:.1f}"}
    if payout_ok and any(f in payout_text for f in forms):
        return True
    return any(re.search(r"[$€£]\s?" + re.escape(f) + r"(?![\d])", text) for f in forms)


def grounded(d: dict, text: str) -> dict:
    """Keep only what is really on the page. Returns the cleaned dict plus 'confidence' and 'unverified' notes."""
    n = _norm(text)
    ev = [q for q in (d.get("evidence") or []) if isinstance(q, str) and len(q) >= 8 and _norm(q) in n]
    notes = []
    payout = (d.get("payout_text") or "").strip()
    payout_ok = bool(payout) and _norm(payout) in n
    if payout and not payout_ok:
        notes.append("The payout wording could not be found on the page, so it was dropped.")
        payout = ""
    rate = d.get("rate_per_1k")
    try:
        rate = float(rate) if rate not in (None, "") else None
    except (TypeError, ValueError):
        rate = None
    if rate is not None and not _rate_on_page(rate, payout, text, payout_ok):
        notes.append(f"A pay rate of {rate:g} per 1,000 views was not found on the page, so it was dropped.")
        rate = None
    conf = "high" if len(ev) >= 2 and (rate is not None or payout_ok) else "medium" if ev else "low"
    out = dict(d)
    out.update(evidence=ev, payout_text=payout, rate_per_1k=rate, confidence=conf, unverified=notes)
    return out


def _extract(page: dict, focus: str) -> dict | None:
    text = page["text"][:7000]
    d = team.ask_json(EXTRACT_SYSTEM, f"PAGE ADDRESS: {page['url']}\nPAGE TITLE: {page.get('title', '')}\n\nPAGE TEXT:\n\"\"\"\n{text}\n\"\"\"")
    if not d.get("is_campaign"):
        return None
    g = grounded(d, text)
    if not (g.get("title") or g.get("payout_text") or g["evidence"]):
        return None
    return g


# ------------------------------------------------------------------ saving
def _save(d: dict, page: dict) -> tuple[int, bool]:
    url = canon(page["url"])
    streamer = re.sub(r"[^a-z0-9_]", "", (d.get("streamer") or "").lower().lstrip("@"))
    plats = [p for p in (d.get("platforms") or []) if p in ("tiktok", "instagram", "youtube")]
    info = {k: d.get(k) for k in ("min_payout", "requirements", "how_to_apply", "how_to_submit", "deadline", "about_gta", "unverified")}
    fields = dict(site=(urlparse(url).hostname or ""), title=(d.get("title") or page.get("title") or "")[:160],
                  credit_line=(d.get("credit_line") or "")[:200], payout_text=d.get("payout_text", ""), rate_per_1k=d.get("rate_per_1k"),
                  currency=(d.get("currency") or "")[:8], platforms=json.dumps(plats), info=json.dumps(info),
                  evidence=json.dumps(d.get("evidence") or []), confidence=d.get("confidence", "low"), updated_at=time.time())
    row = db.one("SELECT * FROM opportunities WHERE url=?", (url,))
    if row:
        if row["streamer"]:  # the operator may have corrected it
            streamer = row["streamer"]
        sets = ",".join(f"{k}=?" for k in (*fields, "streamer"))
        db.q(f"UPDATE opportunities SET {sets} WHERE id=?", (*fields.values(), streamer, row["id"]))
        return row["id"], False
    cols = ["url", "streamer", "status", "found_at", *fields]
    oid = db.q(f"INSERT INTO opportunities({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
               (url, streamer, "found", time.time(), *fields.values())).lastrowid
    return oid, True


# ------------------------------------------------------------------ scouting
def _candidates(cfg: dict, focus: str, hint: str) -> list[str]:
    sc = cfg.get("scout") or {}
    urls: list[str] = []
    for site in [u.strip() for u in (sc.get("sites") or "").splitlines() if u.strip().startswith("http")]:
        urls.append(site)
        try:
            urls += agent_browser.pick_links(agent_browser.read_page(site), LINK_WORDS, limit=8)
        except Exception:
            pass
    queries = [f"{focus} clipping campaign pay per 1000 views", f"{focus} streamer clipping campaign Whop content rewards",
               f"{focus} clip campaign how to apply creators get paid"]
    if hint:
        queries.insert(0, f"{hint} clipping campaign")
    for q in queries:
        try:
            for r in research.search(q, 8):
                host = (urlparse(r.get("url") or "").hostname or "").lower()
                if r.get("url") and not any(host == h or host.endswith("." + h) for h in SOCIAL_HOSTS):
                    urls.append(r["url"])
        except Exception:
            continue
    seen, out = set(), []
    for u in urls:
        c = canon(u)
        if c not in seen and agent_browser.host_ok(u):
            seen.add(c)
            out.append(u)
    return out


def scout(hint: str = "", daily: bool = False) -> dict:
    """Look for clipping campaigns now. Posts what it found in the Agent chat."""
    if not _scout_lock.acquire(blocking=False):
        return {"ok": False, "error": "Already searching. I'll report when I'm done."}
    new_ids: list[int] = []
    try:
        cfg = config.load()
        focus = (hint or (cfg.get("scout") or {}).get("focus") or "GTA 6").strip()
        maxp = int((cfg.get("scout") or {}).get("max_pages") or 10)
        SCOUT.update(state="running", done=0, total=0, current="", found=0, error="", started=time.time(), finished=0.0)
        from . import llm
        if not llm.available(cfg):
            SCOUT["error"] = "The AI engine isn't running."
            _say("I can't search for campaigns right now because the AI engine isn't running. Open Setup check and fix it, then ask me again.")
            return {"ok": False, "error": SCOUT["error"]}
        urls = _candidates(cfg, focus, hint)[:maxp]
        SCOUT["total"] = len(urls)
        checked = 0
        for u in urls:
            stop.check()
            SCOUT["current"] = u
            try:
                page = agent_browser.read_page(u)
                if len(page["text"]) >= 200:
                    d = _extract(page, focus)
                    checked += 1
                    if d:
                        oid, is_new = _save(d, page)
                        if is_new:
                            new_ids.append(oid)
                            SCOUT["found"] = len(new_ids)
            except Exception:
                pass
            SCOUT["done"] += 1
            agent_browser.pause()
        _report_scout(new_ids, checked, focus, daily)
        return {"ok": True, "new": new_ids, "pages_read": checked}
    except Exception as e:  # noqa: BLE001
        SCOUT["error"] = f"{e.__class__.__name__}: {str(e)[:160]}"
        _say(f"My search for campaigns stopped: {SCOUT['error']}")
        return {"ok": False, "error": SCOUT["error"]}
    finally:
        SCOUT.update(state="idle", finished=time.time(), current="")
        _scout_lock.release()


def _report_scout(new_ids: list[int], checked: int, focus: str, daily: bool):
    if not new_ids:
        if not checked:
            _say(f"{'Daily search: ' if daily else ''}I couldn't read any pages about {focus} clipping campaigns, so I don't know "
                 "if there are new ones. Check the internet connection and Web search on Setup check, or add the campaign "
                 "page's address in Settings.")
            return
        _say(f"{'Daily search: ' if daily else ''}I read {checked} page{'s' if checked != 1 else ''} about {focus} clipping campaigns and found "
             f"nothing new. The campaigns I found earlier are on the Campaigns page.")
        return
    opps = [get(i) for i in new_ids]
    lines = []
    for o in opps:
        pay = o["payout_text"] or "payout not stated"
        lines.append(f"- **{o['title'] or o['site']}** on {o['site']}: {pay}" + (" (pay verified on the page)" if o["confidence"] == "high" else ""))
    _say(f"{'Today I found' if daily else 'I found'} {len(opps)} new campaign{'s' if len(opps) != 1 else ''} about {focus}:\n" + "\n".join(lines) +
         "\n\nOpen one to see how to apply. Tell me when you've applied and I'll work out the next steps.", {"opportunities": new_ids})


# ------------------------------------------------------------------ studying a campaign after you applied
def _study_text(o: dict) -> tuple[str, list[str]]:
    main = agent_browser.read_page(o["url"])
    parts, urls = [f"[{main['url']}]\n{main['text'][:6000]}"], [main["url"]]
    for u in agent_browser.pick_links(main, STUDY_WORDS, limit=3):
        stop.check()
        try:
            pg = agent_browser.read_page(u)
            parts.append(f"[{pg['url']}]\n{pg['text'][:3500]}")
            urls.append(pg["url"])
        except Exception:
            continue
        agent_browser.pause()
    return "\n\n".join(parts)[:14000], urls


def study(oid: int, brief_crew: bool = True) -> dict:
    o = get(oid)
    if not o:
        return {"ok": False, "error": "no such campaign"}
    try:
        text, urls = _study_text(o)
    except Exception as e:  # noqa: BLE001
        _say(f"I couldn't open the campaign page for **{o['title']}** ({e.__class__.__name__}). Open it yourself and tell me what the rules say, or try again later.")
        return {"ok": False, "error": str(e)[:200]}
    d = team.ask_json(PLAYBOOK_SYSTEM, f"CAMPAIGN: {o['title']} ({o['url']})\n\nPAGES:\n\"\"\"\n{text}\n\"\"\"")
    n = _norm(text)
    d["evidence"] = [q for q in (d.get("evidence") or []) if isinstance(q, str) and len(q) >= 8 and _norm(q) in n]
    d["pages"] = urls
    oq = list(d.get("open_questions") or [])
    for key, msg in (("how_to_submit", "How to submit your clips isn't stated on the pages I read."),
                     ("how_paid", "How you get paid isn't stated on the pages I read."),
                     ("payout_timing", "When payouts happen isn't stated on the pages I read.")):
        if not d.get(key) and msg not in oq:
            oq.append(msg)
    d["open_questions"] = oq
    plats = [p for p in (d.get("allowed_platforms") or []) if p in ("tiktok", "instagram", "youtube")]
    sets = {"playbook": json.dumps(d), "studied_at": time.time(), "updated_at": time.time()}
    if plats:
        sets["platforms"] = json.dumps(plats)
    if d.get("credit_and_tags") and not o["credit_line"]:
        sets["credit_line"] = str(d["credit_and_tags"])[:200]
    db._set("opportunities", oid, sets)
    o = get(oid)
    brain.write(f"Campaign - {o['title'] or o['site']}"[:80], _playbook_note(o, d), "shared", "Agent", "manager", "campaign")
    _say(explain(o, d), {"opportunities": [oid]})
    if brief_crew:
        _brief_production(o, d)
    return {"ok": True, "playbook": d}


def _bullets(items) -> str:
    return "\n".join(f"   - {i}" for i in items if i)


def explain(o: dict, d: dict) -> str:
    plats = ", ".join(o["platforms"]) or "not stated"
    pay = []
    if o["rate_per_1k"] is not None:
        pay.append(f"{o['currency'] or ''} {o['rate_per_1k']:g} per 1,000 views".strip())
    elif o["payout_text"]:
        pay.append(o["payout_text"])
    for k, lbl in (("min_payout", "minimum payout"), ("payout_timing", "paid"), ("payout_method", "via")):
        if d.get(k):
            pay.append(f"{lbl}: {d[k]}")
    out = [f"Here's how **{o['title']}** works, from the {len(d.get('pages') or [1])} page(s) I read:", ""]
    if d.get("summary"):
        out += [d["summary"], ""]
    out.append("1. **Clip:** " + ("; ".join(d.get("what_to_clip") or []) or "not stated") +
               (f" (sources: {', '.join(d['allowed_sources'])})" if d.get("allowed_sources") else ""))
    out.append(f"2. **Post to:** {plats}." + (f" Credit / tags: {d['credit_and_tags']}." if d.get("credit_and_tags") else "") +
               (" " + "; ".join(d["length_and_format"]) + "." if d.get("length_and_format") else ""))
    if d.get("rules_dont"):
        out.append("   Don't: " + "; ".join(d["rules_dont"]))
    out.append("3. **Submit:** " + (" → ".join(d.get("how_to_submit") or []) or "not stated"))
    if d.get("how_views_counted"):
        out.append(f"   Views are counted: {d['how_views_counted']}")
    out.append("4. **Get paid:** " + ("; ".join(pay) or "not stated") + (" → " + " → ".join(d["how_paid"]) if d.get("how_paid") else ""))
    if d.get("review_process"):
        out.append(f"   Review: {d['review_process']}")
    if d.get("open_questions"):
        out += ["", "**Not stated on the pages** (check before you rely on it, e.g. in the campaign's Discord or support):", _bullets(d["open_questions"])]
    out += ["", f"I saved this as a playbook in the brain and told the production crew. Clipping {o['streamer'] or 'the streamer'} starts now; "
            "nothing is posted until you approve it."]
    return "\n".join(out)


def _playbook_note(o: dict, d: dict) -> str:
    lines = [f"Campaign: {o['title']}", f"Page: {o['url']}", f"Streamer: {o['streamer'] or '?'}", f"Status: {o['status']}", "",
             d.get("summary", ""), "", f"Post to: {', '.join(o['platforms']) or 'not stated'}", f"Credit / tags: {d.get('credit_and_tags') or o['credit_line'] or 'not stated'}"]
    for key, title in (("what_to_clip", "What to clip"), ("allowed_sources", "Allowed sources"), ("length_and_format", "Length / format"),
                       ("rules_dont", "Don't"), ("how_to_submit", "How to submit"), ("how_paid", "How you get paid"), ("open_questions", "Not stated")):
        if d.get(key):
            lines += ["", f"## {title}"] + [f"- {i}" for i in d[key]]
    for key, title in (("how_views_counted", "How views are counted"), ("payout_timing", "Payout timing"), ("min_payout", "Minimum payout"),
                       ("payout_method", "Payout method"), ("review_process", "Review")):
        if d.get(key):
            lines += ["", f"## {title}", d[key]]
    if d.get("evidence"):
        lines += ["", "## Quotes from the pages"] + [f'- "{q}"' for q in d["evidence"]]
    lines += ["", "See [[Accounts]] and [[Formats]]."]
    return "\n".join(lines)


def _brief_production(o: dict, d: dict):
    brief = (f"Campaign '{o['title']}' is on: clip {o['streamer'] or 'the streamer'}. Post to {', '.join(o['platforms']) or 'tiktok, instagram, youtube'}. "
             f"Credit: {d.get('credit_and_tags') or o['credit_line'] or 'none stated'}. Rules: {'; '.join(d.get('rules_dont') or []) or 'see the playbook note'}. "
             f"Read the brain note 'Campaign - {o['title']}'.")
    db.add_chat("event", f"[Agent] {brief}", room="production")
    cfg = config.load()
    if o["streamer"] and (cfg.get("twitch") or {}).get("client_id"):
        from . import crew
        stop.spawn("production", crew.hunt, brief, [o["streamer"]])


# ------------------------------------------------------------------ lifecycle
_MONEY = {"applied": "in review", "active": "active", "submitted": "active", "paid": "paid", "rejected": "ended", "expired": "ended", "dismissed": "ended"}


def _sync_money(o: dict, amount: float | None = None):
    from . import money
    name = (o["title"] or o["site"])[:80]
    row = db.one("SELECT * FROM campaigns WHERE name=?", (name,))
    status = _MONEY.get(o["status"], "active")
    earned = (row["earned"] if row else 0) + (amount or 0)
    money.save_campaign(name, o["streamer"], o["rate_per_1k"] or 0, row["views"] if row else 0, earned, status, row["id"] if row else None)


def apply_steps(o: dict) -> str:
    steps = (o["info"] or {}).get("how_to_apply") or []
    if steps:
        return "To apply:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) + f"\n\nThe page: {o['url']}"
    return f"The page doesn't spell out the steps I could read. Open it here and look for the apply / join button: {o['url']}"


def set_status(oid: int, status: str, note: str = "", amount: float | None = None) -> dict:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    o = get(oid)
    if not o:
        raise ValueError("no such campaign")
    before = o["status"]
    sets = {"status": status, "updated_at": time.time()}
    if note:
        sets["notes"] = (o["notes"] + "\n" if o["notes"] else "") + note
    db._set("opportunities", oid, sets)
    o = get(oid)
    if status in _MONEY:
        try:
            _sync_money(o, amount if status == "paid" else None)
        except Exception:
            pass
    name = o["title"] or o["site"]
    if status == "interested":
        _say(f"Good. **{name}**: " + apply_steps(o) + "\n\nTell me when you've applied and I'll study the rules and explain how to clip, post, submit and get paid.", {"opportunities": [oid]})
    elif status in ("applied", "active") and before not in ("applied", "active", "submitted") and not o["studied"]:
        _say(f"Nice. Let me read the rules and payout terms of **{name}** properly, then I'll tell you exactly what to do next.")
        stop.spawn("agent", study, oid)
    elif status == "submitted":
        _say(f"Noted: you submitted clips to **{name}**. Payouts usually follow the campaign's review period; tell me when you get paid" +
             (f" (the pages say: {o['playbook'].get('payout_timing')})" if o["playbook"].get("payout_timing") else "") + ".", {"opportunities": [oid]})
    elif status == "paid":
        _say(f"Great, **{name}** paid" + (f" {amount:g}" if amount else "") + ". I added it to the Monetization page.")
    elif status in ("rejected", "expired", "dismissed"):
        _say(f"Okay, I closed **{name}** ({status}). The crew won't clip for it any more.")
    return o


def update_fields(oid: int, streamer: str | None = None, credit_line: str | None = None, notes: str | None = None) -> dict:
    sets = {"updated_at": time.time()}
    if streamer is not None:
        sets["streamer"] = re.sub(r"[^a-z0-9_]", "", streamer.lower().lstrip("@"))
    if credit_line is not None:
        sets["credit_line"] = credit_line[:200]
    if notes is not None:
        sets["notes"] = notes
    db._set("opportunities", oid, sets)
    return get(oid)


# ------------------------------------------------------------------ posted clips -> links to submit
def _opp_for_clip(cid: int) -> dict | None:
    c = db.one("SELECT source_id FROM clips WHERE id=?", (cid,))
    if not c or not c["source_id"]:
        return None
    src = db.one("SELECT streamer FROM sources WHERE id=?", (c["source_id"],))
    if not src or not src["streamer"]:
        return None
    return db.one("SELECT * FROM opportunities WHERE lower(streamer)=? AND status IN ('applied','active','submitted') "
                  "ORDER BY updated_at DESC", (src["streamer"].lower(),))


def on_posted(cid: int, key: str, link: str = "") -> int | None:
    """A clip for a campaign went live: remember the link and remind the operator how to submit it."""
    row = _opp_for_clip(cid)
    if not row:
        return None
    dup = db.one("SELECT id FROM submissions WHERE opp_id=? AND clip_id=? AND channel=?", (row["id"], cid, key))
    if dup:
        if link:
            db.q("UPDATE submissions SET link=? WHERE id=?", (link, dup["id"]))
        return dup["id"]
    sid = db.q("INSERT INTO submissions(opp_id,clip_id,channel,link,created_at) VALUES(?,?,?,?,?)", (row["id"], cid, key, link, time.time())).lastrowid
    o = public(row)
    steps = o["playbook"].get("how_to_submit") or []
    text = (f"Clip #{cid} is live on {key}" + (f": {link}" if link else ". I couldn't read its link: open the post and copy its address.") +
            f"\n\nSubmit it to **{o['title']}**: " + (" -> ".join(steps) if steps else "the pages didn't explain how to submit. Check the campaign page or its Discord."))
    _say(text, {"opportunities": [row["id"]]})
    return sid


def set_submission(sid: int, status: str | None = None, link: str | None = None) -> dict:
    row = db.one("SELECT * FROM submissions WHERE id=?", (sid,))
    if not row:
        raise ValueError("no such submission")
    if status not in (None, "to_submit", "submitted"):
        raise ValueError("status must be to_submit or submitted")
    sets = {}
    if status:
        sets["status"] = status
    if link is not None:
        sets["link"] = link.strip()[:500]
    db._set("submissions", sid, sets)
    if status == "submitted":
        opp = db.one("SELECT status FROM opportunities WHERE id=?", (row["opp_id"],))
        if opp and opp["status"] in ("applied", "active"):
            set_status(row["opp_id"], "submitted")
    return db.one("SELECT * FROM submissions WHERE id=?", (sid,))


# ------------------------------------------------------------------ the daily search
def _tz_now():
    from . import autopilot
    return autopilot.now()


def _loop():
    while True:
        time.sleep(60)
        try:
            cfg = config.load()
            sc = cfg.get("scout") or {}
            if not sc.get("enabled", True) or _scout_lock.locked():
                continue
            now = _tz_now()
            day = now.strftime("%Y-%m-%d")
            if now.strftime("%H:%M") >= str(sc.get("time") or "10:00") and sc.get("last_day") != day:
                config.save_setting("scout", "last_day", day)
                stop.spawn("agent", scout, daily=True).join()  # so the Stop button can end it
        except Exception as e:  # noqa: BLE001
            print("scout loop:", e)


_started = False


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, daemon=True).start()
