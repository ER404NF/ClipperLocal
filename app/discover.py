"""Find live GTA 6 streams and top clips via the official Twitch API."""
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import requests

from . import config

_token = {"value": None, "exp": 0, "key": None}
_game_id = {}
HELIX = "https://api.twitch.tv/helix"


def _headers(cfg):
    tw = cfg.get("twitch") or {}
    if not tw.get("client_id") or not tw.get("client_secret"):
        raise RuntimeError("Twitch isn't connected yet. Open Setup check and paste the Twitch Client ID and secret.")
    key = (tw["client_id"], tw["client_secret"])  # new keys must never reuse the old keys' token
    if not _token["value"] or _token["key"] != key or time.time() > _token["exp"]:
        r = requests.post(
            "https://id.twitch.tv/oauth2/token",
            params={
                "client_id": tw["client_id"],
                "client_secret": tw["client_secret"],
                "grant_type": "client_credentials",
            },
            timeout=20,
        )
        r.raise_for_status()
        j = r.json()
        _token["value"] = j["access_token"]
        _token["key"] = key
        _token["exp"] = time.time() + j.get("expires_in", 3600) - 60
    return {"Client-Id": tw["client_id"], "Authorization": f"Bearer {_token['value']}"}


def _get(cfg, path, params):
    r = requests.get(f"{HELIX}/{path}", headers=_headers(cfg), params=params, timeout=20)
    if r.status_code == 401:  # expired or revoked token: get a new one once
        _token["value"] = None
        r = requests.get(f"{HELIX}/{path}", headers=_headers(cfg), params=params, timeout=20)
    r.raise_for_status()
    return r.json().get("data", [])


def game_id(cfg) -> str:
    name = (cfg.get("twitch") or {}).get("game_name", "Grand Theft Auto VI")
    if name not in _game_id:
        data = _get(cfg, "games", {"name": name})
        if not data:  # spelled slightly differently on Twitch
            data = [g for g in _get(cfg, "search/categories", {"query": name}) if g["name"].lower() == name.lower()]
        if not data:
            raise RuntimeError(f"Twitch has no game called '{name}'. Check twitch.game_name.")
        _game_id[name] = data[0]["id"]
    return _game_id[name]


def _allowed(cfg, login: str) -> bool:
    if not cfg.get("only_listed_streamers", True):
        return True
    names = {s.get("name", "").lower() for s in cfg.get("streamers") or []}
    return login.lower() in names


def listed_names(cfg) -> list[str]:
    return [n for n in (config.clean_login(s.get("name")) for s in cfg.get("streamers") or []) if n]


def _live_item(cfg, s) -> dict:
    return {"streamer": s["user_login"], "title": s["title"], "viewers": s["viewer_count"],
            "url": f"https://www.twitch.tv/{s['user_login']}", "kind": "live", "listed": _allowed(cfg, s["user_login"]),
            "game": s.get("game_name", ""), "thumb": s["thumbnail_url"].replace("{width}", "320").replace("{height}", "180")}


def _clip_item(cfg, c, login: str) -> dict:
    return {"streamer": login, "title": c["title"], "viewers": c["view_count"], "duration": c["duration"], "url": c["url"],
            "kind": "clip", "listed": _allowed(cfg, login), "created": c.get("created_at", ""), "thumb": c["thumbnail_url"]}


def live_streams(cfg, streamer: str = "") -> list[dict]:
    """Live now. With a streamer: that channel, whatever it's playing. Without: your list first, then the game's biggest."""
    if streamer:
        return [_live_item(cfg, s) for s in _get(cfg, "streams", {"user_login": config.clean_login(streamer)})]
    found = {}
    if listed_names(cfg):  # a smaller streamer on your list is rarely in the game's top 100
        for s in _get(cfg, "streams", {"user_login": listed_names(cfg)[:100], "first": 100}):
            found[s["user_login"]] = _live_item(cfg, s)
    for s in _get(cfg, "streams", {"game_id": game_id(cfg), "first": 100}):
        found.setdefault(s["user_login"], _live_item(cfg, s))
    return sorted(found.values(), key=lambda x: (not x["listed"], -x["viewers"]))


def user(cfg, login: str) -> dict | None:
    data = _get(cfg, "users", {"login": config.clean_login(login)})
    return data[0] if data else None


def identify(cfg, url: str) -> tuple[str, str]:
    """(kind, streamer) of a pasted link, as far as the link (and Twitch) can tell. '' = unknown."""
    u = urlparse(url)
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    parts = [p for p in u.path.split("/") if p]
    try:
        if host == "clips.twitch.tv" and parts:
            data = _get(cfg, "clips", {"id": parts[0]})
            return "clip", data[0]["broadcaster_name"].lower() if data else ""
        if host == "twitch.tv" and parts:
            if parts[0] == "videos" and len(parts) > 1:
                data = _get(cfg, "videos", {"id": parts[1]})
                return "vod", data[0]["user_login"].lower() if data else ""
            if len(parts) > 2 and parts[1] == "clip":
                return "clip", config.clean_login(parts[0])
            return "live", config.clean_login(parts[0])
    except Exception:
        return ("clip" if host == "clips.twitch.tv" else "vod"), ""
    if host == "kick.com" and parts:
        return ("vod" if len(parts) > 1 else "live"), config.clean_login(parts[0])
    return "vod", ""


VOD_SECTION = 30 * 60  # seconds of a past stream cut when nobody says how much


def vod_window(url: str, start: float | None, end: float | None) -> tuple[float | None, float | None]:
    """Which part of a past stream to download. Past streams run for hours, so without an end it is VOD_SECTION long,
    from `start`, else from the ?t=1h2m3s of a link copied at a moment, else from the beginning.
    Other links (a YouTube video, say) are taken whole."""
    u = urlparse(url)
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if not ((host == "twitch.tv" and u.path.startswith("/videos/")) or (host == "kick.com" and "/videos/" in u.path)):
        return start, end
    if start is None:
        t = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", parse_qs(u.query).get("t", [""])[0])
        start = sum(int(n or 0) * s for n, s in zip(t.groups(), (3600, 60, 1))) if t else 0
    return start, end if end is not None and end > start else start + VOD_SECTION


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def search(cfg, what: str, streamer: str = "", mine: bool = False) -> dict:
    """What the Find videos page and the crew show: {items, notes}."""
    names = [streamer] if streamer else listed_names(cfg)
    if mine and not names:
        return {"items": [], "notes": ["Your streamer list is empty. Add a streamer above first."]}
    notes: list[str] = []
    if what == "vods":
        if not names:
            return {"items": [], "notes": ["Pick a streamer to see past streams."]}
        items = [v for n in names[:5] for v in recent_vods(cfg, n)]
        notes = [] if items else ["No saved past streams. Many streamers delete them after a few days."]
    elif what == "clips" and (streamer or mine):
        clips, empty = streamer_clips(cfg, names)
        items = sorted((c for lst in clips.values() for c in lst[:12]), key=lambda x: -x["viewers"])
        notes = list(empty.values())
    elif what == "live" and (streamer or mine):
        live = {x["streamer"].lower(): x for x in (live_streams(cfg, streamer) if streamer else live_streams(cfg))}
        items = [live[n] for n in names if n in live]
        offline = [n for n in names if n not in live]
        notes = [f"Not live right now: {', '.join(offline)}."] if offline else []
    else:
        items = live_streams(cfg) if what == "live" else top_clips(cfg)
    return {"items": items[:40], "notes": notes}


def explain(e: Exception) -> str:
    """A Twitch failure in words the operator can act on."""
    status = getattr(getattr(e, "response", None), "status_code", None)
    if isinstance(e, requests.ConnectionError | requests.Timeout):
        return "Couldn't reach Twitch. Check your internet connection and try again."
    if status in (400, 401, 403):
        return "Twitch rejected the saved keys. Open Setup check and paste the Client ID and secret again."
    if status == 429:
        return "Twitch says too many requests. Wait a minute and try again."
    return str(e)[:200]


def streamer_clips(cfg, names: list[str]) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """Each streamer's own clips of the game: the last 24 hours, else the last 7 days.
    Returns ({login: clips, most viewed first}, {login: why there are none})."""
    logins = [n for n in dict.fromkeys(config.clean_login(x) for x in names) if n]
    if not logins:
        return {}, {}
    ids = {u["login"].lower(): u["id"] for u in _get(cfg, "users", {"login": logins[:100]})}
    gid = game_id(cfg)
    game = (cfg.get("twitch") or {}).get("game_name", "Grand Theft Auto VI")
    clips, notes = {}, {}
    for login in logins:
        if login not in ids:
            notes[login] = f"There is no Twitch channel called '{login}'. Check the spelling."
            continue
        picked = []
        for days in (1, 7):
            start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            data = _get(cfg, "clips", {"broadcaster_id": ids[login], "started_at": start, "first": 100})
            picked = [c for c in data if str(c.get("game_id")) == str(gid)]
            if picked:
                break
        if picked:
            clips[login] = sorted((_clip_item(cfg, c, login) for c in picked), key=lambda x: -x["viewers"])
        else:
            notes[login] = f"{login} has no {game} clips from the last 7 days."
    return clips, notes


def top_clips(cfg, hours: int = 24) -> list[dict]:
    start = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for c in _get(cfg, "clips", {"game_id": game_id(cfg), "started_at": start, "first": 100}):
        out.append(
            {
                "streamer": c["broadcaster_name"].lower(),
                "title": c["title"],
                "viewers": c["view_count"],
                "duration": c["duration"],
                "url": c["url"],
                "kind": "clip",
                "listed": _allowed(cfg, c["broadcaster_name"]),
                "thumb": c["thumbnail_url"],
            }
        )
    out.sort(key=lambda x: (not x["listed"], -x["viewers"]))
    return out


def recent_vods(cfg, login: str, n: int = 5) -> list[dict]:
    login = config.clean_login(login)
    if not login:
        raise RuntimeError("Type a streamer's Twitch name first.")
    users = _get(cfg, "users", {"login": login})
    if not users:
        return []
    vids = _get(cfg, "videos", {"user_id": users[0]["id"], "type": "archive", "first": n})
    return [
        {
            "streamer": login,
            "title": v["title"],
            "url": v["url"],
            "duration": v["duration"],
            "kind": "vod",
            "listed": _allowed(cfg, login),
            "thumb": v["thumbnail_url"].replace("%{width}", "320").replace("%{height}", "180"),
        }
        for v in vids
    ]
