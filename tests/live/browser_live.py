"""Live browser tests: real Chrome/Edge through Playwright against a local mock site (no internet, no real accounts).
Checks the research browser (scroll down/up, read, refuse risky clicks), private profiles per account, uploading a video,
practice mode, post-link and proof capture, and the exit-country guard through a real local proxy.
Not part of the normal test run (it opens a browser). Run it by hand:   python tests/live/browser_live.py
Needs: pip install playwright, Chrome or Edge, and ffmpeg."""
import http.server
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ["CLIPPERLOCAL_DATA"] = tempfile.mkdtemp(prefix="cl_live_")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
SP = Path(tempfile.mkdtemp(prefix="cl_live_media_"))

from app import agent_browser, brain, browser_ctl, channels, config, db, network, tools, uiagent  # noqa: E402

config.save_setting("browser", "mode", "standalone")   # don't wait for the desktop app's tabs
SEEN = {"uploads": [], "posts": [], "ip": "IT"}

LONG = "".join(f"<p>Section {i}. " + "Clipping campaigns pay creators for views of short clips. " * 8 + "</p>" for i in range(60))
PAGES = {
    "/research.html": f"""<html><title>Ninja Clips campaign</title><body><h1>Ninja Clips</h1>
<input type="search" placeholder="Search campaigns" aria-label="Search campaigns"><a href="/rules.html">Read the rules</a>
<button onclick="document.title='JOINED'">Join campaign</button>{LONG}<h2 id=end>Payout: $3.20 per 1,000 views</h2></body></html>""",
    "/rules.html": "<html><title>Rules</title><body><h1>Rules</h1><p>Post to TikTok. Credit the streamer. Paid weekly.</p></body></html>",
    "/upload.html": """<html><title>Upload</title><body><h1>Upload a video</h1>
<input id=f type=file aria-label="Select video"><textarea id=cap aria-label="Description"></textarea>
<button id=post onclick="doPost()">Post</button><div id=out></div>
<script>
document.getElementById('f').onchange = async (e) => { const f = e.target.files[0];
  await fetch('/uploaded?name=' + encodeURIComponent(f.name) + '&size=' + f.size, {method: 'POST'}); document.getElementById('out').innerText = 'Uploaded ' + f.name; };
async function doPost() { await fetch('/posted?cap=' + encodeURIComponent(document.getElementById('cap').value), {method: 'POST'});
  document.getElementById('out').innerHTML = 'Your video is live: <a href="https://www.tiktok.com/@testacct/video/7300000000000000001">View post</a>'; }
</script></body></html>""",
    "/setcookie.html": "<html><body><script>document.cookie='acct=ALPHA; path=/'; localStorage.setItem('acct','ALPHA');</script>cookie set</body></html>",
    "/whoami.html": "<html><body><div id=w></div><script>document.getElementById('w').innerText='cookie=['+document.cookie+'] storage=['+(localStorage.getItem('acct')||'')+']';</script></body></html>",
}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, ctype="text/html"):
        b = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/ip.json":
            return self._send(json.dumps({"country": SEEN["ip"]}), "application/json")
        self._send(PAGES.get(u.path, "<html>not found</html>"))

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/uploaded":
            SEEN["uploads"].append({"name": q["name"][0], "size": int(q["size"][0])})
        if u.path == "/posted":
            SEEN["posts"].append(q.get("cap", [""])[0])
        self._send("{}", "application/json")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "*")
        self.end_headers()


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 8899), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()

PROXY_HITS = []


class Proxy(http.server.BaseHTTPRequestHandler):
    """A tiny HTTP proxy standing in for the Italy box: it forwards the request and counts it."""
    def log_message(self, *a):
        pass

    def do_GET(self):
        import urllib.request
        PROXY_HITS.append(self.path)
        try:
            with urllib.request.urlopen(self.path, timeout=10) as r:
                body = r.read()
                self.send_response(200)
                self.send_header("Content-Type", r.headers.get("Content-Type", "text/html"))
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
        except Exception:
            self.send_response(502)
            self.end_headers()

    do_POST = do_GET


psrv = http.server.ThreadingHTTPServer(("127.0.0.1", 8898), Proxy)
threading.Thread(target=psrv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:8899"
results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def by_label(els, needle, kind=None):
    for e in els:
        if needle.lower() in (e.get("label") or "").lower() and (kind is None or e.get("kind") == kind or e.get("type") == kind):
            return e["id"]
    return None


def scripted(steps):
    """A stand-in for the AI: runs a list of (lambda elements -> action dict) one per call, recording what the browser showed."""
    it = iter(steps)
    log = {"histories": [], "texts": []}

    def decide(who, place, goal, hints, elements, text, history, files, screenshot_b64=None, research=False):
        log["histories"].append(list(history))
        log["texts"].append(text)
        return next(it)(elements, text)
    return decide, log


# ------------------------------------------------------------------ 1. the Agent's research browser
print("== research browser (read-only)")
seen_top = {}
steps = [lambda e, t: {"action": "click", "id": by_label(e, "Join campaign")},
         lambda e, t: {"action": "type", "id": by_label(e, "Search campaigns"), "text": "gta"},
         lambda e, t: {"action": "type", "id": by_label(e, "Read the rules") or 1, "text": "x"}]
steps += [lambda e, t: {"action": "scroll"}] * 12                       # down to the bottom; the 11th and 12th are refused
steps += [lambda e, t: (seen_top.update(top_visible=by_label(e, "Join campaign") is not None, end_visible=("$3.20" in " ".join(x.get("label", "") for x in e))) or {"action": "scroll", "direction": "up"})]
steps += [lambda e, t: {"action": "scroll", "direction": "up"}] * 9
steps += [lambda e, t: {"action": "click", "id": by_label(e, "Read the rules")},
          lambda e, t: {"action": "done", "result": "Rules read: " + t[:60]}]
decide, log = scripted(steps)
uiagent.decide = decide
res = browser_ctl.run_task(agent_browser.AGENT_TAB, "find the payout", who="Agent", start_url=BASE + "/research.html", max_steps=30, headless=True, research=True)
hist = " | ".join(log["histories"][-1])
check("research task finished", res.get("ok"), str(res)[:160])
check("scrolling down works and is limited", "scroll refused" in hist, "")
check("after scrolling down the top of the page is out of view", seen_top.get("top_visible") is False, str(seen_top))
check("scrolling up brings the top back (the link then works)", any("Paid weekly" in t for t in log["texts"]), "")
check("the Join button was refused", "REFUSED click" in hist and "Join campaign" in hist.replace("'", ""), "")
check("typing in a search box is allowed", any("OK: type" in h for h in log["histories"][-1]))
check("typing anywhere else is refused", "only search boxes" in hist)

print("== remembering what it found")
r, _ = tools.run("agent", "brain_write", {"title": "Ninja Clips payout", "body": "Payout: $3.20 per 1,000 views (research.html)"})
found = brain.search("payout per 1,000 views", 3)
check("the Agent can save to the brain and find it again", r.get("ok") and any(n["title"] == "Ninja Clips payout" for n in found))

# ------------------------------------------------------------------ 2. private profiles per account
print("== private profile per account")
channels.save("tiktok", "a", "browser", proxy="direct")
channels.save("tiktok", "b", "browser", proxy="direct")
ta, tb = browser_ctl.tab("tiktok:a"), browser_ctl.tab("tiktok:b")
check("every account has its own profile folder and port", ta["profile"] != tb["profile"] and ta["cdp_port"] != tb["cdp_port"], f"{Path(ta['profile']).name} / {Path(tb['profile']).name}")
d1, _ = scripted([lambda e, t: {"action": "done", "result": "set"}])
uiagent.decide = d1
browser_ctl.run_task("tiktok:a", "set cookie", who="Clipper A", start_url=BASE + "/setcookie.html", headless=True)


def whoami(key):
    d, lg = scripted([lambda e, t: {"action": "done", "result": t.strip()}])
    uiagent.decide = d
    return browser_ctl.run_task(key, "who", who="Clipper A", start_url=BASE + "/whoami.html", headless=True).get("result", "")


wa, wb = whoami("tiktok:a"), whoami("tiktok:b")
check("account A keeps its own login data", "ALPHA" in wa, wa)
check("account B can't see account A's login data", "ALPHA" not in wb, wb)

# ------------------------------------------------------------------ 3. upload + post on a mock upload page
print("== upload and post")
import subprocess
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30", "-t", "4", "-pix_fmt", "yuv420p", str(SP / "src.mp4")], check=True)
mp4 = str(SP / "src.mp4")
post_steps = lambda: [lambda e, t: {"action": "upload", "id": by_label(e, "Select video"), "file": 0},
                      lambda e, t: {"action": "type", "id": by_label(e, "Description"), "text": "Insane clip! Streamer: twitch.tv/ninja"},
                      lambda e, t: {"action": "click", "id": by_label(e, "Post")},
                      lambda e, t: {"action": "done", "result": "Your video is live"}]
d, _ = scripted(post_steps())
uiagent.decide = d
res = browser_ctl.run_task("tiktok:a", "post", [mp4], who="Clipper A", start_url=BASE + "/upload.html", headless=True)
check("the video file reached the upload page", bool(SEEN["uploads"]) and SEEN["uploads"][0]["name"] == "src.mp4" and SEEN["uploads"][0]["size"] > 1000, str(SEEN["uploads"]))
check("the caption was typed and Post was pressed", SEEN["posts"] == ["Insane clip! Streamer: twitch.tv/ninja"], str(SEEN["posts"]))
check("the post link was read from the page", res.get("link") == "https://www.tiktok.com/@testacct/video/7300000000000000001", str(res.get("link")))
check("a screenshot was kept as proof", bool(res.get("proof")) and Path(res["proof"]).exists(), str(res.get("proof")))

SEEN["uploads"].clear()
SEEN["posts"].clear()
d, _ = scripted(post_steps())
uiagent.decide = d
res = browser_ctl.run_task("tiktok:a", "post", [mp4], who="Clipper A", start_url=BASE + "/upload.html", headless=True, dry_run=True)
check("practice mode fills everything in", len(SEEN["uploads"]) == 1)
check("practice mode stops before Post", SEEN["posts"] == [] and res.get("dry_run") is True, str(res)[:140])

# ------------------------------------------------------------------ 4. the country guard in a real browser
print("== country guard (a mock 'ipinfo' stands in for the internet)")
channels.save("tiktok", "c", "browser", proxy="http://127.0.0.1:8898")   # a proxy is set, so the guard applies
browser_ctl.EXIT_SERVICES = ((BASE + "/ip.json", "country"),)
network.safe_to_post = lambda: (True, "ok")
d, _ = scripted([lambda e, t: {"action": "done", "result": "fine"}] * 2)
uiagent.decide = d
SEEN["ip"] = "TR"
browser_ctl._exit_cache.clear()
res = browser_ctl.run_task("tiktok:c", "post", who="Clipper A", start_url=BASE + "/upload.html", headless=True)
check("a tab that exits through Turkey is stopped", res.get("ok") is False and "TR, not IT" in res.get("error", ""), res.get("error", "")[:140])
SEEN["ip"] = "IT"
browser_ctl._exit_cache.clear()
res = browser_ctl.run_task("tiktok:c", "post", who="Clipper A", start_url=BASE + "/upload.html", headless=True)
check("a tab that exits through Italy may work", res.get("ok") is True, str(res)[:140])
check("the account's own proxy really carried its traffic", len(PROXY_HITS) > 0 and any("ip.json" in h for h in PROXY_HITS), f"{len(PROXY_HITS)} requests via the proxy")

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} passed" + (f"; FAILED: {bad}" if bad else ""))

sys.exit(1 if bad else 0)
