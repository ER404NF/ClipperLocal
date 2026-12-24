"""Makes the engine behave on Windows. Imported first (by config.py), so it runs before anything else.

- UTF-8 everywhere (Turkish/Italian text, emoji in captions) instead of the old Windows code page
- the tools the installer put in tools/ (ffmpeg, adb, ollama) are found without touching the system PATH
- ffmpeg/adb don't flash a black console window every time they run
- Ollama gets started if it isn't running yet"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
WINDOWS = os.name == "nt"

# --- UTF-8 -----------------------------------------------------------------------
os.environ.setdefault("PYTHONUTF8", "1")           # child Python processes (checks, previews)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# --- bundled tools on PATH ----------------------------------------------------------
_TOOL_DIRS = [TOOLS / "ffmpeg" / "bin", TOOLS / "platform-tools", TOOLS / "ollama", TOOLS]
if WINDOWS:
    _TOOL_DIRS.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama")
_extra = [str(d) for d in _TOOL_DIRS if d.is_dir()]
# Captions on an NVIDIA card need cublas64_12.dll. Nothing installs that, but Ollama brings its own copy. Last on the PATH, so
# a real CUDA install wins. Without it captions run on the processor, about 8 times slower.
_cuda = [str(d / "lib" / "ollama" / "cuda_v12") for d in _TOOL_DIRS if (d / "lib" / "ollama" / "cuda_v12" / "cublas64_12.dll").exists()]
if _extra or _cuda:
    os.environ["PATH"] = os.pathsep.join([*_extra, os.environ.get("PATH", ""), *_cuda])

# --- no console windows for child processes ------------------------------------------
if WINDOWS:
    _NO_WINDOW = 0x08000000
    _orig_init = subprocess.Popen.__init__

    def _quiet_init(self, *args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = _NO_WINDOW
        _orig_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _quiet_init


# --- Ollama -----------------------------------------------------------------------------
def ollama_exe() -> str | None:
    own = TOOLS / "ollama" / "ollama.exe"
    if own.exists():  # the installer's own copy wins (it replaces a broken system install)
        return str(own)
    found = shutil.which("ollama")
    if found:
        return found
    for p in (own,
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"):
        if p.exists():
            return str(p)
    return None


def _ollama_up(url: str) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def vram_gb() -> float:
    """Memory of the biggest NVIDIA graphics card (0 = none)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15).stdout
        return max(float(x) for x in out.split()) / 1024 if out.strip() else 0.0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


def ollama_settings(parallel: int = 0) -> dict[str, str]:
    """How Ollama should use the graphics card. A model that doesn't fit completely runs the rest on the processor and gets
    many times slower, so on cards under 12 GB the agents take turns (parallel 1) and the model's working memory is stored
    compactly. parallel = the operator's own choice; 0 = decide by the card."""
    return {"OLLAMA_NUM_PARALLEL": str(parallel or (2 if vram_gb() >= 11.5 else 1)),
            "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}


def save_ollama_settings(parallel: int = 0) -> bool:
    """Keeps them for this Windows user, so Ollama's own tray app uses them too. True when something changed (Ollama reads
    them when it starts)."""
    if not WINDOWS:
        return False
    import winreg
    changed = False
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        for name, value in ollama_settings(parallel).items():
            try:
                now = winreg.QueryValueEx(key, name)[0]
            except OSError:
                now = None
            if str(now) != value:
                subprocess.run(["setx", name, value], capture_output=True)
                changed = True
    return changed


def restart_ollama(parallel: int = 0) -> bool:
    """Stops the Ollama on its usual port (another Ollama on another port is left alone) and starts it with the settings above."""
    subprocess.run(["taskkill", "/F", "/IM", "ollama app.exe"], capture_output=True)  # the tray app would start it again by itself
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, errors="replace").stdout
    for line in out.splitlines():
        part = line.split()
        if len(part) >= 5 and part[1].endswith(":11434") and part[2].endswith(":0"):
            subprocess.run(["taskkill", "/T", "/F", "/PID", part[-1]], capture_output=True)
    time.sleep(1.5)
    return ensure_ollama(parallel=parallel)


def ensure_ollama(url: str = "http://127.0.0.1:11434", parallel: int = 0, wait: float = 25) -> bool:
    """Start `ollama serve` in the background if nothing answers. Returns True when Ollama is reachable."""
    if _ollama_up(url):
        return True
    exe = ollama_exe()
    if not exe:
        return False
    env = {**os.environ, **ollama_settings(parallel), "OLLAMA_HOST": "127.0.0.1:11434"}
    kw = {"creationflags": 0x08000000 | 0x00000200} if WINDOWS else {"start_new_session": True}  # no window, own group
    try:
        subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, **kw)
    except OSError:
        return False
    end = time.time() + wait
    while time.time() < end:
        if _ollama_up(url):
            return True
        time.sleep(0.5)
    return False
