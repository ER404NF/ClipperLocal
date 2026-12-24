"""SQLite store: sources, clips, channels, chats, crew rooms, plans, reports, activity logs."""
import contextvars
import json
import sqlite3
import threading
import time
from .config import CLIPS_DIR, DATA, SOURCES_DIR

_lock = threading.RLock()
_conn = sqlite3.connect(DATA / "clipper.db", check_same_thread=False)
_conn.row_factory = sqlite3.Row
_conn.executescript(
    """
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url TEXT, kind TEXT, streamer TEXT, title TEXT,
  options TEXT DEFAULT '{}',
  status TEXT DEFAULT 'queued', message TEXT DEFAULT '',
  path TEXT, created_at REAL, crew TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER, start REAL, end REAL, score REAL,
  hook TEXT, title TEXT, description TEXT, reason TEXT,
  status TEXT DEFAULT 'candidate', render_path TEXT,
  posts TEXT DEFAULT '{}', is_compilation INTEGER DEFAULT 0,
  created_at REAL, found_by TEXT DEFAULT '', review TEXT DEFAULT '{}',
  layout TEXT DEFAULT '', variants TEXT DEFAULT '{}', editor TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS channels (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT, name TEXT, method TEXT DEFAULT 'browser',
  creds TEXT DEFAULT '{}', created_at REAL, proxy TEXT DEFAULT 'italy',
  UNIQUE(platform, name)
);
CREATE TABLE IF NOT EXISTS chat (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  room TEXT DEFAULT 'agent', role TEXT, author TEXT DEFAULT '',
  content TEXT, data TEXT DEFAULT '{}', created_at REAL, thread INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS threads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  room TEXT, created_at REAL, opened_at REAL
);
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT, payload TEXT, summary TEXT,
  status TEXT DEFAULT 'pending', result TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS plan_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  day TEXT, at TEXT, channel TEXT, clip_id INTEGER, method TEXT, crew TEXT,
  status TEXT DEFAULT 'draft', message TEXT DEFAULT '', link TEXT DEFAULT '', updated_at REAL
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  target TEXT DEFAULT '', text TEXT, status TEXT DEFAULT 'open', result TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  place TEXT, who TEXT, task TEXT, step TEXT, state TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS reports (
  day TEXT PRIMARY KEY, data TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS trends (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT, title TEXT, body TEXT, sources TEXT DEFAULT '[]', status TEXT DEFAULT 'new', created_at REAL
);
CREATE TABLE IF NOT EXISTS campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, streamer TEXT, rate REAL DEFAULT 0, views INTEGER DEFAULT 0,
  earned REAL DEFAULT 0, status TEXT DEFAULT 'active', updated_at REAL
);
CREATE TABLE IF NOT EXISTS stats (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  channel TEXT, metric TEXT, value REAL, goal REAL, created_at REAL
);
CREATE TABLE IF NOT EXISTS streamers (
  name TEXT PRIMARY KEY, credit TEXT DEFAULT '', allowed TEXT DEFAULT '[]', created_at REAL
);
CREATE TABLE IF NOT EXISTS notes (
  key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS tab_ports (
  key TEXT PRIMARY KEY, port INTEGER UNIQUE
);
CREATE TABLE IF NOT EXISTS submissions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opp_id INTEGER, clip_id INTEGER, channel TEXT DEFAULT '', link TEXT DEFAULT '',
  status TEXT DEFAULT 'to_submit', created_at REAL
);
CREATE TABLE IF NOT EXISTS opportunities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url TEXT UNIQUE, site TEXT DEFAULT '', title TEXT DEFAULT '', streamer TEXT DEFAULT '', credit_line TEXT DEFAULT '',
  payout_text TEXT DEFAULT '', rate_per_1k REAL, currency TEXT DEFAULT '', platforms TEXT DEFAULT '[]',
  info TEXT DEFAULT '{}', evidence TEXT DEFAULT '[]', confidence TEXT DEFAULT 'low', playbook TEXT DEFAULT '{}',
  status TEXT DEFAULT 'found', notes TEXT DEFAULT '', found_at REAL, updated_at REAL, studied_at REAL
);
"""
)


def _migrate():
    """Adds columns that older databases don't have yet."""
    want = {
        "sources": {"crew": "TEXT DEFAULT ''"},
        "streamers": {"link": "TEXT DEFAULT ''"},   # YouTube or Kick channel; '' = Twitch
        "clips": {"found_by": "TEXT DEFAULT ''", "review": "TEXT DEFAULT '{}'", "layout": "TEXT DEFAULT ''",
                  "variants": "TEXT DEFAULT '{}'", "editor": "TEXT DEFAULT ''",
                  "caption_size": "REAL DEFAULT 1"},
        "channels": {"proxy": "TEXT DEFAULT 'italy'"},
        "chat": {"room": "TEXT DEFAULT 'agent'", "author": "TEXT DEFAULT ''", "thread": "INTEGER DEFAULT 0"},
    }
    for table, cols in want.items():
        have = {r[1] for r in _conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col, decl in cols.items():
            if col not in have:
                _conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    _conn.commit()


_migrate()


def q(sql: str, args=()):
    with _lock:
        cur = _conn.execute(sql, args)
        _conn.commit()
        return cur


def rows(sql: str, args=()) -> list[dict]:
    with _lock:
        return [dict(r) for r in _conn.execute(sql, args).fetchall()]


def one(sql: str, args=()) -> dict | None:
    r = rows(sql, args)
    return r[0] if r else None


def recall(key: str, default):
    """Something the app itself remembers between restarts."""
    r = one("SELECT value FROM notes WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def remember(key: str, value):
    q("INSERT INTO notes(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))


def _set(table, rid, kw, key="id"):
    if not kw:
        return
    sets = ",".join(f"{k}=?" for k in kw)
    q(f"UPDATE {table} SET {sets} WHERE {key}=?", (*kw.values(), rid))


def _unused_id(table: str, rid: int, folder) -> int:
    """A new row must not take over the files of an old one (the database can be reset while the videos stay)."""
    with _lock:
        if not (folder / str(rid)).exists():
            return rid
        new = max(int(p.name) for p in folder.iterdir() if p.name.isdigit()) + 1
        q(f"UPDATE {table} SET id=? WHERE id=?", (new, rid))
        q("UPDATE sqlite_sequence SET seq=? WHERE name=?", (new, table))
        return new


def add_source(url, kind, streamer, title, options, crew="") -> int:
    with _lock:
        sid = q("INSERT INTO sources(url,kind,streamer,title,options,created_at,crew) VALUES(?,?,?,?,?,?,?)",
                (url, kind, streamer, title, json.dumps(options or {}), time.time(), crew)).lastrowid
        return _unused_id("sources", sid, SOURCES_DIR)


def set_source(sid, **kw):
    _set("sources", sid, kw)


def add_clip(**kw) -> int:
    kw.setdefault("created_at", time.time())
    cols = ",".join(kw)
    with _lock:
        cid = q(f"INSERT INTO clips({cols}) VALUES({','.join('?' * len(kw))})", tuple(kw.values())).lastrowid
        return _unused_id("clips", cid, CLIPS_DIR)


def set_clip(cid, **kw):
    _set("clips", cid, kw)


def set_channel(cid, **kw):
    _set("channels", cid, kw)


# ------------------------------------------------------------------ chats
# The Agent room keeps many separate chats ("threads"); they stay until the operator deletes them. Other rooms have one (0).
THREADED = ("agent",)
chat_thread: contextvars.ContextVar[int] = contextvars.ContextVar("chat_thread", default=0)  # the chat a job belongs to


def new_thread(room: str) -> int:
    now = time.time()
    return q("INSERT INTO threads(room,created_at,opened_at) VALUES(?,?,?)", (room, now, now)).lastrowid


def current_thread(room: str) -> int:
    """The chat the operator opened last."""
    if room not in THREADED:
        return 0
    with _lock:
        r = one("SELECT id FROM threads WHERE room=? ORDER BY opened_at DESC, id DESC LIMIT 1", (room,))
        return r["id"] if r else new_thread(room)


def thread_of(room: str) -> int:
    """Where a message written now belongs: the running job's own chat, else the one that is open."""
    t = chat_thread.get()
    if t and one("SELECT 1 FROM threads WHERE id=? AND room=?", (t, room)):
        return t
    return current_thread(room)


def open_thread(tid: int):
    q("UPDATE threads SET opened_at=? WHERE id=?", (time.time(), tid))


def threads(room: str) -> list[dict]:
    """Newest first, each named after the first thing the operator said in it."""
    current = current_thread(room)
    out = rows("SELECT t.id, COALESCE((SELECT content FROM chat WHERE thread=t.id AND role='user' ORDER BY id LIMIT 1), '') title, "
               "COALESCE((SELECT MAX(created_at) FROM chat WHERE thread=t.id), t.created_at) last_at "
               "FROM threads t WHERE t.room=? ORDER BY last_at DESC, t.id DESC", (room,))
    for t in out:
        t["title"] = " ".join(t["title"].split())[:60] or "New chat"
        t["current"] = t["id"] == current
    return out


def delete_thread(tid: int):
    with _lock:
        q("DELETE FROM chat WHERE thread=? AND thread!=0", (tid,))
        q("DELETE FROM threads WHERE id=?", (tid,))


def add_chat(role: str, content: str, data: dict | None = None, room: str = "agent", author: str = "") -> int:
    with _lock:
        return q("INSERT INTO chat(room,thread,role,author,content,data,created_at) VALUES(?,?,?,?,?,?,?)",
                 (room, thread_of(room), role, author, content or "", json.dumps(data or {}), time.time())).lastrowid


def _adopt_old_chats():
    """Chats from before there were threads become one saved chat."""
    for room in THREADED:
        if one("SELECT 1 FROM chat WHERE room=? AND thread=0", (room,)):
            q("UPDATE chat SET thread=? WHERE room=? AND thread=0", (new_thread(room), room))


_adopt_old_chats()


def log(place: str, who: str, task: str, step: str, state: str = "done") -> int:
    """Activity line shown in the Browser / Phone / Autopilot pages."""
    return q("INSERT INTO activity(place,who,task,step,state,created_at) VALUES(?,?,?,?,?,?)",
             (place, who, task, step, state, time.time())).lastrowid


PLATFORMS = ["tiktok", "instagram", "youtube"]


def added_streamers() -> list[dict]:
    """Streamers the operator added on the Find videos page."""
    out = []
    for r in rows("SELECT * FROM streamers ORDER BY created_at"):
        link = r["link"] or ""
        site = "youtube" if "youtube.com" in link else "kick" if "kick.com" in link else "twitch"
        out.append({"name": r["name"], "platform": site, "link": link, "campaign": "added in the app", "credit": r["credit"],
                    "allowed": json.loads(r["allowed"] or "[]") or PLATFORMS})
    return out


def save_streamer(name: str, credit: str = "", allowed: list[str] | None = None, link: str = ""):
    plats = [p for p in (allowed or []) if p in PLATFORMS] or PLATFORMS
    q("INSERT INTO streamers(name,credit,allowed,created_at,link) VALUES(?,?,?,?,?) "
      "ON CONFLICT(name) DO UPDATE SET credit=excluded.credit, allowed=excluded.allowed, link=excluded.link",
      (name, credit[:200], json.dumps(plats), time.time(), link))


def delete_streamer(name: str):
    q("DELETE FROM streamers WHERE name=?", (name,))


def campaign_allowlist() -> list[dict]:
    """Streamers from campaigns the operator applied to (status applied/active/submitted). config.load() adds these to the
    streamers list from config.yaml, so the crew may clip them."""
    out = []
    try:
        for r in rows("SELECT * FROM opportunities WHERE status IN ('applied','active','submitted') AND streamer!=''"):
            plats = json.loads(r["platforms"] or "[]") or ["tiktok", "instagram", "youtube"]
            out.append({"name": r["streamer"], "platform": "twitch", "campaign": r["title"], "credit": r["credit_line"],
                        "allowed": [p for p in plats if p in ("tiktok", "instagram", "youtube")] or ["tiktok", "instagram", "youtube"],
                        "opportunity_id": r["id"]})
    except Exception:
        pass
    return out


def tab_port(key: str, base: int = 9301) -> int:
    """The DevTools port of an account's browser tab. Assigned the first time the account is seen and never changed or reused,
    so adding or removing an account can't make the crew attach to another account's tab."""
    with _lock:
        r = one("SELECT port FROM tab_ports WHERE key=?", (key,))
        if r:
            return r["port"]
        used = {x["port"] for x in rows("SELECT port FROM tab_ports")}
        port = base
        while port in used:
            port += 1
        q("INSERT INTO tab_ports(key, port) VALUES(?, ?)", (key, port))
        return port
