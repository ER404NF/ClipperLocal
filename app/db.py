"""Tiny SQLite store for sources (downloaded streams) and clips."""
import json
import sqlite3
import threading
import time
from .config import DATA

_lock = threading.Lock()
_conn = sqlite3.connect(DATA / "clipper.db", check_same_thread=False)
_conn.row_factory = sqlite3.Row
_conn.executescript(
    """
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url TEXT, kind TEXT, streamer TEXT, title TEXT,
  options TEXT DEFAULT '{}',
  status TEXT DEFAULT 'queued', message TEXT DEFAULT '',
  path TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER, start REAL, end REAL, score REAL,
  hook TEXT, title TEXT, description TEXT, reason TEXT,
  status TEXT DEFAULT 'candidate', render_path TEXT,
  posts TEXT DEFAULT '{}', is_compilation INTEGER DEFAULT 0,
  created_at REAL
);
CREATE TABLE IF NOT EXISTS channels (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT, name TEXT, method TEXT DEFAULT 'browser',
  creds TEXT DEFAULT '{}', created_at REAL,
  UNIQUE(platform, name)
);
CREATE TABLE IF NOT EXISTS chat (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role TEXT, content TEXT, data TEXT DEFAULT '{}', created_at REAL
);
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT, payload TEXT, summary TEXT,
  status TEXT DEFAULT 'pending', result TEXT DEFAULT '', created_at REAL
);
"""
)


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


def add_source(url, kind, streamer, title, options) -> int:
    cur = q(
        "INSERT INTO sources(url,kind,streamer,title,options,created_at) VALUES(?,?,?,?,?,?)",
        (url, kind, streamer, title, json.dumps(options or {}), time.time()),
    )
    return cur.lastrowid


def set_source(sid, **kw):
    sets = ",".join(f"{k}=?" for k in kw)
    q(f"UPDATE sources SET {sets} WHERE id=?", (*kw.values(), sid))


def add_clip(**kw) -> int:
    kw.setdefault("created_at", time.time())
    cols = ",".join(kw)
    cur = q(f"INSERT INTO clips({cols}) VALUES({','.join('?' * len(kw))})", tuple(kw.values()))
    return cur.lastrowid


def set_channel(cid, **kw):
    sets = ",".join(f"{k}=?" for k in kw)
    q(f"UPDATE channels SET {sets} WHERE id=?", (*kw.values(), cid))


def add_chat(role: str, content: str, data: dict | None = None) -> int:
    return q("INSERT INTO chat(role,content,data,created_at) VALUES(?,?,?,?)",
             (role, content or "", json.dumps(data or {}), time.time())).lastrowid


def set_clip(cid, **kw):
    sets = ",".join(f"{k}=?" for k in kw)
    q(f"UPDATE clips SET {sets} WHERE id=?", (*kw.values(), cid))
