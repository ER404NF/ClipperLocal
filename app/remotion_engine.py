"""Optional edit engine: Remotion (React videos) for animated hooks, pop-in word captions and a progress bar.

ffmpeg stays the default and the fallback: if Remotion isn't installed, or a render fails, edit.render() uses ffmpeg, so a
broken Remotion never stops the crew. Turn it on in Settings (Video engine) after Setup check has installed it.

How a render works: the clip is cut out of the source with ffmpeg into remotion/public/<job>/source.mp4, the layout, hook,
captions and safe areas are written as props, and the Remotion CLI (portable Node.js in tools/node) renders the 'Clip'
composition from remotion/src to the output file.
Remotion is free for individuals and companies of up to 3 people; larger companies need a license (remotion.dev/license)."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import config

PROJECT = config.ROOT / "remotion"
NODE_DIR = config.ROOT / "tools" / "node"
WINDOWS = os.name == "nt"
FPS = 30
_lock = threading.Lock()  # Remotion already uses all CPU cores for one render; one at a time


def node_exe() -> str | None:
    own = NODE_DIR / ("node.exe" if WINDOWS else "bin/node")
    if own.exists():
        return str(own)
    return shutil.which("node")


def cli_js() -> Path | None:
    """The Remotion CLI entry point inside remotion/node_modules."""
    pkg = PROJECT / "node_modules" / "@remotion" / "cli"
    try:
        meta = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
        bin_ = meta.get("bin")
        rel = bin_ if isinstance(bin_, str) else (bin_ or {}).get("remotion")
        if rel and (pkg / rel).exists():
            return pkg / rel
    except Exception:
        pass
    return None


def ready() -> bool:
    return bool(node_exe() and cli_js() and (PROJECT / "src" / "Root.tsx").exists())


def _probe_size(path: Path) -> tuple[int, int]:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x",
                              str(path)], capture_output=True, text=True, timeout=30).stdout.strip()
        w, h = out.split("x")
        return int(w), int(h)
    except Exception:
        return 1920, 1080


def _chunks(words: list[dict], offset: float, length: float, max_words: int = 3) -> list[dict]:
    """Short punchy caption chunks (same grouping as the ffmpeg captions), with per-word times relative to the clip start."""
    groups, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words or w["word"].strip().endswith((".", "!", "?", ",")):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    out = []
    for i, g in enumerate(groups):
        ws = [{"start": round(max(0.0, x["start"] - offset), 3), "end": round(max(0.0, x["end"] - offset), 3), "text": x["word"].strip()} for x in g]
        start, end = ws[0]["start"], ws[-1]["end"]
        if i + 1 < len(groups):  # keep text up until the next chunk (no flicker)
            end = max(end, min(groups[i + 1][0]["start"] - offset, end + 0.6))
        if end > 0 and start < length:
            out.append({"start": start, "end": round(min(end, length), 3), "words": ws})
    return out


def build_props(cfg: dict, source_rel: str, src_size: tuple[int, int], start: float, end: float, hook: str, words: list[dict],
                credit: str, layout: str, platform: str | None, filler_rel: str = "") -> dict:
    from . import edit
    r = cfg.get("render") or {}
    length = end - start
    hook_top, cap_bottom = edit.SAFE.get(platform, edit.SAFE[None])
    if layout == "facecam":
        hook_top = max(hook_top, 680)
    if layout == "split":
        cap_bottom = 990
    fc = r.get("facecam") or {}
    return {"fps": FPS, "duration": round(length, 3), "src": source_rel, "srcW": src_size[0], "srcH": src_size[1], "layout": layout,
            "hook": (hook or "").strip(), "hookTop": hook_top, "capBottom": cap_bottom, "captions": bool(r.get("captions", True)),
            "chunks": _chunks(words, start, length), "footer": " | ".join(x for x in (credit, r.get("watermark", "")) if x),
            "filler": filler_rel, "facecam": {k: float(fc.get(k, d)) for k, d in (("x", 0), ("y", 0), ("w", .25), ("h", .28))}, "progress": True}


def _cache_bytes() -> int:
    """Frame cache for OffthreadVideo: a quarter of the RAM, between 512 MB and 3 GB (too small and Remotion fails with 'No frame found')."""
    try:
        from . import setup_steps
        ram_gb = setup_steps._hardware()[1]
    except Exception:
        ram_gb = 8.0
    return int(max(0.5, min(3.0, ram_gb / 4)) * 1024 ** 3)


def render(cfg: dict, source: Path, start: float, end: float, out_dir: Path, hook: str, words: list[dict], credit: str,
           layout: str, platform: str | None, out_name: str, filler: Path | None = None) -> Path:
    if not ready():
        raise RuntimeError("Remotion isn't installed (Setup check -> Remotion).")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / out_name
    job = f"job_{uuid.uuid4().hex[:10]}"
    jobdir = PROJECT / "public" / job
    jobdir.mkdir(parents=True, exist_ok=True)
    try:
        length = end - start
        trimmed = jobdir / "source.mp4"
        p = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(source.resolve()),
                            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "17", "-pix_fmt", "yuv420p", "-r", str(FPS),
                            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(trimmed)],
                           capture_output=True, text=True)
        if p.returncode != 0 or not trimmed.exists():
            raise RuntimeError(f"cutting the clip failed: {p.stderr[-400:]}")
        filler_rel = ""
        if filler and layout == "split":
            shutil.copy(filler, jobdir / "filler.mp4")
            filler_rel = f"{job}/filler.mp4"
        props = build_props(cfg, f"{job}/source.mp4", _probe_size(trimmed), start, end, hook, words, credit, layout, platform, filler_rel)
        props_file = jobdir / "props.json"
        props_file.write_text(json.dumps(props), encoding="utf-8")
        cmd = [node_exe(), str(cli_js()), "render", "src/index.ts", "Clip", str(out.resolve()), f"--props={props_file.resolve()}",
               f"--public-dir={(PROJECT / 'public').resolve()}", "--codec=h264", "--crf=20", "--log=error", "--overwrite", f"--offthreadvideo-cache-size-in-bytes={_cache_bytes()}"]
        env = {**os.environ, "PATH": str(Path(node_exe()).parent) + os.pathsep + os.environ.get("PATH", "")}
        with _lock:
            t0 = time.time()
            r = subprocess.run(cmd, cwd=PROJECT, env=env, capture_output=True, text=True, timeout=20 * 60)
        if r.returncode != 0 or not out.exists():
            msg = (r.stderr or r.stdout or "").strip()
            msg = msg if len(msg) < 1200 else msg[:600] + " ... " + msg[-500:]
            raise RuntimeError(f"Remotion render failed after {time.time() - t0:.0f}s: {msg}")
        return out
    finally:
        shutil.rmtree(jobdir, ignore_errors=True)
