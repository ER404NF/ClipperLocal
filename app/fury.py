"""Fury (the anti-detect browser) as the crew's browser.

Fury runs on this PC and has a local control port (off until you switch it on: Fury > Settings > Data > Local API).
Through it ClipperLocal lists the profiles, opens one and drives it like any other browser. Profiles shared from a
Fury team server (hosted on the Mac) appear in the same list once you are signed in to Fury on this PC.

An account is tied to a profile by choosing it on the Browser page, or automatically when the profile is named exactly
like the account (tiktok:main). A tied account only ever opens in its Fury profile: there is no fallback to another
browser, because that would show the site a different fingerprint and a different IP address."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import requests

from . import config, setup_steps

DEFAULT_PORT = 35000
RELEASES = "https://github.com/furyteamtop/fury-antidetect-browser/releases/download"
# A fixed version with its published checksums, so an install can't silently pick up a different file.
# Fury has its own "Update" button for newer versions.
VERSION = "0.9.3"
APP_FILE = (f"fury-{VERSION}-windows-x64-setup.exe", "c60f8c6876bc6cde7f8e8db7815d12b76e2585987584a1cc8db97b8c208306f8")
CORE_FILE = (f"fury-core-{VERSION}-windows-x64.tar.xz", "6b0d7733d94358eddc09e12b4598eed8007ddbdc120455676cd8a719d749280d")

_endpoints: dict[str, str] = {}   # profiles this run opened -> their control address


class FuryError(RuntimeError):
    pass


def home() -> Path:
    if os.environ.get("FURY_HOME"):
        return Path(os.environ["FURY_HOME"])
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Fury"
    return Path.home() / "Library" / "Application Support" / "Fury"


def app_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Fury"


def installed() -> bool:
    return (app_dir() / "fury-agent.exe").exists()


def core_installed() -> bool:
    return any(home().glob("core*"))


def open_app():
    exe = app_dir() / "fury-desktop.exe"
    if not exe.exists():
        raise FuryError("Fury isn't installed on this PC. Open Setup check and press Fix next to Fury browser.")
    os.startfile(str(exe))  # noqa: S606  (Windows only)


def _port(cfg) -> int:
    return int((cfg.get("fury") or {}).get("port") or DEFAULT_PORT)


def _call(method: str, path: str, body: dict | None = None, cfg=None):
    cfg = cfg or config.load()
    try:
        token = (home() / "api-token").read_text(encoding="utf-8").strip()
    except OSError:
        raise FuryError("Fury's control port has never been switched on. Open Fury, then Settings > Data > Local API > Turn on.")
    try:
        r = requests.request(method, f"http://127.0.0.1:{_port(cfg)}/v1{path}", json=body,
                             headers={"Authorization": f"Bearer {token}"}, timeout=(2, 120))
        j = r.json()
    except (requests.ConnectionError, requests.ConnectTimeout):
        raise FuryError("Fury isn't answering. Open Fury and check that Settings > Data > Local API is on.")
    except (requests.RequestException, ValueError) as e:
        raise FuryError(f"Fury didn't answer properly: {e.__class__.__name__}")
    if r.status_code >= 400 or j.get("ok") is False:
        raise FuryError(f"Fury said: {j.get('message') or j.get('error') or r.status_code}")
    return j.get("data")


def assignments(cfg=None) -> dict[str, str]:
    cfg = cfg or config.load()
    return {k: v for k, v in ((cfg.get("fury") or {}).get("profiles") or {}).items() if v}


def assigned(key: str, cfg=None) -> str:
    return assignments(cfg).get(key, "")


def assign(key: str, profile_id: str):
    cur = assignments()
    cur[key] = profile_id or ""
    config.save_setting("fury", "profiles", cur)


def overview(keys: list[str], cfg=None) -> dict:
    """What the Browser page and the Agent see: Fury's state, its profiles and which account uses which."""
    cfg = cfg or config.load()
    out = {"installed": installed(), "core": core_installed(), "connected": False, "problem": "", "profiles": [],
           "assigned": assignments(cfg)}
    try:
        rows = _call("GET", "/profiles", cfg=cfg) or []
    except FuryError as e:
        out["problem"] = str(e)
        return out
    out["connected"] = True
    out["profiles"] = [{"id": str(p.get("id", "")), "name": str(p.get("name") or p.get("id")), "team": p.get("origin") == "team",
                        "running": bool(p.get("running")), "in_use_on": str(p.get("in_use_on") or ""),
                        "proxy": bool(p.get("proxy")) if p.get("origin") != "team" else None} for p in rows]
    stored = (cfg.get("fury") or {}).get("profiles") or {}
    for key in keys:
        if key in stored:   # chosen (or deliberately cleared) before
            continue
        match = [p for p in out["profiles"] if p["name"].strip().lower() == key.lower()]
        if len(match) == 1:
            assign(key, match[0]["id"])
            out["assigned"][key] = match[0]["id"]
    return out


def endpoint(profile_id: str) -> str:
    """The address to drive this profile with. Opens it if this run hasn't already."""
    ws = _endpoints.get(profile_id)
    if ws and _alive(ws):
        return ws
    data = _call("POST", "/profiles/start", {"id": profile_id, "cdp": True}) or {}
    ws = data.get("ws_endpoint")
    if not ws:
        raise FuryError("Fury opened the profile but gave no way to control it. Close that profile in Fury and try again.")
    _endpoints[profile_id] = ws
    return ws


def stop(profile_id: str):
    _endpoints.pop(profile_id, None)
    _call("POST", "/profiles/stop", {"id": profile_id})


def _alive(ws: str) -> bool:
    import socket
    from urllib.parse import urlparse
    u = urlparse(ws)
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex((u.hostname or "127.0.0.1", u.port or 0)) == 0


def _fetch(name: str, sha256: str, what: str) -> Path:
    dest = setup_steps.DL / name
    setup_steps.download(f"{RELEASES}/v{VERSION}/{name}", dest, what)
    h = hashlib.sha256()
    with open(dest, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != sha256:
        dest.unlink(missing_ok=True)
        raise setup_steps.StepFailed(f"The downloaded {what} didn't match its checksum, so it was deleted and not run.")
    return dest


def install():
    """Install Fury and its browser engine for the current user (Windows)."""
    if sys.platform != "win32":
        raise setup_steps.StepFailed("This installs the Windows version only. On a Mac, get Fury from its Releases page.")
    if not installed():
        exe = _fetch(*APP_FILE, "Fury browser")
        subprocess.run([str(exe), "/S"], check=False, timeout=600)
        if not installed():
            raise setup_steps.StepFailed("Fury's installer didn't finish. Windows or the antivirus may have blocked it (it isn't signed).")
    if not core_installed():
        core = _fetch(*CORE_FILE, "Fury browser engine")
        p = subprocess.run([str(app_dir() / "fury-agent.exe"), "install-core", str(core)], capture_output=True, text=True, timeout=900)
        if p.returncode or not core_installed():
            raise setup_steps.StepFailed("Fury's browser engine didn't install. Open Fury and press 'Download the browser' there. "
                                         + (p.stderr or "")[-200:])
    setup_steps.say("  Fury is installed. Open it once, sign in to your team, and turn on Settings > Data > Local API.")
