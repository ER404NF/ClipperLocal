"""Loads config.yaml (falls back to config.example.yaml) and defines paths."""
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SOURCES_DIR = DATA / "sources"
CLIPS_DIR = DATA / "clips"
EXPORT_DIR = DATA / "export"
for d in (SOURCES_DIR, CLIPS_DIR, EXPORT_DIR):
    d.mkdir(parents=True, exist_ok=True)


def load() -> dict:
    path = ROOT / "config.yaml"
    if not path.exists():
        path = ROOT / "config.example.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def streamer(cfg: dict, name: str) -> dict | None:
    for s in cfg.get("streamers") or []:
        if s.get("name", "").lower() == (name or "").lower():
            return s
    return None
