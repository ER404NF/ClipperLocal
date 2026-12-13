"""The crew's hands in the account tabs.

Windows desktop app: every account tab is a WebView2 inside the app's Browser window, started with its own
profile, the Italy box proxy and a private DevTools port on 127.0.0.1. The engine attaches to that port with
Playwright, so the crew works in the SAME signed-in tab the operator sees.
Elsewhere (Mac/Linux or app closed): a separate Chromium window per account, same profile idea, same proxy."""
import base64
import json
import os
import random
import shutil
import sys
import threading
import time
from pathlib import Path

import re

from . import agent_browser, channels, config, db, fury, network, pipeline, playbooks, postlinks, stop, uiagent

TAB_BASE_PORT = 9301
# Stops WebRTC from revealing the real (Turkish) IP around the proxy: only proxied traffic is allowed.
WEBRTC_ARGS = ("--force-webrtc-ip-handling-policy=disable_non_proxied_udp",)
_locks: dict[str, threading.Lock] = {}
_stop: set[str] = set()          # tabs the operator took over
PAUSED = threading.Event()       # global "Pause everything"
APP_COMMANDS: list[dict] = []    # read by the desktop app (it polls /api/app/commands)

SNAPSHOT_JS = r"""
() => {
  const sel = 'a,button,input,textarea,select,[role=button],[role=tab],[role=menuitem],[role=option],[role=checkbox],' +
              '[role=switch],[role=radio],[role=textbox],[role=combobox],[contenteditable=true],[contenteditable=""]';
  const out = []; let n = 0;
  document.querySelectorAll('[data-cl-id]').forEach(e => e.removeAttribute('data-cl-id'));
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    const isFile = el.tagName === 'INPUT' && el.type === 'file';
    const visible = r.width > 2 && r.height > 2 && st.visibility !== 'hidden' && st.display !== 'none' &&
                    r.bottom > 0 && r.top < innerHeight * 1.5;
    if (!visible && !isFile) continue;
    n += 1; el.setAttribute('data-cl-id', String(n));
    const label = (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') ||
                   (el.labels && el.labels[0] && el.labels[0].innerText) || el.innerText || el.value || '').trim().replace(/\s+/g, ' ');
    out.push({id: n, tag: el.tagName.toLowerCase(), kind: isFile ? 'file-input' : (el.getAttribute('role') || el.tagName.toLowerCase()),
              label: label.slice(0, 90), type: el.type || '', value: (el.type === 'password') ? '' : String(el.value || '').slice(0, 40),
              state: [el.disabled ? 'disabled' : '', el.checked ? 'checked' : '', el.getAttribute('aria-checked') === 'true' ? 'on' : '',
                      el.getAttribute('aria-selected') === 'true' ? 'selected' : ''].filter(Boolean).join(',')});
    if (n >= 200) break;
  }
  return {url: location.href, title: document.title, elements: out, text: (document.body ? document.body.innerText : '').slice(0, 4000)};
}
"""

DROP_JS = r"""
async ([id, name, b64]) => {
  const el = document.querySelector(`[data-cl-id="${id}"]`) || document.body;
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  const file = new File([bytes], name, {type: 'video/mp4'});
  const dt = new DataTransfer(); dt.items.add(file);
  for (const t of ['dragenter', 'dragover', 'drop']) {
    el.dispatchEvent(new DragEvent(t, {bubbles: true, cancelable: true, dataTransfer: dt}));
  }
  return true;
}
"""


# ------------------------------------------------------------------ tabs registry (shared with the desktop app)
def tabs() -> list[dict]:
    cfg = config.load()
    proxy = network.proxy_url(cfg)
    out = []
    for ch in sorted(channels.all_channels(cfg), key=lambda c: c["key"]):
        out.append({"key": ch["key"], "platform": ch["platform"], "name": ch["name"], "home_url": ch["home_url"],
                    "upload_url": ch["upload_url"], "cdp_port": db.tab_port(ch["key"], TAB_BASE_PORT),
                    "proxy": proxy if ch.get("proxy", "italy") == "italy" else (ch.get("proxy") if ch.get("proxy") not in ("", "direct") else ""),
                    "profile": str(config.DATA / "profiles" / ch["key"].replace(":", "_"))})
    # the Agent's own research browser: its own profile, no account, direct connection (not the Italy box)
    out.append({"key": agent_browser.AGENT_TAB, "platform": "web", "name": "research", "home_url": "https://whop.com/",
                "upload_url": "https://whop.com/", "cdp_port": TAB_BASE_PORT - 1, "proxy": "", "agent": "Agent",
                "profile": str(config.DATA / "profiles" / "agent_research")})
    return out


def tab(key: str) -> dict:
    for t in tabs():
        if t["key"] == key:
            return t
    raise ValueError(f"No account tab called {key}. Known: {[t['key'] for t in tabs()]}")


def clip_file(clip_id: int, version: str | None = None) -> str:
    c = db.one("SELECT * FROM clips WHERE id=?", (clip_id,))
    if not c or not c["render_path"]:
        raise ValueError(f"clip {clip_id} isn't rendered")
    variants = json.loads(c["variants"] or "{}")
    src = variants.get(version or "", c["render_path"])
    dst = config.EXPORT_DIR / f"{clip_id:04d}_{version or 'main'}.mp4"
    if not dst.exists() or dst.stat().st_mtime < Path(src).stat().st_mtime:
        shutil.copy(src, dst)
    return str(dst)


def _chrome_path() -> str | None:
    for p in [os.environ.get("CLIPPERLOCAL_CHROME", ""), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium"]:
        if p and Path(p).exists():
            return p
    return None


def _cdp_up(port: int) -> bool:
    import socket
    s = socket.socket()
    s.settimeout(0.4)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


class Session:
    """Context manager giving a Playwright page for one account tab."""

    def __init__(self, key: str, headless: bool = False):
        self.t = tab(key)
        self.headless = headless
        self.pw = self.browser = self.ctx = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        try:
            return self._open()
        except BaseException:
            self.pw.stop()
            raise

    def _open(self):
        t = self.t
        cfg = config.load()
        profile = fury.assigned(t["key"], cfg)
        if profile:   # this account lives in a Fury profile: never fall back to another browser
            self.browser = self.pw.chromium.connect_over_cdp(fury.endpoint(profile))
            self.ctx = self.browser.contexts[0]
            self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
            self.page.bring_to_front()
            return self
        if t["platform"] != "web" and fury.installed():
            raise RuntimeError(f"{t['key']} has no Fury profile yet. Open the Browser page and choose one for it.")
        mode = (config.load().get("browser") or {}).get("mode", "auto")
        if mode in ("auto", "app") and sys.platform == "win32":
            if not _cdp_up(t["cdp_port"]):
                APP_COMMANDS.append({"cmd": "open_browser", "tab": t["key"]})
                for _ in range(40):
                    time.sleep(0.5)
                    if _cdp_up(t["cdp_port"]):
                        break
            if _cdp_up(t["cdp_port"]):
                self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{t['cdp_port']}")
                self.ctx = self.browser.contexts[0]
                self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
                self.page.bring_to_front()
                return self
            if mode == "app":
                raise RuntimeError("The app's Browser window isn't open. Open ClipperLocal and try again.")
        # standalone window, own profile folder
        kw = {"headless": self.headless, "viewport": {"width": 1280, "height": 860}}
        exe = _chrome_path()
        if exe:
            kw["executable_path"] = exe
        if t["proxy"]:
            kw["proxy"] = {"server": t["proxy"]}
        kw["args"] = list(WEBRTC_ARGS)
        if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0:
            kw["args"].append("--no-sandbox")
        self.ctx = self.pw.chromium.launch_persistent_context(t["profile"] + "_standalone", **kw)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        return self

    def __exit__(self, *exc):
        try:
            if self.browser is None and self.ctx is not None:
                self.ctx.close()          # standalone: close our own window
        finally:
            if self.pw:
                self.pw.stop()            # attached (app) tabs stay open; we only disconnect


def _shot(page, key: str):
    try:
        page.screenshot(path=str(config.DATA / "shots" / f"tab_{key.replace(':', '_')}.jpg"), type="jpeg", quality=55)
    except Exception:
        pass


RISKY_CLICK = re.compile(r"\b(apply|join|buy|purchase|checkout|check out|pay|subscribe|sign ?up|register|accept|agree|submit|"
                         r"confirm|donate|upgrade|start (a )?(free )?trial|add to cart|delete|remove|unfollow|follow|send|post|"
                         r"log ?in|sign ?in|continue with)\b", re.I)


FINAL_BUTTON = re.compile(r"^\s*(post|share|publish|schedule|upload now)\s*$", re.I)   # the button that really publishes


def _label_of(snap: dict, eid) -> str:
    for e in snap.get("elements", []):
        if str(e.get("id")) == str(eid):
            return e.get("label", "")
    return ""


def _finish(page, key: str, t: dict, result: str, steps: int, who: str, goal: str) -> dict:
    """End of a task: keep a screenshot as proof and try to read the post's link."""
    proof, link = "", ""
    try:
        d = config.DATA / "proofs"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{key.replace(':', '_')}_{int(time.time())}.jpg"
        page.screenshot(path=str(f), type="jpeg", quality=60)
        proof = str(f)
    except Exception:
        pass
    try:
        hrefs = page.evaluate("() => [...document.querySelectorAll('a[href]')].map(a => a.href).slice(0, 300)")
    except Exception:
        hrefs = []
    link = postlinks.find_link(t["platform"], page.url, result) or postlinks.find_link_in_list(t["platform"], hrefs)
    return {"ok": True, "result": result, "steps": steps, "proof": proof, "link": link}


_exit_cache: dict[str, tuple[str, float]] = {}
EXIT_SERVICES = (("https://ipinfo.io/json", "country"), ("https://api.country.is/", "country"))


def tab_exit_country(ctx, key: str, fresh: bool = False, fallback_page=None) -> str:
    """The country this tab's own network connection exits from (asked from inside the tab, through its proxy). '' = couldn't tell."""
    hit = _exit_cache.get(key)
    if hit and not fresh and time.time() - hit[1] < 300:
        return hit[0]
    country = ""
    own = True
    try:
        page = ctx.new_page()
        page.goto("about:blank")
    except Exception:   # some embedded browsers don't allow a second page: ask from the tab's current page instead
        page, own = fallback_page, False
    if page is None:
        return ""
    try:
        for url, field in EXIT_SERVICES:
            try:
                j = page.evaluate("async (u) => { const r = await fetch(u, {cache: 'no-store'}); return await r.json(); }", url)
                country = str((j or {}).get(field) or "").upper()
            except Exception:
                country = ""
            if country:
                break
    finally:
        if own:
            try:
                page.close()
            except Exception:
                pass
    if country:
        _exit_cache[key] = (country, time.time())
    return country


def exit_guard(ctx, key: str, t: dict, expect: str, page=None) -> str:
    """'' when this tab may work. Otherwise why not: a tab that should go through the Italy box but exits from somewhere else
    (a proxy changed after the tab was opened, a dead proxy, a leak) must never post."""
    if not t.get("proxy"):
        return ""   # the operator chose a direct connection for this account
    got = tab_exit_country(ctx, key, fallback_page=page)
    if not got:
        return (f"Couldn't confirm which country {key}'s tab connects from. Check the Italy box and the internet, "
                "then try again (or turn off 'Check each tab's country' in Settings if this keeps happening). Nothing was posted.")
    if got != (expect or "IT").upper():
        return (f"{key}'s tab connects from {got}, not {(expect or 'IT').upper()}. Close and reopen ClipperLocal so the tab picks up "
                "its proxy, and check that the Italy box is on. Nothing was posted.")
    return ""


def research_blocked(action: str, label: str, tag: str = "", typ: str = "") -> str:
    """Why the Agent's research browser may not do this action ('' = allowed). It reads; it never applies, buys or logs in."""
    label = label or ""
    if action == "click" and RISKY_CLICK.search(label):
        return f"'{label[:40]}' would apply, buy, log in or send something. Tell the operator to do that step."
    if action == "type" and not (typ == "search" or re.search(r"search|find|filter", label, re.I)):
        return "only search boxes may be typed into"
    if action == "upload":
        return "the research browser doesn't upload files"
    return ""


def _domain_ok(platform: str, url: str) -> bool:
    from urllib.parse import urlparse
    if platform == "web":
        return agent_browser.host_ok(url)
    host = urlparse(url).hostname or ""
    return any(host == d or host.endswith("." + d) for d in playbooks.ALLOWED_DOMAINS.get(platform, []))


def run_task(key: str, goal: str, files: list[str] | None = None, who: str = "Clipper A", hints: str = "",
             start_url: str | None = None, max_steps: int = 30, headless: bool = False, research: bool = False,
             dry_run: bool = False) -> dict:
    """Agent loop in one account tab. Returns {ok, result | error | question, steps}."""
    files = files or []
    t = tab(key)
    if t["proxy"]:
        ok, why = network.safe_to_post()
        if not ok:
            return {"ok": False, "error": f"Stopped: {why}. The tabs only work through the Italy box."}
    lock = _locks.setdefault(key, threading.Lock())
    if not lock.acquire(timeout=5):
        return {"ok": False, "error": f"{key} is busy with another task"}
    place = f"tab:{key}"
    _stop.discard(key)
    db.log(place, who, goal, "Started", "now")
    history, scrolls, ups = [], 0, 0
    try:
        with Session(key, headless=headless) as s:
            page = s.page
            net = config.load().get("network") or {}
            bad = exit_guard(s.ctx, key, t, net.get("expect_country", "IT"), page) if net.get("verify_tab_exit", True) else ""
            if bad:
                db.log(place, who, goal, bad, "failed")
                return {"ok": False, "error": bad}
            if start_url:
                page.goto(start_url, wait_until="domcontentloaded", timeout=45000)
            for step in range(max_steps):
                if stop.requested():
                    db.log(place, who, goal, "Stopped by you", "paused")
                    raise stop.Stopped()
                if PAUSED.is_set() or key in _stop:
                    db.log(place, who, goal, "Paused by you", "paused")
                    return {"ok": False, "error": "paused by the operator", "steps": step}
                time.sleep(random.uniform(0.7, 1.8))  # human pace
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
                snap = page.evaluate(SNAPSHOT_JS)
                _shot(page, key)
                shot = None
                if (config.load().get("browser") or {}).get("use_vision"):
                    shot = base64.b64encode(page.screenshot(type="jpeg", quality=50)).decode()
                place_txt = f"the research browser (url {snap['url']})" if research else f"the {t['platform']} account tab '{key}' (url {snap['url']})"
                act = uiagent.decide(who, place_txt, goal, hints, snap["elements"], snap["text"], history, files, shot, research=research)
                a = act.get("action")
                desc = f"{a} {act.get('id', '')} {act.get('text', '') or act.get('key', '') or act.get('url', '')}".strip()
                el = page.locator(f'[data-cl-id="{act.get("id")}"]').first
                if research:
                    info = next((e for e in snap["elements"] if str(e["id"]) == str(act.get("id"))), {})
                    why = research_blocked(a, info.get("label", ""), info.get("tag", ""), info.get("type", ""))
                    if why:
                        history.append(f"REFUSED {a} {act.get('id', '')}: {why}")
                        continue
                try:
                    if dry_run and a == "click" and FINAL_BUTTON.match(_label_of(snap, act.get("id"))):
                        label = _label_of(snap, act.get("id")).strip()
                        res = _finish(page, key, t, f"Dry run: everything is filled in. Stopped before pressing '{label}'.", step + 1, who, goal)
                        res["dry_run"] = True
                        db.log(place, who, goal, f"Dry run: stopped before '{label}'", "done")
                        return res
                    if a == "done":
                        db.log(place, who, goal, act.get("result", "Done"), "done")
                        if research:
                            return {"ok": True, "result": act.get("result", ""), "steps": step + 1}
                        return _finish(page, key, t, act.get("result", ""), step + 1, who, goal)
                    if a == "fail":
                        db.log(place, who, goal, act.get("result", "Failed"), "failed")
                        return {"ok": False, "error": act.get("result", "couldn't finish"), "steps": step + 1}
                    if a == "ask":
                        db.log(place, who, goal, "Needs you: " + act.get("result", ""), "waiting")
                        return {"ok": False, "needs_human": act.get("result", ""), "steps": step + 1}
                    if a == "click":
                        el.click(timeout=8000)
                    elif a == "type":
                        tag = (el.evaluate("e => e.tagName") or "").lower()
                        if tag in ("input", "textarea"):
                            el.fill(act.get("text", ""), timeout=8000)
                        else:  # rich editors (TikTok/Instagram captions)
                            el.click(timeout=8000)
                            page.keyboard.press("Control+A")
                            page.keyboard.type(act.get("text", ""), delay=15)
                    elif a == "upload":
                        path = files[int(act.get("file") or 0)]
                        is_input = el.count() and el.evaluate("e => e.tagName === 'INPUT' && e.type === 'file'")
                        target = el if is_input else page.locator("input[type=file]").first
                        if target.count():
                            target.set_input_files(path, timeout=20000)
                        else:  # no file input: drop the file onto the area like a drag from the desktop
                            data = base64.b64encode(Path(path).read_bytes()).decode()
                            page.evaluate(DROP_JS, [act.get("id"), Path(path).name, data])
                        desc = f"Dropped {Path(path).name}"
                    elif a == "press":
                        page.keyboard.press(act.get("key") or "Enter")
                    elif a == "scroll":
                        up = str(act.get("direction", "")).lower() == "up"
                        if up:                       # going back up is allowed as far as it has gone down
                            ups += 1
                            refuse = ups > scrolls
                        else:
                            scrolls += 1
                            refuse = scrolls > 10
                        if refuse:
                            history.append("scroll refused: stop scrolling, act on what you see or ask")
                            continue
                        page.mouse.wheel(0, -650 if up else 650)
                    elif a == "wait":
                        time.sleep(4)
                    elif a == "goto":
                        url = act.get("url", "")
                        if not _domain_ok(t["platform"], url):
                            history.append(f"goto {url} refused: stay on {t['platform']}")
                            continue
                        page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    else:
                        history.append(f"unknown action {a}")
                        continue
                    history.append(f"OK: {desc} ({act.get('thought', '')[:80]})")
                    db.log(place, who, goal, desc, "done")
                except Exception as e:
                    history.append(f"FAILED: {desc}: {str(e)[:120]}")
                    db.log(place, who, goal, f"Couldn't {desc}", "retry")
            return {"ok": False, "error": "too many steps without finishing", "steps": max_steps}
    except Exception as e:
        db.log(place, who, goal, f"Error: {e}", "failed")
        return {"ok": False, "error": f"{e.__class__.__name__}: {e}"[:300]}
    finally:
        lock.release()


def post(key: str, clip_id: int, caption: str, title: str, when: str | None, who: str, dry_run: bool = False) -> dict:
    """Upload + post or schedule one clip in an account tab, following the platform playbook."""
    t = tab(key)
    version = {"tiktok": "tiktok", "instagram": "reels", "youtube": "shorts"}[t["platform"]]
    f = clip_file(clip_id, version)
    goal = (f"Post the video file as a new {t['platform']} post. Title: {title!r}. Caption: {caption!r}. "
            + (f"Schedule it for {when}." if when else "Post it now."))
    dry = dry_run or bool((config.load().get("autopilot") or {}).get("dry_run"))
    if dry:
        goal += " DRY RUN: do everything except pressing the final Post/Share/Publish/Schedule button, then say it is ready."
    return run_task(key, goal, [f], who=who, hints=playbooks.tab_hint(t["platform"], "post"), start_url=t["upload_url"], dry_run=dry)


def take_over(key: str):
    _stop.add(key)
    APP_COMMANDS.append({"cmd": "open_browser", "tab": key})


def activity(key: str, limit: int = 20) -> list[dict]:
    return db.rows("SELECT * FROM activity WHERE place=? ORDER BY id DESC LIMIT ?", (f"tab:{key}", limit))
