"""Finds the streamer's camera in the picture, for the layouts that show it bigger (facecam, bubble).
Every streamer puts it somewhere else, so a fixed corner would show a chat box or a viewer counter instead of a face."""
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

W, H, SHOTS = 960, 540, 16
_found: dict[tuple, dict | None] = {}


def find(source: Path, start: float, end: float) -> dict | None:
    """The face and the edges of the camera picture around it, in pixels of a 960x540 frame:
    {x, y, size, left, top, right, bottom}. None = no camera in this part."""
    key = (str(source), round(start), round(end))
    if key not in _found:
        try:
            _found[key] = _look(_frames(source, start, end))
        except Exception as e:  # noqa: BLE001 - without it the clip simply gets the normal layout
            print(f"camera search failed: {e.__class__.__name__}: {e}")
            _found[key] = None
    return _found[key]


def region(cam: dict, aspect: float) -> dict:
    """The part of the frame to show for a box of this shape (width / height), as fractions of the frame: the face a little
    above the middle, never past the camera's edges."""
    wide, high = cam["right"] - cam["left"], cam["bottom"] - cam["top"]
    w = min(wide, high * aspect, 3.4 * cam["size"])
    h = w / aspect
    x = min(max(cam["x"] - w / 2, cam["left"]), cam["right"] - w)
    y = min(max(cam["y"] - 0.44 * h, cam["top"]), cam["bottom"] - h)
    return {"x": x / W, "y": y / H, "w": w / W, "h": h / H}


def _frames(source: Path, start: float, end: float) -> np.ndarray:
    def shot(i):
        at = start + (i + 0.5) * (end - start) / SHOTS
        return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{at:.2f}", "-i", str(source), "-frames:v", "1",
                               "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    with ThreadPoolExecutor(4) as pool:
        shots = [s for s in pool.map(shot, range(SHOTS)) if len(s) == W * H]
    return np.frombuffer(b"".join(shots), np.uint8).reshape(-1, H, W)


def _look(frames: np.ndarray) -> dict | None:
    import cv2
    if len(frames) < 4:
        return None
    detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml")
    faces = [(i, x + w / 2, y + h / 2, float(w)) for i, f in enumerate(frames)
             for x, y, w, h in detector.detectMultiScale(cv2.equalizeHist(f), 1.08, 4, minSize=(28, 28), maxSize=(260, 260))]
    # a camera stays where it is; faces in the game come and go
    groups = [[b for b in faces if abs(b[1] - a[1]) < 0.6 * a[3] and abs(b[2] - a[2]) < 0.6 * a[3] and 0.6 < b[3] / a[3] < 1.6] for a in faces]
    best = max(groups, key=lambda g: len({b[0] for b in g}), default=[])
    if len({b[0] for b in best}) < len(frames) / 4:
        return None
    x, y, size = (float(np.median([b[k] for b in best])) for k in (1, 2, 3))
    # the camera's border is a straight line that is there in every frame
    f = frames.astype(np.int16)
    rows = np.median(np.abs(np.diff(f, axis=1)), axis=0)  # strength of a horizontal line under each pixel
    cols = np.median(np.abs(np.diff(f, axis=2)), axis=0)
    x0, x1 = int(max(0, x - 0.6 * size)), int(min(W, x + 0.6 * size))
    y0, y1 = int(max(0, y - 0.4 * size)), int(min(H, y + 0.6 * size))
    across, down = rows[:, x0:x1].mean(axis=1), cols[y0:y1].mean(axis=0)
    return {"x": x, "y": y, "size": size,
            "left": _edge(down, x, -1, 0.6 * size, 2.6 * size), "right": _edge(down, x, 1, 0.6 * size, 2.6 * size),
            "top": _edge(across, y, -1, 0.2 * size, 1.9 * size), "bottom": _edge(across, y, 1, 0.6 * size, 1.9 * size)}


def _edge(lines: np.ndarray, middle: float, way: int, near: float, far: float) -> float:
    """The strongest line between near and far from the face; the frame's own edge or a usual distance when there is none."""
    n = len(lines)
    a, b = sorted((middle + way * near, middle + way * far))
    a, b = int(max(0, a)), int(min(n, b))
    end = 0.0 if way < 0 else n + 1.0
    if b - a > 3:
        part = lines[a:b]
        i = int(np.argmax(part))
        if part[i] > 6 and part[i] > 4 * (np.median(part) + 0.5):
            return float(a + i + 1)
    usual = middle + way * 0.6 * (near + far)
    return max(end, usual) if way < 0 else min(end, usual)
