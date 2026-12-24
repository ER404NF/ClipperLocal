"""Talks to the local Ollama server. Everything stays on this computer."""
import json
import re
import threading
import time

import requests


def available(cfg) -> bool:
    try:
        url = (cfg.get("llm") or {}).get("ollama_url", "http://127.0.0.1:11434")
        return requests.get(f"{url}/api/tags", timeout=2).ok
    except Exception:
        return False


_ping = {"model": None, "at": 0.0, "ok": None, "msg": "", "busy": False}


def _ctx(cfg) -> int:
    """The same memory size in every call: Ollama loads the whole model again each time it changes."""
    return int((cfg.get("team") or {}).get("ctx") or 12288)


def _do_ping(cfg) -> tuple[bool, str]:
    llm_cfg = cfg.get("llm") or {}
    url = llm_cfg.get("ollama_url", "http://127.0.0.1:11434")
    model = (cfg.get("team") or {}).get("model") or llm_cfg.get("model", "")
    body = {"model": model, "messages": [{"role": "user", "content": "Reply with the single word: ok"}], "stream": False, "think": False,
            "options": {"num_predict": 16, "num_ctx": _ctx(cfg)}}
    try:
        r = requests.post(f"{url}/api/chat", json=body, timeout=480)
        if r.status_code == 400 and "think" in r.text:
            body.pop("think")
            r = requests.post(f"{url}/api/chat", json=body, timeout=480)
    except requests.Timeout:
        return False, "it didn't answer within 8 minutes (this PC may be too slow for this model)"
    except requests.RequestException as e:
        return False, f"can't reach Ollama ({e.__class__.__name__})"
    if r.status_code == 404:
        return False, f"Ollama has no model called '{model}'. Download it or pick another one"
    if r.status_code >= 400:
        return False, f"Ollama error {r.status_code}: {r.text[:160]}"
    return True, "answers"


def ping_status(cfg) -> tuple[bool | None, str]:
    """(ok, message) of a real test question to the model. Cached for 10 minutes (2 after a failure); the question runs in
    the background, so this returns (None, '') until the first answer is in."""
    model = (cfg.get("team") or {}).get("model")
    fresh = _ping["model"] == model and time.time() - _ping["at"] < (600 if _ping["ok"] else 120)
    if not fresh and not _ping["busy"]:
        _ping["busy"] = True

        def go():
            try:
                ok, msg = _do_ping(cfg)
                _ping.update(model=model, at=time.time(), ok=ok, msg=msg)
            finally:
                _ping["busy"] = False
        threading.Thread(target=go, daemon=True).start()
    if _ping["model"] != model:
        return None, ""
    return _ping["ok"], _ping["msg"]


def ask_json(cfg, system: str, user: str) -> dict:
    llm = cfg.get("llm") or {}
    url = llm.get("ollama_url", "http://127.0.0.1:11434")
    body = {
        "model": llm.get("model", "qwen3:8b"),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "format": "json",
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0.6, "num_ctx": _ctx(cfg)},
    }
    r = requests.post(f"{url}/api/chat", json=body, timeout=300)
    if r.status_code == 400 and "think" in r.text:  # model without a thinking switch
        body.pop("think")
        r = requests.post(f"{url}/api/chat", json=body, timeout=300)
    r.raise_for_status()
    text = r.json()["message"]["content"]
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    return json.loads(m.group(0) if m else text)


SCORE_SYSTEM = """You are a short-form video editor who clips gaming livestreams for TikTok, Reels and YouTube Shorts.
You get a transcript window from a stream. Judge if it would make a viral short clip:
funny reactions, rage, shock, hype, chaotic gameplay moments, wild story moments, interactions with chat.
Boring talk, menus, silence, sponsor reads and loading screens score low.
Name a game only if the "Game" line or the transcript does. Never call it GTA 6 when another game is on.
Reply ONLY with JSON:
{"score": 1-10, "hook": "max 8 words of on-screen text that makes people keep watching, no hashtags",
 "title": "catchy post title under 70 chars",
 "description": "1-2 sentence caption with 3-5 hashtags that fit the game and the moment",
 "reason": "why it is or isn't clip-worthy, 1 sentence"}"""

COMP_SYSTEM = """You write titles for GTA 6 compilation shorts (several ranked stream moments in one video).
Reply ONLY with JSON: {"title": "under 70 chars", "hook": "max 8 words", "description": "1-2 sentences + 3-5 hashtags"}"""


def score_window(cfg, streamer: str, transcript: str, signals: str, game: str = "", stream_title: str = "") -> dict:
    game = "GTA 6" if game.lower() in ("grand theft auto vi", "gta vi") else game
    plain = f"{streamer} in {game}" if game and game != "Just Chatting" else f"{streamer} live"
    user = (
        f"Streamer: {streamer}\nGame: {game or 'not known'}\n" + (f"Stream title: {stream_title}\n" if stream_title else "") + f"Signals: {signals}\n"
        f"Transcript:\n\"\"\"\n{transcript[:3000] or '(no speech detected)'}\n\"\"\""
    )
    try:
        d = ask_json(cfg, SCORE_SYSTEM, user)
        text = lambda k, n: " ".join(str(d.get(k) or "").split())[:n]  # models sometimes answer with a list or nothing
        score = re.search(r"\d+(\.\d+)?", str(d.get("score")))
        return {"score": min(10.0, float(score[0])) if score else 0.0, "hook": text("hook", 90).strip('"'),
                "title": text("title", 100).strip('"') or plain,
                "description": text("description", 600), "reason": text("reason", 400)}
    except Exception as e:  # LLM offline -> fall back to simple text
        words = transcript.split()
        return {
            "score": 0,
            "hook": " ".join(words[:7]).upper() if words else "WAIT FOR IT...",
            "title": plain,
            "description": "#gta6 #gtavi #gaming" if game == "GTA 6" else "#gaming #streamer #clips",
            "reason": f"AI scoring failed ({e.__class__.__name__}), placeholder score",
            "fallback": True,
            "error": f"{e.__class__.__name__}: {str(e)[:200]}",
        }


def compilation_meta(cfg, items: list[dict]) -> dict:
    listing = "\n".join(f"- {i['streamer']}: {i['hook']} / {i['title']}" for i in items)
    try:
        return ask_json(cfg, COMP_SYSTEM, f"Moments in this compilation:\n{listing}")
    except Exception:
        return {
            "title": f"Top {len(items)} GTA 6 stream moments today",
            "hook": f"TOP {len(items)} GTA 6 MOMENTS",
            "description": "#gta6 #gtavi #gaming #streamers",
        }
