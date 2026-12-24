"""What's set up and what isn't, and one-click fixes for the Setup page.

checks()   -> a list of items, each with: ok, what's wrong in plain words, and how to fix it:
              kind "auto"   the app can do it itself (download, install, start)
              kind "manual" you have to do it (plug in the phone, log in...), with the exact steps
              kind "input"  you type a value here (Twitch keys, the Italy box address)
              kind "model"  pick a model you already have, or download the recommended one
start_fix  -> runs the automatic fixes one after another as a background job with live progress.
              A failed step says what went wrong and what to do; Try again resumes (downloads continue).
summary()  -> the counts behind the red/amber flag in the sidebar (computed in the background, cached)."""
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

import requests

from . import channels, config, discover, fury, llm, models, network, setup_steps, winenv
from .setup_steps import StepFailed

REPO = "ER404NF/ClipperLocal"
WINDOWS = os.name == "nt"
GROUP_ORDER = {"required": 0, "recommended": 1, "optional": 2}
WHISPER_MB = {"tiny": 75, "base": 145, "small": 480, "medium": 1500, "large-v3": 3000}


# ------------------------------------------------------------------ helpers
def current_version() -> str:
    try:
        return json.loads((config.ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))["version"]
    except Exception:
        return "0"


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0")[:3]) or (0,)


_hw = {"v": None}


def hardware() -> tuple[float, float]:
    if _hw["v"] is None:
        _hw["v"] = setup_steps._hardware()
    return _hw["v"]


_rel = {"at": 0.0, "data": None, "busy": False}


def latest_release(force: bool = False) -> dict | None:
    """Newest GitHub release (cached for 6 hours). Offline or rate-limited: None."""
    if not force and _rel["data"] is not None and time.time() - _rel["at"] < 6 * 3600:
        return _rel["data"]
    try:
        r = requests.get(f"https://api.github.com/repos/{REPO}/releases/latest", headers=setup_steps.UA, timeout=8)
        r.raise_for_status()
        j = r.json()
        assets = {a["name"]: a["browser_download_url"] for a in j.get("assets", [])}
        _rel.update(at=time.time(), data={"tag": j.get("tag_name", ""), "version": j.get("tag_name", "").lstrip("v"),
                                          "page": j.get("html_url", ""), "installer_url": assets.get("ClipperLocal-Setup.exe"),
                                          "sums_url": assets.get("SHA256SUMS.txt")})
    except Exception:
        _rel["at"] = time.time() - 5 * 3600  # try again in an hour
    return _rel["data"]


def _refresh_release_async():
    if _rel["busy"]:
        return
    _rel["busy"] = True

    def go():
        try:
            latest_release(force=True)
        finally:
            _rel["busy"] = False
    threading.Thread(target=go, daemon=True).start()


_update_checked = {"at": 0.0}


def update_info() -> dict:
    """For the bar at the top of the app. Never blocks: GitHub is asked in the background, once an hour."""
    if time.time() - _update_checked["at"] > 3600:
        _update_checked["at"] = time.time()
        _refresh_release_async()
    rel, cur = _rel["data"], current_version()
    info = {"current": cur, "latest": (rel or {}).get("version", ""), "state": "", "pct": None, "message": "",
            "available": bool(WINDOWS and rel and rel.get("installer_url") and _ver(rel["version"]) > _ver(cur))}
    job = next((i for i in JOB["items"] if i["id"] == "update"), None)
    if job:
        info.update(state=job["state"], pct=job["pct"], message=job["message"])
    return info


def _item(id_, group, label, ok, detail="", problem="", fix=None) -> dict:
    return {"id": id_, "group": group, "label": label, "ok": bool(ok), "detail": detail, "problem": "" if ok else problem,
            "fix": None if ok else fix}


def _auto(action, what, size_mb=0, admin=False) -> dict:
    return {"kind": "auto", "action": action, "what": what, "size_mb": size_mb, "admin": admin}


def _manual(steps, page=None, button=None) -> dict:
    return {"kind": "manual", "steps": steps, "page": page, "button": button}


# ------------------------------------------------------------------ the checks
def check_ollama(cfg):
    if llm.available(cfg):
        return _item("ollama", "required", "AI engine (Ollama)", True, "running")
    if winenv.ollama_exe():
        return _item("ollama", "required", "AI engine (Ollama)", False, problem="Ollama is installed but not running.",
                     fix=_auto("ollama", "Start Ollama"))
    return _item("ollama", "required", "AI engine (Ollama)", False,
                 problem="Ollama, the program that runs the AI on this PC, isn't installed.",
                 fix=_auto("ollama", "Download Ollama and start it", 1500))


def check_model(cfg):
    name = cfg["team"]["model"]
    label = "AI model"
    if not llm.available(cfg):
        return _item("model", "required", label, False, problem=f"Can't check for '{name}' until the AI engine is running.",
                     fix=None)
    inst = models.installed()
    names = {m["name"] for m in inst}
    have = name in names or f"{name}:latest" in names
    caps = models.capabilities(name) if have else None
    usable = [{"name": m["name"], "size_gb": m["size_gb"], "caps": models.capabilities(m["name"]) or []}
              for m in inst if "embed" not in m["name"].lower()]
    usable = [m for m in usable if not m["caps"] or "tools" in m["caps"]]
    vram, ram = hardware()
    rec_name = models.recommend(vram, ram)["model"]
    rec = next((s for s in models.SUGGESTED if s["name"] == rec_name), {"name": rec_name, "size_gb": 7})
    choose = {"kind": "model", "current": name, "installed": usable, "recommended": {"name": rec["name"], "size_gb": rec.get("size_gb", 7)},
              "what": f"Download {rec['name']} (about {rec.get('size_gb', 7)} GB)", "size_mb": int(rec.get("size_gb", 7) * 1000)}
    if have and caps is not None and "tools" not in caps:
        return _item("model", "required", label, False,
                     problem=f"'{name}' can't use tools, and the crew needs that. Pick a different model.", fix=choose)
    if have:
        ok, msg = llm.ping_status(cfg)
        if ok is False:
            return _item("model", "required", label, False, problem=f"'{name}' is installed but didn't answer a test question: {msg}.", fix=choose)
        sees = "sees screenshots" if caps and "vision" in caps else "text only"
        return _item("model", "required", label, True, f"{name} · {sees}" + (" · answers" if ok else " · testing…"))
    return _item("model", "required", label, False, problem=f"The model '{name}' isn't downloaded on this PC.", fix=choose)


def check_ffmpeg(cfg):
    if shutil.which("ffmpeg"):
        return _item("ffmpeg", "required", "Video tools (ffmpeg)", True, "installed")
    return _item("ffmpeg", "required", "Video tools (ffmpeg)", False, problem="ffmpeg, which cuts and renders the videos, is missing.",
                 fix=_auto("ffmpeg", "Download ffmpeg", 150) if WINDOWS else _manual(["Install ffmpeg with your package manager (brew install ffmpeg / apt install ffmpeg)."]))


def check_webview2(cfg):
    if not WINDOWS:
        return None
    if setup_steps.webview2_installed():
        return _item("webview2", "required", "App window (WebView2)", True, "installed")
    return _item("webview2", "required", "App window (WebView2)", False,
                 problem="Microsoft WebView2, which shows the account tabs, is missing.", fix=_auto("webview2", "Install WebView2", 130))


def check_whisper(cfg):
    size = (cfg.get("whisper") or {}).get("model", "small")
    ready = setup_steps.whisper_ready(size)
    return _item("whisper", "recommended", "Captions model (Whisper)", ready, f"{size} model downloaded",
                 f"The captions model '{size}' isn't downloaded yet. Without it clips get no captions (or it downloads on first use).",
                 _auto("whisper", f"Download the captions model ({size})", WHISPER_MB.get(size, 500)))


def _adb_present() -> bool:
    return bool(shutil.which("adb"))


def check_adb(cfg):
    if _adb_present():
        return _item("adb", "recommended", "Phone tools (adb)", True, "installed")
    return _item("adb", "recommended", "Phone tools (adb)", False, problem="adb, which lets the app control the Android phone, is missing.",
                 fix=_auto("adb", "Download Google's phone tools", 12) if WINDOWS else _manual(["Install android-platform-tools with your package manager."]))


_phone = {"at": 0.0, "data": None}


def _phone_status() -> dict:
    from . import android
    if time.time() - _phone["at"] > 20 or _phone["data"] is None:
        _phone.update(at=time.time(), data=android.status())
    return _phone["data"]


def check_phone(cfg):
    if not _adb_present():
        return _item("phone", "recommended", "Phone connected", False, problem="Install the phone tools first (above).", fix=None)
    st = _phone_status()
    if st.get("connected"):
        bits = [st.get("model") or "Android", st.get("battery") and f"battery {st['battery']}"]
        return _item("phone", "recommended", "Phone connected", True, " · ".join(b for b in bits if b))
    return _item("phone", "recommended", "Phone connected", False, problem=st.get("error") or "No phone found.",
                 fix=_manual(["Plug the Android phone into this PC with a USB cable (a data cable, not charge-only).",
                              "On the phone: Settings → About phone → tap 'Build number' 7 times to unlock Developer options.",
                              "Settings → Developer options → turn on 'USB debugging'.",
                              "Look at the phone's screen: tap 'Allow' on the USB debugging prompt (tick 'Always allow').",
                              "Come back here and press Check again."]))


def check_edits(cfg):
    st = _phone_status() if _adb_present() else {}
    if not st.get("connected"):
        return _item("edits", "recommended", "Edits app on the phone", False, problem="Waiting for the phone to be connected.", fix=None)
    if st.get("edits"):
        return _item("edits", "recommended", "Edits app on the phone", True, st["edits"])
    return _item("edits", "recommended", "Edits app on the phone", False,
                 problem="The Edits app (Instagram's video editor) isn't on the phone, so the crew can't edit or post from it.",
                 fix=_manual(["On the phone, open Google Play and install 'Edits, an Instagram app'.",
                              "Open it once and log in with the Instagram account.",
                              "Come back here and press Check again."]))


def check_fury(cfg):
    label = "Fury browser"
    if not fury.installed() or not fury.core_installed():
        return _item("fury", "recommended", label, False,
                     problem="Fury, the browser the accounts are posted from, isn't fully installed.",
                     fix=_auto("fury", "Install Fury and its browser (version %s)" % fury.VERSION, 160) if WINDOWS
                     else _manual(["Install Fury from its Releases page on GitHub."]))
    keys = [c["key"] for c in channels.all_channels(cfg) if c["method"] == "browser"]
    seen = fury.overview(keys, cfg)
    if not seen["connected"]:
        return _item("fury", "recommended", label, False, problem=seen["problem"],
                     fix=_manual(["Open Fury (button on the Browser page).", "Sign in to your team server, if you use one.",
                                  "Turn on Settings > Data > Local API.", "For shared profiles, also allow them on Fury's AI assistants screen.",
                                  "Come back and press Check again."]))
    missing = [k for k in keys if not seen["assigned"].get(k)]
    if missing:
        return _item("fury", "recommended", label, False, problem="No Fury profile chosen for: " + ", ".join(missing),
                     fix=_manual(["Open the Browser page and choose a profile next to each account."]))
    return _item("fury", "recommended", label, True, f"connected · {len(seen['profiles'])} profiles")


def tailscale_installed() -> bool:
    if not WINDOWS:
        return bool(shutil.which("tailscale"))
    return Path(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe").exists()


def check_tailscale(cfg):
    if tailscale_installed():
        return _item("tailscale", "recommended", "Private link to the Italy box (Tailscale)", True, "installed")
    return _item("tailscale", "recommended", "Private link to the Italy box (Tailscale)", False,
                 problem="Tailscale, the private network between this PC and the Italy box laptop, isn't installed.",
                 fix=_auto("tailscale", "Install Tailscale (Windows asks for permission once)", 30, admin=True) if WINDOWS
                 else _manual(["Install Tailscale from tailscale.com/download."]))


def check_italy(cfg):
    nb = network.status(cached=True)
    if nb.get("ok"):
        return _item("italy_box", "recommended", "Italy box", True, f"online · traffic leaves from {nb.get('city') or nb.get('country')}")
    if not nb.get("configured"):
        problem = "No Italy box address is set. Without it the app refuses to post."
    elif nb.get("error") == "checking…":
        problem = "Checking the Italy box…"
    else:
        problem = nb.get("error") or "The Italy box isn't reachable."
    return _item("italy_box", "recommended", "Italy box", False, problem=problem, fix={
        "kind": "input", "action": "italy_box",
        "fields": [{"key": "address", "label": "Italy box address", "placeholder": "socks5://100.101.102.103:1080", "secret": False}],
        "steps": ["On the second laptop (the one in Italy), download and run ItalyBox-Setup.exe from the project's Releases page.",
                  "It shows an address like socks5://100.x.x.x:1080. Paste it below.",
                  "On this PC, open Tailscale and log in with the same account as the Italy box."],
        "button": "Save and check"})


def check_twitch(cfg):
    tw = cfg.get("twitch") or {}
    problem = ("Your own streamers' clips, live and past streams are found without keys. With a free Twitch key the search is faster and "
               "also covers everyone who plays the game.")
    if tw.get("client_id") and tw.get("client_secret"):
        saved = f"keys saved on this PC (Client ID ends in …{str(tw['client_id'])[-4:]})"
        try:
            discover._headers(cfg)  # asks Twitch for a token (kept until it expires)
        except requests.HTTPError as e:
            if getattr(e.response, "status_code", 0) in (400, 401, 403):  # saved but refused is not "set up"
                problem = "Twitch refuses the saved keys. Make a new secret on the Twitch developer page and paste both again."
            else:
                return _item("twitch", "optional", "Twitch keys (finding streams)", True, saved + "; couldn't check them right now")
        except requests.RequestException:
            return _item("twitch", "optional", "Twitch keys (finding streams)", True, saved + "; couldn't check them right now")
        else:
            return _item("twitch", "optional", "Twitch keys (finding streams)", True, saved + ", and Twitch accepts them")
    return _item("twitch", "optional", "Twitch keys (finding streams)", False,
                 problem=problem,
                 fix={"kind": "input", "action": "twitch",
                      "fields": [{"key": "client_id", "label": "Client ID", "secret": False},
                                 {"key": "client_secret", "label": "Client secret", "secret": True}],
                      "steps": ["Open dev.twitch.tv/console/apps and log in with any Twitch account.",
                                "Register an application: any name, OAuth redirect URL http://localhost, category Application Integration.",
                                "Open it, copy the Client ID, press 'New Secret' and copy the secret. Paste both below."],
                      "button": "Save and test"})


def check_channels(cfg):
    ch = channels.all_channels(cfg)
    ready = [c for c in ch if c.get("ready")]
    if ready:
        return _item("channels", "recommended", "Accounts to post to", True,
                     f"{len(ready)} account{'s' if len(ready) != 1 else ''}: " + ", ".join(c["key"] for c in ready[:4]))
    return _item("channels", "recommended", "Accounts to post to", False, problem="No account added yet, so there's nowhere to post.",
                 fix=_manual(["Open the Channels page and add each account (for example tiktok:main).",
                              "Open the Browser page, open each account's tab once and log in yourself. The login is kept."],
                             page="channels", button="Open Channels"))


def check_streamers(cfg):
    real = [s for s in cfg.get("streamers") or [] if "example" not in str(s.get("campaign", "")).lower()]
    if real:
        return _item("streamers", "recommended", "Campaigns / streamers to clip", True, ", ".join(s.get("name", "?") for s in real[:5]))
    return _item("streamers", "recommended", "Campaigns / streamers to clip", False,
                 problem="Your streamer list is empty, so the crew has nobody to clip. It only clips streamers you list here.",
                 fix=_manual(["Open the Find videos page and add the streamers whose clipping campaign you joined.",
                              "No campaign yet? The Campaigns page finds them. After you apply, its streamer is added automatically."],
                             page="find", button="Open Find videos"))


def check_search(cfg):
    r = cfg.get("research") or {}
    try:
        import ddgs  # noqa: F401
        ok = True
    except Exception:
        ok = False
    if r.get("provider") == "brave" and not r.get("brave_key"):
        return _item("search", "optional", "Web search", False, problem="Brave search is selected but has no API key.",
                     fix=_manual(["Open Settings and either paste a Brave API key or switch the search provider to DuckDuckGo."], page="settings", button="Open Settings"))
    if not ok:
        return _item("search", "optional", "Web search", False, problem="The search library isn't installed. Run the installer again to repair.", fix=None)
    return _item("search", "optional", "Web search", True, "Brave" if r.get("provider") == "brave" else "DuckDuckGo")


def check_remotion(cfg):
    if setup_steps.remotion_ready():
        on = (cfg.get("render") or {}).get("engine") == "remotion"
        return _item("remotion", "optional", "Animated edits (Remotion)", True, "installed" + ("" if on else " · switch it on in Settings → Video engine"))
    return _item("remotion", "optional", "Animated edits (Remotion)", False,
                 problem="Optional. Makes animated hooks and word-by-word pop-in captions. Needs Node.js, Remotion and a browser (about 600 MB). "
                         "Free for individuals and teams up to 3 people; larger companies need a license (remotion.dev/license). "
                         "The built-in ffmpeg edits keep working without it.",
                 fix=_auto("remotion", "Download Node.js, Remotion and its browser", 600))


def check_update(cfg):
    rel = latest_release() if _rel["data"] is not None else None
    if _rel["data"] is None:
        _refresh_release_async()
    cur = current_version()
    if rel and _ver(rel["version"]) > _ver(cur) and WINDOWS and rel.get("installer_url"):
        return _item("update", "optional", "App version", False, problem=f"A newer version is available: {rel['tag']} (you have v{cur}).",
                     fix=_auto("update", f"Update to {rel['tag']} and restart (your data is kept)", 30))
    return _item("update", "optional", "App version", True, f"v{cur}" + (" · up to date" if rel else ""))


CHECKS = [check_ollama, check_model, check_ffmpeg, check_webview2, check_whisper, check_adb, check_phone, check_edits,
          check_tailscale, check_italy, check_fury, check_twitch, check_channels, check_streamers, check_search, check_remotion, check_update]


def checks(cfg: dict | None = None) -> list[dict]:
    cfg = cfg or config.load()
    out = []
    for fn in CHECKS:
        try:
            it = fn(cfg)
        except Exception as e:  # one broken check must not hide the others
            name = fn.__name__.replace("check_", "")
            it = _item(name, "optional", name, False, problem=f"Couldn't check this: {e.__class__.__name__}: {str(e)[:120]}")
        if it:
            out.append(it)
    out.sort(key=lambda i: GROUP_ORDER[i["group"]])
    return out


def _summarize(items: list[dict]) -> dict:
    bad = [i for i in items if not i["ok"]]
    return {"required_fail": sum(i["group"] == "required" for i in bad), "recommended_fail": sum(i["group"] == "recommended" for i in bad),
            "optional_fail": sum(i["group"] == "optional" for i in bad), "total_fail": len(bad),
            "first": bad[0]["label"] if bad else "", "at": time.time()}


_cache = {"items": [], "summary": {"pending": True, "total_fail": 0, "required_fail": 0, "recommended_fail": 0}, "at": 0.0}
_cache_lock = threading.Lock()


def refresh(force_phone: bool = False) -> list[dict]:
    if force_phone:
        _phone["at"] = 0
    items = checks()
    with _cache_lock:
        _cache.update(items=items, summary=_summarize(items), at=time.time())
    return items


def summary() -> dict:
    return _cache["summary"]


def start():
    """Background refresher: keeps the sidebar flag up to date without slowing the screens."""
    def loop():
        while True:
            try:
                refresh()
            except Exception:
                pass
            time.sleep(45)
    threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------------------------ typed values
def save_input(what: str, values: dict) -> dict:
    cfg = config.load()
    if what == "italy_box":
        addr = (values.get("address") or "").strip()
        if not re.fullmatch(r"socks5h?://[A-Za-z0-9.\-]+:\d{2,5}", addr):
            raise ValueError("That doesn't look like an address. It should look like socks5://100.101.102.103:1080")
        config.save_setting("network", "italy_box_proxy", addr)
        res = network.check(config.load())
        if res.get("ok"):
            return {"ok": True, "message": f"Connected: traffic leaves from {res.get('city') or res.get('country')}."}
        return {"ok": False, "message": (res.get("error") or "Couldn't reach it") + ". The address is saved; check that the Italy box laptop is on and both are logged in to the same Tailscale account."}
    if what == "twitch":
        cid, sec = (values.get("client_id") or "").strip(), (values.get("client_secret") or "").strip()
        if not (cid and sec):
            raise ValueError("Paste both the Client ID and the Client secret.")
        try:
            r = requests.post("https://id.twitch.tv/oauth2/token", params={"client_id": cid, "client_secret": sec, "grant_type": "client_credentials"}, timeout=10)
        except requests.RequestException:
            raise ValueError("Couldn't reach Twitch to test the keys. Check your internet connection and try again.")
        if r.status_code != 200:
            raise ValueError("Twitch rejected those keys. Check that the ID and secret are copied completely, with no spaces.")
        config.save_setting("twitch", "client_id", cid)
        config.save_setting("twitch", "client_secret", sec)
        cfg = config.load()
        try:  # the same search the crew does, so "saved" really means "it works"
            found = len(discover.live_streams(cfg))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "Twitch accepted the keys, but searching failed: " + discover.explain(e)}
        game = cfg["twitch"].get("game_name", "Grand Theft Auto VI")
        msg = f"Twitch works: {found} live {game} streams found."
        if not discover.listed_names(cfg):
            msg += " Next: add your streamers on the Find videos page."
        return {"ok": True, "message": msg}
    raise ValueError("unknown setup item")


# ------------------------------------------------------------------ fixes
def _fix_ollama(arg=None):
    setup_steps.step_ollama()


def _fix_webview2(arg=None):
    setup_steps.step_webview2()


def _fix_ffmpeg(arg=None):
    setup_steps.step_ffmpeg()


def _fix_adb(arg=None):
    setup_steps.step_adb()
    os.environ["PATH"] = str(setup_steps.TOOLS / "platform-tools") + os.pathsep + os.environ.get("PATH", "")


def _fix_whisper(arg=None):
    from faster_whisper.utils import download_model
    size = (config.load().get("whisper") or {}).get("model", "small")
    setup_steps.say(f"  Captions model (Whisper {size}): downloading")
    try:
        download_model(size)
    except Exception as e:
        raise StepFailed(f"Couldn't download the captions model: {str(e)[:160]}")
    setup_steps.say("  Captions model: ready")


def _fix_tailscale(arg=None):
    if not WINDOWS:
        raise StepFailed("Install Tailscale from tailscale.com/download.")
    if tailscale_installed():
        return setup_steps.say("  Tailscale: already installed")
    import ctypes
    script = config.ROOT / "installer" / "steps.py"
    setup_steps.say("  Windows will ask for permission to install Tailscale. Choose Yes.")
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'"{script}" admin', str(config.ROOT), 0)
    if rc <= 32:
        raise StepFailed("Windows didn't get permission (the prompt was refused). Press Try again and choose Yes, or install Tailscale yourself from tailscale.com.")
    end = time.time() + 300
    while time.time() < end:
        if tailscale_installed():
            setup_steps.say("  Tailscale: installed. Open it from the tray (bottom right) and log in with the same account as the Italy box.")
            return
        time.sleep(3)
    raise StepFailed("Tailscale didn't finish installing within 5 minutes. Press Try again, or install it yourself from tailscale.com.")


def _fix_remotion(arg=None):
    setup_steps.step_node()
    setup_steps.step_remotion()


def _fix_model(arg=None):
    name = arg or config.load()["team"]["model"]
    if not winenv.ensure_ollama(wait=40):
        raise StepFailed("Ollama isn't running. Fix 'AI engine' first, then try again.")
    setup_steps._pull(name)
    if arg:
        config.save_setting("team", "model", name)


def _fix_fury(arg=None):
    fury.install()


def _fix_update(arg=None):
    if not WINDOWS:
        raise StepFailed("Updating from the app only works on Windows. Get the newest version from the project's Releases page.")
    rel = latest_release(force=True)
    if not rel or not rel.get("installer_url"):
        raise StepFailed("Couldn't reach GitHub to find the newest version. Check your internet connection and try again.")
    dest = setup_steps.DL / "ClipperLocal-Setup.exe"
    setup_steps.download(rel["installer_url"], dest, f"ClipperLocal {rel['tag']}")
    if rel.get("sums_url"):
        sums = requests.get(rel["sums_url"], timeout=20, headers=setup_steps.UA).text
        want = next((ln.split()[0].lower() for ln in sums.splitlines() if "ClipperLocal-Setup.exe" in ln), None)
        h = hashlib.sha256()
        with open(dest, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if want and want != h.hexdigest():
            dest.unlink(missing_ok=True)
            raise StepFailed("The downloaded installer didn't match its checksum, so it was deleted. Try again; if it keeps failing, download it from the Releases page.")
    setup_steps.say("  Installing. The app closes now and reopens by itself when the update is done.")
    os.startfile(str(dest), arguments="/UPDATE")  # noqa: S606  (Windows only; the installer stops and restarts the app)


ACTIONS = {
    "webview2": ("App window (WebView2)", _fix_webview2), "ollama": ("AI engine (Ollama)", _fix_ollama),
    "ffmpeg": ("Video tools (ffmpeg)", _fix_ffmpeg), "adb": ("Phone tools (adb)", _fix_adb),
    "whisper": ("Captions model", _fix_whisper), "tailscale": ("Tailscale", _fix_tailscale), "fury": ("Fury browser", _fix_fury),
    "remotion": ("Animated edits (Remotion)", _fix_remotion), "model": ("AI model", _fix_model), "update": ("App update", _fix_update),
}
ORDER = list(ACTIONS)

JOB: dict = {"state": "idle", "items": [], "started": 0.0, "finished": 0.0}
_job_lock = threading.Lock()


def explain(e: Exception) -> str:
    if isinstance(e, StepFailed):
        msg = str(e)
        return msg if "Try again" in msg else f"{msg} Press Try again."
    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
        return "No internet connection, or the download site is blocked. Check your connection, then press Try again (downloads continue where they stopped)."
    if isinstance(e, PermissionError):
        return f"Windows blocked this ({e}). Close other programs using these files, then press Try again."
    return f"{e.__class__.__name__}: {str(e)[:200]}. Press Try again; if it keeps failing, run the installer again to repair."


def start_fix(wanted: list[dict]) -> dict:
    """wanted: [{"action": "ffmpeg"}, {"action": "model", "arg": "qwen3.5:9b"}]"""
    acts = []
    for w in wanted:
        if w.get("action") not in ACTIONS:
            raise ValueError(f"unknown fix '{w.get('action')}'")
        acts.append(w)
    if not acts:
        raise ValueError("nothing to fix")
    acts.sort(key=lambda w: ORDER.index(w["action"]))
    with _job_lock:
        if JOB["state"] == "running":
            raise RuntimeError("A fix is already running. Wait for it to finish.")
        JOB.update(state="running", started=time.time(), finished=0.0, items=[
            {"id": w["action"], "label": ACTIONS[w["action"]][0], "arg": w.get("arg"), "state": "pending", "pct": None, "message": "", "log": []}
            for w in acts])
    threading.Thread(target=_run_job, daemon=True).start()
    return JOB


def _run_job():
    try:
        for it in JOB["items"]:
            it["state"] = "running"

            def sink(msg, it=it):
                msg = msg.strip()
                if not msg:
                    return
                it["log"] = (it["log"] + [msg])[-6:]
                m = re.search(r"(\d{1,3})%", msg)
                if m:
                    it["pct"] = min(100, int(m.group(1)))
            setup_steps.SINK = sink
            try:
                ACTIONS[it["id"]][1](it.get("arg"))
                it["state"], it["pct"] = "done", 100
                it["message"] = it["log"][-1].strip() if it["log"] else "Done."
            except Exception as e:  # noqa: BLE001
                it["state"], it["message"] = "failed", explain(e)
                try:
                    setup_steps.say(f"PROBLEM ({it['id']}): {e.__class__.__name__}: {e}")
                except Exception:
                    pass
    finally:
        setup_steps.SINK = None
        JOB.update(state="done", finished=time.time())
        try:
            refresh(force_phone=True)
        except Exception:
            pass
