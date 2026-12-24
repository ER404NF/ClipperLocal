"""Paths and settings. config.yaml (falls back to config.example.yaml) + toggles saved from the app."""
import json
import os
import re
from pathlib import Path

from . import winenv  # noqa: F401  (must run first: UTF-8, tool paths, quiet subprocesses on Windows)
import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("CLIPPERLOCAL_DATA", ROOT / "data"))   # database, logs, logins (private)
# videos and team memory sit next to the app; with CLIPPERLOCAL_DATA set (tests, a second copy) they stay together over there
_HOME = DATA if "CLIPPERLOCAL_DATA" in os.environ else ROOT
ASSETS = _HOME / "assets"                                         # all videos
SOURCES_DIR = ASSETS / "downloads"
CLIPS_DIR = ASSETS / "clips"
EXPORT_DIR = ASSETS / "export"
FILLER_DIR = ASSETS / "filler"                                    # your own background gameplay
BRAIN_DIR = _HOME / "brain"                                       # team memory, Markdown (Obsidian-compatible)
UI_DIR = ROOT / "desktop" / "ui"
PORT = int(os.environ.get("CLIPPERLOCAL_PORT", 8765))
PHONE_PORT = 8766
for d in (DATA, SOURCES_DIR, CLIPS_DIR, EXPORT_DIR, FILLER_DIR, BRAIN_DIR, DATA / "shots"):
    d.mkdir(parents=True, exist_ok=True)

SETTINGS = DATA / "settings.json"  # toggles changed from the app override config.yaml

DEFAULTS = {
    "team": {"model": "qwen3.5:9b", "parallel": 0, "ctx": 12288},
    "autopilot": {"enabled": False, "timezone": "Europe/Istanbul", "window_start": "16:00", "window_end": "22:00",
                  "max_per_account_per_day": 2, "require_italy_box": True, "min_score": 6.0, "gap_minutes": 15, "dry_run": False},
    "network": {"italy_box_proxy": "", "expect_country": "IT", "verify_tab_exit": True},
    "phone": {"adb": "adb", "serial": "", "edits_package": ""},
    "research": {"provider": "ddgs", "brave_key": ""},
    "fury": {"port": 35000, "profiles": {}},
    "scout": {"enabled": True, "time": "10:00", "focus": "GTA 6", "sites": "", "max_pages": 10},
}


def load() -> dict:
    path = ROOT / "config.yaml"
    if not path.exists():
        path = ROOT / "config.example.yaml"
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    for section, values in DEFAULTS.items():
        merged = dict(values)
        merged.update(cfg.get(section) or {})
        cfg[section] = merged
    if SETTINGS.exists():
        try:
            over = json.loads(SETTINGS.read_text(encoding="utf-8"))
            for section, values in over.items():
                cfg.setdefault(section, {}).update(values or {})
        except Exception:
            pass
    cfg["streamers"] = _streamers(cfg.get("streamers"))
    # the one team model also drives the classic agent + clip scoring
    cfg.setdefault("llm", {})
    cfg["llm"]["model"] = cfg["team"]["model"]
    return cfg


def clean_login(text) -> str:
    """'@Name', 'twitch.tv/Name', 'https://www.twitch.tv/Name?x=1' and 'youtube.com/@Name' all mean the name 'name'."""
    s = str(text or "").strip().lower()
    s = re.sub(r"^(https?://)?(www\.|m\.)?(twitch\.tv|kick\.com|youtube\.com(/c|/user)?)/", "", s)
    return re.sub(r"[^a-z0-9_]", "", s.lstrip("@").split("/")[0].split("?")[0])


def channel_link(text) -> str:
    """The channel's own address when the text is a YouTube or Kick channel link; '' = a Twitch name or link."""
    s = str(text or "").strip()
    if m := re.match(r"(?:https?://)?(?:www\.|m\.)?youtube\.com/(@[^/?#\s]+|(?:c|user|channel)/[^/?#\s]+)", s, re.I):
        return f"https://www.youtube.com/{m[1]}"
    if m := re.match(r"(?:https?://)?(?:www\.)?kick\.com/([A-Za-z0-9_-]+)", s, re.I):
        return f"https://kick.com/{m[1].lower()}"
    return ""


def _streamers(from_file) -> list[dict]:
    """Everyone the crew may clip: config.yaml, the app's own list, and campaigns the operator applied to (app/opps.py)."""
    groups = [("file", [x if isinstance(x, dict) else {"name": x} for x in from_file or []])]
    try:
        from . import db
        groups += [("app", db.added_streamers()), ("campaign", db.campaign_allowlist())]
    except Exception:
        pass
    out, seen = [], set()
    for origin, items in groups:
        for item in items:
            name = clean_login(item.get("name"))
            if name and name not in seen:
                seen.add(name)
                out.append({**item, "name": name, "origin": origin})
    return out


def save_setting(section: str, key: str, value):
    over = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    over.setdefault(section, {})[key] = value
    SETTINGS.write_text(json.dumps(over, indent=2), encoding="utf-8")


def streamer(cfg: dict, name: str) -> dict | None:
    for s in cfg.get("streamers") or []:
        if s.get("name", "").lower() == (name or "").lower():
            return s
    return None
