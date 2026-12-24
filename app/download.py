"""Downloads clips/VOD sections and records live streams with yt-dlp."""
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from . import ytdlp
from .stop import Stopped

# Up to 1080p. Twitch and Kick offer sound and picture together; YouTube keeps them apart above 360p, so those are joined.
# H.264 first: every player and the editor read it fast.
FORMAT = ("b[height<=1080][height>=720]/bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080]+ba/"
          "b[height<=1080]/bv*+ba/b")
SOUND = "ba[abr<=140]/ba/wa/w"


def _kill_tree(p: subprocess.Popen):
    """yt-dlp starts ffmpeg for live recordings: both have to go."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        os.killpg(p.pid, signal.SIGKILL)
    p.wait()


def _run(cmd: list[str], should_stop) -> subprocess.CompletedProcess:
    if should_stop is None:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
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

    # downloads under another name and is renamed when it's whole, so a half video (the app was closed, the power went)
    # can never be mistaken for a finished one
    part = out_dir / "downloading.mp4"
    log = ""
    for attempt in (1, 2):
        _clear(out_dir)
        try:
            p = _run(_command(url, kind, part, options), should_stop)
        except BaseException:
            _clear(out_dir)
            raise
        log = p.stderr or p.stdout or ""
        if not part.exists():  # yt-dlp sometimes picks another extension
            found = sorted(f for f in out_dir.glob("downloading.*") if f.suffix in (".mkv", ".webm", ".mov", ".ts", ".flv"))
            if found:
                found[0].rename(part)
        if part.exists() and (p.returncode == 0 or kind == "live"):  # a recording that ended early is still good
            break
        # the sites change often: a failed download is usually an old yt-dlp, so get the newest one and try once more
        if attempt == 2 or not ytdlp.may_be_outdated(log) or not ytdlp.update():
            _clear(out_dir)
            raise RuntimeError(f"Download failed: {ytdlp.reason(log)}")
    # yt-dlp can exit "successfully" with an empty stub (for example when the recording tool couldn't read the stream)
    if part.stat().st_size < 50_000 or duration(part) <= 0:
        _clear(out_dir)
        raise RuntimeError("The download produced an empty or unreadable video (the stream may be offline, private, or blocked). "
                           + log.strip()[-400:])
    part.replace(target)
    _clear(out_dir)
    return target


def _clear(out_dir: Path):
    for partial in out_dir.glob("downloading*"):
        partial.unlink(missing_ok=True)


def _command(url: str, kind: str, target: Path, options: dict) -> list[str]:
    cmd = ytdlp.command("-f", FORMAT, "--merge-output-format", "mp4", "-o", str(target), "--no-part", "--no-playlist",
                        "--quiet", "--no-warnings", "--no-progress", "--retries", "10", "--fragment-retries", "10",
                        "--socket-timeout", "30", "-N", "8")
    start, end = options.get("start"), options.get("end")
    if kind != "live" and (start or end is not None):
        cmd += ["--download-sections", f"*{int(start or 0)}-{int(end) if end else 'inf'}"]
    if kind == "live":
        minutes = max(1, int(options.get("minutes") or 20))
        cmd += ["--downloader", "ffmpeg", "--downloader-args", f"ffmpeg:-t {minutes * 60}"]
    return [*cmd, url]


def liveliest_part(url: str, folder: Path, length: float, should_stop=None, spans=None) -> tuple[float, float] | None:
    """Where the most is going on in a long stream: downloads only its sound and finds the stretch of `length` seconds with
    the most sudden loud moments (shouting, laughing, action). spans = [(start, end)] to look in, e.g. where the
    right game was on. None when the sound can't be had."""
    sound = folder / "sound"
    shutil.rmtree(sound, ignore_errors=True)
    sound.mkdir(parents=True)
    try:
        p = _run(ytdlp.command("-f", SOUND, "-o", str(sound / "a.%(ext)s"), "--no-part", "--no-playlist", "--quiet", "--no-warnings",
                               "--no-progress", "--retries", "10", "--socket-timeout", "30", "-N", "8", url), should_stop)
        files = [f for f in sound.iterdir() if f.stat().st_size > 50_000]
        if p.returncode or not files:
            return None
        return best_stretch(loudness_per_second(files[0]), length, spans)
    finally:
        shutil.rmtree(sound, ignore_errors=True)


def best_stretch(loud: np.ndarray, length: float, spans=None) -> tuple[float, float] | None:
    n, k = len(loud), int(length)
    if n < 60:
        return None
    if n <= k:
        return 0.0, float(n)
    # how far each second rises above the usual level around it: loud music for an hour doesn't count, a scream does
    around = np.convolve(np.pad(loud, 60, mode="edge"), np.ones(121) / 121, mode="valid")
    bursts = np.clip(loud - around - 3, 0, 15)
    if spans:
        inside = np.zeros(n, bool)
        for a, b in spans:
            inside[int(a):int(b)] = True
        if (bursts * inside).any():
            bursts = bursts * inside
    total = np.concatenate([[0.0], np.cumsum(bursts)])
    start = int(np.argmax(total[k:] - total[:-k]))
    return float(start), float(start + k)


def ad_screens(video: Path) -> list[tuple[float, float]]:
    """Where a recording shows Twitch's "Commercial break in progress" screen instead of the stream (everyone who starts
    watching gets one, so nearly every live recording begins with it). It's a blurry blue and purple cloud with no detail at all."""
    w, h, every = 160, 90, 2
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-skip_frame", "nokey", "-i", str(video), "-an",
                        "-vf", f"fps=1/{every},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    n = len(p.stdout) // (w * h * 3)
    frames = np.frombuffer(p.stdout[:n * w * h * 3], np.uint8).reshape(n, h, w, 3).astype(np.int16)
    spans: list[tuple[float, float]] = []
    for i, f in enumerate(frames):
        low = f[int(h * 0.62):]  # below the text
        colour = float((low.max(axis=2) - low.min(axis=2)).mean())
        detail = float(np.abs(np.diff(low, axis=1)).mean() + np.abs(np.diff(low, axis=0)).mean())
        blue = float((low[..., 2] >= low.max(axis=2) - 8).mean())
        if colour > 60 and detail < 5 and blue > 0.9:
            a, b = max(0.0, (i - 1) * every), (i + 1) * every + 1.0
            if spans and a <= spans[-1][1]:
                spans[-1] = (spans[-1][0], b)
            else:
                spans.append((a, b))
    return [(a, b) for a, b in spans if b - a >= 7]  # shorter = a flash or a loading screen


def loudness_per_second(media: Path) -> np.ndarray:
    """RMS loudness in dB for every second of sound (streamed, low memory)."""
    sr = 8000
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-i", str(media), "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    vals = []
    with p.stdout:
        while buf := p.stdout.read(sr * 2):
            a = np.frombuffer(buf[:len(buf) // 2 * 2], dtype=np.int16).astype(np.float32)
            vals.append(20 * np.log10(np.sqrt(np.mean(a * a) + 1e-9) + 1e-9))
    p.wait()
    return np.array(vals or [0.0])


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout.strip()
    try:
        return float(out or 0)
    except ValueError:   # "N/A": a recording that was cut off before its index was written
        return 0.0


def video_size(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout.strip()
    w, h = out.split()[0].split("x")[:2]  # recordings of live streams list the picture twice
    return int(w), int(h)
