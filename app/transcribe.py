"""Local speech-to-text with faster-whisper (word timestamps for captions)."""
import gc
import json
import subprocess
from pathlib import Path

import numpy as np

_model = {"key": None, "m": None}
_gpu = {"broken": False}  # set when the graphics card can't run captions (usually missing CUDA libraries)


def _load(cfg):
    w = cfg.get("whisper") or {}
    key = (w.get("model", "small"), w.get("device", "auto"), w.get("compute_type", "auto"))
    if _model["key"] != key:
        from faster_whisper import WhisperModel

        device, ctype = key[1], key[2]
        if _gpu["broken"]:
            device, ctype = "cpu", "int8"
        if device == "auto":
            try:
                import ctranslate2

                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"
        if ctype == "auto":
            from .winenv import vram_gb
            # small cards share their memory with the AI model: the compact version fits next to it and is as accurate
            ctype = "int8" if device != "cuda" else "float16" if vram_gb() >= 11.5 else "int8_float16"
        _model["m"] = WhisperModel(key[0], device=device, compute_type=ctype)
        _model["key"] = key
    return _model["m"]


def _release():
    """Gives the graphics memory back, or the AI model would be pushed out of it (loading again takes 2-3 seconds)."""
    _model.update(key=None, m=None)
    gc.collect()


def audio_samples(video: Path) -> np.ndarray:
    """The video's sound as 16 kHz mono floats, decoded by ffmpeg. faster-whisper's own reader (PyAV) breaks with newer
    PyAV releases ('unexpected keyword argument metadata_errors'), which silently left every clip without captions."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True)
    if p.returncode:
        raise RuntimeError("Couldn't read the video's sound: " + p.stderr.decode("utf-8", "replace")[-200:])
    return np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(cfg, video: Path, check=lambda: None) -> list[dict]:
    """Returns [{start,end,text,words:[{start,end,word}]}], cached next to the video."""
    cache = video.with_name("transcript.json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    samples = audio_samples(video)
    lang = (cfg.get("clipping") or {}).get("language")
    try:
        out = _run(_load(cfg), samples, lang, check)
    except RuntimeError as e:
        if _gpu["broken"] or not any(w in str(e).lower() for w in ("cuda", "cublas", "cudnn")):
            raise
        print(f"captions: the graphics card can't be used ({e}); switching to the processor")
        _release()
        _gpu["broken"] = True
        out = _run(_load(cfg), samples, lang, check)
        if "out of memory" in str(e).lower():  # full right now, not unusable: try it again for the next video
            _gpu["broken"] = False
    finally:
        _release()
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def _run(model, samples, lang, check) -> list[dict]:
    segments, _info = model.transcribe(samples, word_timestamps=True, vad_filter=True, language=lang)
    out = []
    for s in segments:
        check()  # raises when the operator stopped this video
        out.append(
            {
                "start": s.start,
                "end": s.end,
                "text": s.text.strip(),
                "words": [{"start": w.start, "end": w.end, "word": w.word} for w in (s.words or [])],
            }
        )
    return out


def words_between(segments: list[dict], start: float, end: float) -> list[dict]:
    return [
        w for s in segments for w in s.get("words", [])
        if w["start"] >= start - 0.05 and w["end"] <= end + 0.05
    ]


def text_between(segments: list[dict], start: float, end: float) -> str:
    return " ".join(s["text"] for s in segments if s["end"] > start and s["start"] < end)
