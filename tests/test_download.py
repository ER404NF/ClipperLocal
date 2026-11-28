"""Downloads: an empty or unreadable result is an error with a reason, never a silent 'success'."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import download  # noqa: E402


def fake_ytdlp(write):
    def run(cmd, **k):
        out = Path(cmd[cmd.index("-o") + 1])
        write(out)
        return subprocess.CompletedProcess(cmd, 0, "", "ERROR: could not read the stream")
    return run


def test_an_empty_stub_is_reported_not_returned(monkeypatch, tmp_path):
    monkeypatch.setattr(download.subprocess, "run", fake_ytdlp(lambda out: out.write_bytes(b"x" * 262)))
    with pytest.raises(RuntimeError) as e:
        download.fetch("https://example.test/live", "live", tmp_path / "d", {"minutes": 1})
    assert "empty or unreadable" in str(e.value) and "could not read the stream" in str(e.value)
    assert not (tmp_path / "d" / "source.mp4").exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_real_video_passes(monkeypatch, tmp_path):
    real = tmp_path / "real.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30", "-t", "3", "-pix_fmt", "yuv420p", str(real)], check=True)
    if real.stat().st_size < 50_000:   # make sure the sample is above the "empty" threshold
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30", "-t", "6", "-pix_fmt", "yuv420p", str(real)], check=True)
    real_run = download.subprocess.run

    def run(cmd, **k):
        if "yt_dlp" in " ".join(cmd):
            shutil.copy(real, cmd[cmd.index("-o") + 1])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, **k)
    monkeypatch.setattr(download.subprocess, "run", run)
    out = download.fetch("https://example.test/clip", "clip", tmp_path / "ok", {})
    assert out.exists() and download.duration(out) > 2


def test_duration_of_an_unindexed_file_is_zero_not_a_crash(monkeypatch):
    monkeypatch.setattr(download.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "N/A\n", ""))
    assert download.duration(Path("x.mp4")) == 0.0
