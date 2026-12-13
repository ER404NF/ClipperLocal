"""Downloads clips/VOD sections and records live streams with yt-dlp."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .stop import Stopped


def _ytdlp() -> list[str]:
    return [sys.executable, "-m", "yt_dlp"]


def _kill_tree(p: subprocess.Popen):
    """yt-dlp starts ffmpeg for live recordings: both have to go."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        os.killpg(p.pid, signal.SIGKILL)
    p.wait()


def _run(cmd: list[str], should_stop) -> subprocess.CompletedProcess:
    if should_stop is None:
        return subprocess.run(cmd, capture_output=True, text=True)
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as log:
        p = subprocess.Popen(cmd, stdout=log, stderr=log, start_new_session=os.name != "nt")
        while p.poll() is None:
            if should_stop():
                _kill_tree(p)
                raise Stopped()
            time.sleep(0.3)
        log.seek(0)
        return subprocess.CompletedProcess(cmd, p.returncode, "", log.read())


def fetch(url: str, kind: str, out_dir: Path, options: dict, should_stop=None) -> Path:
    """kind: clip | vod | live | file.
    options: vod -> start/end (seconds) ; live -> minutes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "source.mp4"
    if target.exists():
        return target

    if kind == "file":  # local file path (for testing or your own recordings)
        shutil.copy(url, target)
        return target

    cmd = _ytdlp() + [
        "-f", "best[height<=1080]/best",
        "--merge-output-format", "mp4",
        "-o", str(target),
        "--no-part", "--quiet", "--no-warnings",
    ]
    if kind == "vod" and (options.get("start") is not None or options.get("end") is not None):
        start = int(options.get("start") or 0)
        end = options.get("end")
        cmd += ["--download-sections", f"*{start}-{int(end) if end else 'inf'}"]
    if kind == "live":
        minutes = int(options.get("minutes") or 20)
        cmd += ["--downloader", "ffmpeg", "--downloader-args", f"ffmpeg:-t {minutes * 60}"]
    cmd.append(url)

    try:
        p = _run(cmd, should_stop)
    except Stopped:
        for partial in out_dir.glob("source*"):  # a half video must not be mistaken for a finished one on Retry
            partial.unlink(missing_ok=True)
        raise
    if not target.exists():
        # yt-dlp sometimes picks another extension
        found = sorted(out_dir.glob("source.*"))
        if found:
            found[0].rename(target)
        else:
            raise RuntimeError(f"Download failed: {(p.stderr or p.stdout)[-800:]}")
    # yt-dlp can exit "successfully" with an empty stub (for example when the recording tool couldn't read the stream)
    if target.stat().st_size < 50_000 or duration(target) <= 0:
        target.unlink(missing_ok=True)
        raise RuntimeError("The download produced an empty or unreadable video (the stream may be offline, private, or blocked). "
                           + ((p.stderr or p.stdout or "").strip()[-400:]))
    return target


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    ).stdout.strip()
    try:
        return float(out or 0)
    except ValueError:   # "N/A": a recording that was cut off before its index was written
        return 0.0


def video_size(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
        capture_output=True, text=True,
    ).stdout.strip()
    w, h = out.split("x")[:2]
    return int(w), int(h)
