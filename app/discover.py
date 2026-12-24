"""Finds live streams, clips and past streams of the streamers on the list, and tells what a pasted link is.

With Twitch keys: the official Twitch API (also finds everyone who plays the game).
Without keys, and for YouTube and Kick channels: the public channel pages, read with yt-dlp (app/ytdlp.py)."""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import requests

from . import config, ytdlp

_token = {"value": None, "exp": 0, "key": None}
_game_id = {}
HELIX = "https://api.twitch.tv/helix"


def connected(cfg) -> bool:
    tw = cfg.get("twitch") or {}
    return bool(tw.get("client_id") and tw.get("client_secret"))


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
            "url": f"https://www.twitch.tv/{s['user_login']}", "kind": "live", "site": "twitch", "listed": _allowed(cfg, s["user_login"]),
            "game": s.get("game_name", ""), "thumb": s["thumbnail_url"].replace("{width}", "320").replace("{height}", "180")}


def _clip_item(cfg, c, login: str) -> dict:
    return {"streamer": login, "title": c["title"], "viewers": c["view_count"], "duration": c["duration"], "url": c["url"],
            "kind": "clip", "site": "twitch", "listed": _allowed(cfg, login), "created": c.get("created_at", ""), "thumb": c["thumbnail_url"]}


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


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.").removeprefix("m.")


def length_seconds(text) -> float | None:
    """Twitch's '3h8m33s' (or a plain number of seconds) in seconds."""
    if isinstance(text, int | float):
        return float(text)
    t = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?", str(text or ""))
    return float(sum(int(n or 0) * k for n, k in zip(t.groups(), (3600, 60, 1)))) or None if t else None


def length_text(seconds: float | None) -> str:
    if not seconds:
        return ""
    h, m = int(seconds // 3600), int(seconds % 3600 // 60)
    return f"{h}h{m:02d}m" if h else f"{m}m{int(seconds % 60):02d}s"


def _known_streamer(cfg, info: dict) -> str:
    """The name on our list this video's channel stands for, else the channel's own name. For Twitch clips 'uploader' is the
    viewer who made the clip, so the channel comes first."""
    creators = info.get("creators") or []
    names = [config.clean_login(x) for x in (info.get("uploader_id") if str(info.get("uploader_id", "")).startswith("@") else "",
                                             info.get("channel"), *creators, info.get("uploader"), info.get("uploader_id")) if x]
    names = [n for n in names if n and not n.isdigit()]
    return next((n for n in names if config.streamer(cfg, n)), names[0] if names else "")


def look(cfg, url: str) -> dict:
    """What a pasted link is: {kind, streamer, title, duration}. '' or None = the link doesn't say.
    Raises RuntimeError with a reason when the video can't be used (private, not started, deleted)."""
    host, parts = _host(url), [p for p in urlparse(url).path.split("/") if p]
    out = {"kind": "", "streamer": "", "title": "", "duration": None}
    if not parts and not urlparse(url).query:
        raise RuntimeError("That's a website's front page. Paste the link of a video, clip or channel.")
    if host == "twitch.tv" and len(parts) > 2 and parts[1] == "clip":
        return {**out, "kind": "clip", "streamer": config.clean_login(parts[0])}
    if host == "twitch.tv" and parts[0] != "videos":
        if len(parts) > 1 and parts[1] in ("videos", "clips"):
            raise RuntimeError("That's a list of videos. Open one and paste its link, or search it under Browse.")
        return {**out, "kind": "live", "streamer": config.clean_login(parts[0])}
    if connected(cfg) and host in ("twitch.tv", "clips.twitch.tv"):
        try:
            if host == "clips.twitch.tv":
                if data := _get(cfg, "clips", {"id": parts[0]}):
                    c = data[0]
                    owner = _get(cfg, "users", {"id": c["broadcaster_id"]}) if c.get("broadcaster_id") else []
                    return {"kind": "clip", "streamer": (owner[0]["login"] if owner else c["broadcaster_name"]).lower(),
                            "title": c.get("title", ""), "duration": c.get("duration")}
            elif len(parts) > 1 and (data := _get(cfg, "videos", {"id": parts[1]})):
                v = data[0]
                return {"kind": "vod", "streamer": v["user_login"].lower(), "title": v.get("title", ""),
                        "duration": length_seconds(v.get("duration"))}
        except Exception:  # noqa: BLE001 - the public page below answers too
            pass
    info = ytdlp.probe(url)
    if info.get("live_status") == "is_upcoming":
        raise RuntimeError("This stream hasn't started yet.")
    length = info.get("duration")
    kind = ("live" if info.get("is_live") or info.get("live_status") == "is_live"
            else "clip" if host == "clips.twitch.tv" or "/clip" in url or (length and length <= 90) else "vod")
    return {"kind": kind, "streamer": _known_streamer(cfg, info), "title": info.get("title") or "", "duration": length}


def games(url: str) -> list[list]:
    """What was played when on a Twitch or Kick video: [[start, end, game]] in seconds of the whole stream; end None = all of it.
    [] = the site doesn't say."""
    if _host(url) not in ("twitch.tv", "clips.twitch.tv", "kick.com"):
        return []
    try:
        info = ytdlp.probe(url)
    except RuntimeError:
        return []
    if chapters := [[c.get("start_time") or 0, c["end_time"], c.get("title") or ""] for c in info.get("chapters") or [] if c.get("end_time")]:
        return chapters
    return [[0, None, str(name)] for name in (info.get("categories") or [])[:1]]


def game_at(played: list, second: float) -> str:
    return next((g for a, b, g in played if a <= second and (b is None or second < b)), "")


VOD_SECTION = 30 * 60  # seconds of a long video cut when nobody says how much
LONG = 45 * 60         # up to here a video is taken whole


def part(url: str, kind: str, start: float | None = None, end: float | None = None, length: float | None = None,
         duration: float | None = None) -> dict:
    """Which part of a video to download: {start, end, pick}. Streams run for hours, so a long one is cut VOD_SECTION (or
    `length`) at a time: from `start`, else from the time in a link copied at a moment (?t=1h2m3s), else pick = that many
    seconds and the app finds the liveliest stretch itself."""
    if kind != "vod":
        return {"start": None, "end": None, "pick": None}
    if start is None and (t := parse_qs(urlparse(url).query).get("t", [""])[0]):
        start = length_seconds(t)
    if duration and start and start >= duration:
        raise RuntimeError(f"That start is past the end: the video is {length_text(duration)} long.")
    section = length or VOD_SECTION
    if end is not None and end > (start or 0):
        return {"start": start or 0, "end": min(end, duration or end), "pick": None}
    long = duration > LONG if duration else _host(url) in ("twitch.tv", "kick.com")
    if start is not None:
        if not long and not length:
            return {"start": start or None, "end": None, "pick": None}
        return {"start": start, "end": min(start + section, duration or start + section), "pick": None}
    if (long or length) and (not duration or duration > section):
        return {"start": None, "end": None, "pick": section}
    return {"start": None, "end": None, "pick": None}


def part_text(p: dict) -> str:
    if p["pick"]:
        return f"the liveliest {round(p['pick'] / 60)} minutes"
    return f"{clock(p['start'] or 0)} to {clock(p['end'])}" if p["end"] is not None else ""


def add(cfg, url: str, kind: str = "", streamer: str = "", title: str = "", start: float | None = None, end: float | None = None,
        length: float | None = None, duration: float | None = None, minutes: int | None = None, crew: str = "") -> dict:
    """Checks a video and puts it on the list to be cut (the caller queues it). RuntimeError says what's wrong with it."""
    from . import db
    url, streamer = url.strip(), config.clean_login(streamer)
    if kind != "file":
        if not url.lower().startswith(("http://", "https://")):
            raise RuntimeError("Paste the full link, starting with https://")
        if not (kind and streamer and duration):  # not from a search: see what the link is
            seen = look(cfg, url)
            kind, title, duration = seen["kind"] or kind, title or seen["title"], seen["duration"]
            on_twitch = _host(url) in ("twitch.tv", "clips.twitch.tv")
            # elsewhere a streamer can have a second channel, so the operator's own pick counts when the channel isn't on the list
            streamer = (seen["streamer"] if on_twitch or config.streamer(cfg, seen["streamer"]) or not streamer else streamer) or streamer
        if not streamer:
            raise RuntimeError("I can't tell whose video this is. Pick the streamer next to the link.")
        if cfg.get("only_listed_streamers", True) and not config.streamer(cfg, streamer):
            raise RuntimeError(f"'{streamer}' isn't on your streamer list. Add them on the Find videos page first.")
    p = part(url, kind, start, end, length, duration)
    minutes = max(1, min(int(minutes or 20), 240)) if kind == "live" else None
    sid = db.add_source(url, kind, streamer, title, {**p, "duration": duration, "minutes": minutes}, crew=crew)
    return {"id": sid, "streamer": streamer, "kind": kind, "part": part_text(p)}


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
        items = [v for vods in _each(lambda n: recent_vods(cfg, n, 5 if len(names) <= 5 else 2), names[:20]) for v in vods]
        notes = [] if items else ["No saved past streams. Many streamers delete them after a few days."]
    elif what == "clips" and (streamer or mine):
        clips, empty = streamer_clips(cfg, names)
        items = sorted((c for lst in clips.values() for c in lst[:12]), key=lambda x: -x["viewers"])
        notes = list(empty.values())
    elif what == "live" and (streamer or mine):
        live = {x["streamer"].lower(): x for x in live_of(cfg, names)}
        items = [live[n] for n in names if n in live]
        offline = [n for n in names if n not in live]
        notes = [f"Not live right now: {', '.join(offline)}."] if offline else []
    elif not connected(cfg):
        items, notes = [], ["Searching everyone who plays the game needs a free Twitch key (Setup check has the steps). "
                            "Your own streamers work without it."]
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


def _each(fn, items: list) -> list:
    """fn on every item at the same time, answers in the same order."""
    if len(items) < 2:
        return [fn(i) for i in items]
    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(fn, items))


# ------------------------------------------------------------------ the public channel pages (no keys)
_pages: dict[tuple, tuple[float, list]] = {}


def _page(url: str, n: int) -> list[dict]:
    """A channel page, remembered for 3 minutes."""
    hit = _pages.get((url, n))
    if not hit or time.time() - hit[0] > 180:
        hit = _pages[(url, n)] = (time.time(), ytdlp.listing(url, n))
    return hit[1]


def _site(cfg, login: str) -> tuple[str, str]:
    """(site, channel address) of a streamer on the list."""
    link = (config.streamer(cfg, login) or {}).get("link") or ""
    return ("youtube" if "youtube.com" in link else "kick" if "kick.com" in link else "twitch"), link or f"https://www.twitch.tv/{login}"


def _thumb(info: dict) -> str:
    url = info.get("thumbnail") or (info.get("thumbnails") or [{}])[-1].get("url") or ""
    return url.replace("-0x0.", "-320x180.")


def _iso(stamp) -> str:
    return datetime.fromtimestamp(float(stamp), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if stamp else ""


def _public_clips(cfg, login: str, game: str) -> list[dict]:
    """A Twitch channel's most viewed clips of the game: the last 24 hours, else the last 7 days."""
    page = f"https://www.twitch.tv/{login}/clips?filter=clips&range="
    today, week = _each(lambda days: _page(page + days, 15), ["24hr", "7d"])
    info = ytdlp.probe_many(list(dict.fromkeys(e["url"] for e in today + week)))  # only a clip's own page says which game it is
    for entries in (today, week):
        found = [e for e in entries if game.lower() in [str(c).lower() for c in info.get(e["url"], {}).get("categories") or []]]
        if found:
            return [{"streamer": login, "title": e.get("title") or "", "viewers": e.get("view_count") or 0,
                     "duration": e.get("duration") or 0, "url": e["url"], "kind": "clip", "site": "twitch",
                     "listed": _allowed(cfg, login), "created": _iso(e.get("timestamp")), "thumb": _thumb(e)}
                    for e in sorted(found, key=lambda e: -(e.get("view_count") or 0))]
    return []


def _public_vods(cfg, login: str, n: int) -> list[dict]:
    site, link = _site(cfg, login)
    if site == "kick":  # Kick has no list yt-dlp can read
        return []
    page = f"{link}/streams" if site == "youtube" else f"{link}/videos?filter=archives&sort=time"
    out = []
    for e in _page(page, n + 3 if site == "youtube" else n):
        if e.get("live_status") in ("is_upcoming", "is_live"):
            continue
        thumb = _thumb(e)
        began = re.search(r"_(\d{10})/+thumb", thumb)  # Twitch writes the stream's start time in the picture's address
        out.append({"streamer": login, "title": e.get("title") or "", "url": e["url"], "duration": length_text(e.get("duration")),
                    "seconds": e.get("duration"), "kind": "vod", "site": site, "listed": _allowed(cfg, login),
                    "created": _iso(e.get("timestamp") or (began and began[1])), "thumb": thumb})
    return out[:n]


def _public_live(cfg, login: str) -> dict | None:
    site, link = _site(cfg, login)
    try:
        d = ytdlp.probe(f"{link}/live" if site == "youtube" else link)
    except RuntimeError:
        return None
    if not (d.get("is_live") or d.get("live_status") == "is_live"):
        return None
    return {"streamer": login, "title": d.get("description") if site == "twitch" and d.get("description") else d.get("title") or "",
            "viewers": d.get("concurrent_view_count"),  # None = the page doesn't say
            "url": d.get("webpage_url") or link, "kind": "live", "site": site, "listed": _allowed(cfg, login),
            "game": ", ".join(d.get("categories") or []), "thumb": _thumb(d)}


def live_of(cfg, names: list[str]) -> list[dict]:
    """Which of these streamers are live now."""
    on_twitch = [n for n in names if _site(cfg, n)[0] == "twitch"]
    found = []
    if connected(cfg) and on_twitch:
        found = [_live_item(cfg, s) for s in _get(cfg, "streams", {"user_login": on_twitch[:100], "first": 100})]
        names = [n for n in names if n not in on_twitch]
    return found + [x for x in _each(lambda n: _public_live(cfg, n), names[:30]) if x]


# ------------------------------------------------------------------ clips and past streams
def _no_clips(site: str, login: str) -> str:
    if site == "youtube":
        return f"{login} is a YouTube channel, which has no viewer clips. Search Past streams instead."
    return f"Clips of {login} can't be searched on Kick. Open the channel, copy a clip's or past stream's link and paste it."


def streamer_clips(cfg, names: list[str]) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """Each streamer's own clips of the game: the last 24 hours, else the last 7 days.
    Returns ({login: clips, most viewed first}, {login: why there are none})."""
    logins = [n for n in dict.fromkeys(config.clean_login(x) for x in names) if n]
    game = (cfg.get("twitch") or {}).get("game_name", "Grand Theft Auto VI")
    clips, notes = {}, {}
    for login in list(logins):
        site = _site(cfg, login)[0]
        if site != "twitch":
            notes[login] = _no_clips(site, login)
            logins.remove(login)
    if not logins:
        return clips, notes
    none = lambda login: f"{login} has no {game} clips from the last 7 days."
    if not connected(cfg):
        def read(login):
            try:
                return _public_clips(cfg, login, game)
            except RuntimeError as e:
                return f"{login}: {e}"
        for login, found in zip(logins, _each(read, logins)):
            if isinstance(found, str) or not found:
                notes[login] = found or none(login)
            else:
                clips[login] = found
        return clips, notes
    ids = {u["login"].lower(): u["id"] for u in _get(cfg, "users", {"login": logins[:100]})}
    gid = game_id(cfg)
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
            notes[login] = none(login)
    return clips, notes


def top_clips(cfg, hours: int = 24) -> list[dict]:
    start = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = _get(cfg, "clips", {"game_id": game_id(cfg), "started_at": start, "first": 100})
    # a clip only carries the channel's display name, which can be in another alphabet: ask for the logins
    ids = list(dict.fromkeys(c["broadcaster_id"] for c in found if c.get("broadcaster_id")))
    logins = {u["id"]: u["login"].lower() for u in _get(cfg, "users", {"id": ids[:100]})} if ids else {}
    out = [_clip_item(cfg, c, logins.get(c.get("broadcaster_id")) or c["broadcaster_name"].lower()) for c in found]
    out.sort(key=lambda x: (not x["listed"], -x["viewers"]))
    return out


def recent_vods(cfg, login: str, n: int = 5) -> list[dict]:
    login = config.clean_login(login)
    if not login:
        raise RuntimeError("Type a streamer's name first.")
    if not connected(cfg) or _site(cfg, login)[0] != "twitch":
        return _public_vods(cfg, login, n)
    users = _get(cfg, "users", {"login": login})
    if not users:
        return []
    vids = _get(cfg, "videos", {"user_id": users[0]["id"], "type": "archive", "first": n})
    return [
        {
            "streamer": login,
            "title": v["title"],
            "url": v["url"],
            "duration": length_text(length_seconds(v["duration"])) or v["duration"],
            "seconds": length_seconds(v["duration"]),
            "kind": "vod",
            "site": "twitch",
            "listed": _allowed(cfg, login),
            "created": v.get("created_at", ""),
            "thumb": v["thumbnail_url"].replace("%{width}", "320").replace("%{height}", "180"),
        }
        for v in vids
    ]


def check_channel(cfg, text: str) -> dict:
    """A streamer the operator typed (name or channel link) -> {name, link, credit}. RuntimeError when there's no such channel."""
    link, name = config.channel_link(text), config.clean_login(text)
    if not link:
        if not name:
            raise RuntimeError("Type the streamer's name or paste the channel link.")
        exists = None  # stays so when Twitch can't be reached: take the operator's word
        try:
            if connected(cfg):
                exists = bool(user(cfg, name))
            else:
                ytdlp.probe(f"https://www.twitch.tv/{name}")
        except Exception as e:  # noqa: BLE001
            exists = False if "doesn't exist" in str(e) else None
        if exists is False:
            raise RuntimeError(f"Twitch has no channel called '{name}'. Check the spelling.")
        return {"name": name, "link": "", "credit": f"twitch.tv/{name}"}
    if "youtube.com" in link:
        d = ytdlp._json(["--flat-playlist", "-I", "1:1", link], 45)
        handle = d.get("uploader_id") or ""
        if handle.startswith("@"):  # one address per channel, however the link was written
            link, name = f"https://www.youtube.com/{handle}", config.clean_login(handle)
        else:
            name = config.clean_login(d.get("channel") or d.get("uploader") or "")
        if not name:
            raise RuntimeError("Couldn't read that YouTube channel's name. Paste its @name link.")
    return {"name": name, "link": link, "credit": link.removeprefix("https://").removeprefix("www.")}
