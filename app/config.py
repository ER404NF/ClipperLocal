"""Loads config.yaml (falls back to config.example.yaml) and defines paths."""
import json
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"            # database, logs, browser logins (private)
ASSETS = ROOT / "assets"        # all videos
SOURCES_DIR = ASSETS / "downloads"
CLIPS_DIR = ASSETS / "clips"
EXPORT_DIR = ASSETS / "export"
UI_DIR = ROOT / "desktop" / "ui"
PORT = 8765
PHONE_PORT = 8766
for d in (DATA, SOURCES_DIR, CLIPS_DIR, EXPORT_DIR):
    d.mkdir(parents=True, exist_ok=True)


SETTINGS = DATA / "settings.json"  # toggles changed from the app override config.yaml


def load() -> dict:
    path = ROOT / "config.yaml"
    if not path.exists():
        path = ROOT / "config.example.yaml"
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if SETTINGS.exists():
        try:
            over = json.loads(SETTINGS.read_text(encoding="utf-8"))
            for section, values in over.items():
                cfg.setdefault(section, {}).update(values or {})
        except Exception:
            pass
    return cfg


def save_setting(section: str, key: str, value):
    over = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    over.setdefault(section, {})[key] = value
    SETTINGS.write_text(json.dumps(over, indent=2), encoding="utf-8")


def streamer(cfg: dict, name: str) -> dict | None:
    for s in cfg.get("streamers") or []:
        if s.get("name", "").lower() == (name or "").lower():
            return s
    return None
