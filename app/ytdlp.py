"""yt-dlp, the program that reads and downloads videos from Twitch, Kick and YouTube. No keys or accounts needed.

YouTube scrambles its video addresses with JavaScript, so yt-dlp needs a small JavaScript engine (deno, installed with the
app's other Python packages) to download from it. The sites change often: `update()` gets the newest yt-dlp."""
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_update_lock = threading.Lock()
_updated = {"at": 0.0}


@lru_cache(maxsize=1)
def js_engine() -> tuple[str, str] | None:
    """(name, path) of a JavaScript engine yt-dlp can use, or None."""
    exe = ".exe" if sys.platform == "win32" else ""
    beside = Path(sys.executable).parent / f"deno{exe}"  # where pip puts it; that folder isn't on PATH
    if beside.exists():
        return "deno", str(beside)
    for name in ("deno", "node"):
        if found := shutil.which(name):
            return name, found
    return None


def command(*args: str) -> list[str]:
    js = js_engine()
    return [sys.executable, "-m", "yt_dlp", "--ignore-config", *(["--js-runtimes", f"{js[0]}:{js[1]}"] if js else []), *args]


def _json(args: list[str], timeout: int) -> dict:
    try:
        p = subprocess.run(command("-J", "--no-warnings", "--socket-timeout", "15", *args), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("The site took too long to answer. Try again in a minute.")
    out = p.stdout.decode("utf-8", "replace").strip()
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if not data:
        raise RuntimeError(reason(p.stderr.decode("utf-8", "replace")))
    return data


def listing(url: str, n: int, timeout: int = 45) -> list[dict]:
    """The first n videos of a channel page (quick: no details of each video)."""
    return [e for e in _json(["--flat-playlist", "-I", f"1:{n}", url], timeout).get("entries") or [] if e]


def probe(url: str, timeout: int = 60) -> dict:
    """What a link is: title, channel, length, live or not, game. Works for live channels too."""
    d = _json(["--no-playlist", url], timeout)
    if d.get("_type") == "playlist":
        entries = [e for e in d.get("entries") or [] if e]
        if len(entries) != 1:
            raise RuntimeError("That link is a list of videos. Open one video and paste its link.")
        d = entries[0]
    return d


def probe_many(urls: list[str], timeout: int = 90) -> dict[str, dict]:
    """probe() for many links in one go (starting yt-dlp takes longer than reading a page). Unreadable ones are left out."""
    if not urls:
        return {}
    try:
        p = subprocess.run(command("-j", "--no-warnings", "--ignore-errors", "--no-playlist", "--socket-timeout", "15", *urls),
                           capture_output=True, timeout=timeout)
        out = p.stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout or b""
    found = {}
    for line in out.decode("utf-8", "replace").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        found[d.get("original_url") or d.get("webpage_url")] = d
    return found


_REASONS = (
    ("not currently live", "This channel isn't live right now."),
    ("is offline", "This channel isn't live right now."),
    ("will begin in", "This stream hasn't started yet."),
    ("premieres in", "This video hasn't been released yet."),
    ("subscriber", "Only the channel's paying subscribers can watch this video."),
    ("members-only", "Only the channel's members can watch this video."),
    ("private video", "This video is private."),
    ("confirm your age", "This video is age-restricted, so it can't be downloaded without an account."),
    ("not a bot", "YouTube is asking this internet connection to prove it isn't a robot. That usually passes by itself: wait an "
                  "hour and press Retry. A VPN makes it more likely."),
    ("does not exist", "This video or channel doesn't exist (any more)."),
    ("video is unavailable", "This video isn't available (deleted, or blocked in this country)."),
    ("video unavailable", "This video isn't available (deleted, or blocked in this country)."),
    ("unable to download webpage", "Couldn't reach the site. Check the internet connection and press Retry."),
    ("getaddrinfo failed", "No internet connection. Check it and press Retry."),
    ("no space left", "The disk is full. Free some space and press Retry."),
    ("unsupported url", "This isn't a link to a video the app can read."),
)
# these can't be cured by a newer yt-dlp
_FINAL = tuple(words for words, _ in _REASONS if words not in ("unable to download webpage", "does not exist", "video is unavailable", "video unavailable"))


def reason(log: str) -> str:
    """yt-dlp's error in words the operator can act on (the original stays when we don't know it)."""
    low = log.lower().replace("’", "'")
    for words, text in _REASONS:
        if words in low:
            return text
    errors = [line for line in log.splitlines() if "ERROR" in line] or log.strip().splitlines()[-3:]
    text = re.sub(r"ERROR: |; please report this issue on.*|\(caused by.*", "", " ".join(errors)).strip()
    return text[-400:] or "The site gave no video and no reason."


def may_be_outdated(log: str) -> bool:
    """A failure a newer yt-dlp could cure, as opposed to a private video or an offline channel."""
    low = log.lower().replace("’", "'")
    return not any(words in low for words in _FINAL)


def update(min_hours: float = 12) -> bool:
    """Installs the newest yt-dlp. True when the version changed. Tried at most once per `min_hours`."""
    with _update_lock:
        if time.time() - _updated["at"] < min_hours * 3600:
            return False
        _updated["at"] = time.time()
        before = version()
        uv = ROOT / "tools" / "uv.exe"
        found = str(uv) if uv.exists() else shutil.which("uv")
        pip = [found, "pip", "install", "--python", sys.executable] if found else [sys.executable, "-m", "pip", "install"]
        try:
            subprocess.run([*pip, "--upgrade", "yt-dlp[default,curl-cffi,deno]"], capture_output=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired):
            return False
        js_engine.cache_clear()
        return version() != before


def version() -> str:
    try:
        p = subprocess.run([sys.executable, "-m", "yt_dlp", "--version"], capture_output=True, text=True, timeout=60)
        return p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""
