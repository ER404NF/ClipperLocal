#!/usr/bin/env bash
# One-time setup for Mac / Linux.
set -e
cd "$(dirname "$0")"

echo "==> Checking tools"
command -v python3 >/dev/null || { echo "Install Python 3.10+ first (https://python.org)"; exit 1; }
if ! command -v ffmpeg >/dev/null; then
  echo "ffmpeg missing. Mac: brew install ffmpeg   Ubuntu: sudo apt install ffmpeg"; exit 1
fi
if ! command -v ollama >/dev/null; then
  echo "Ollama missing. Install from https://ollama.com/download (Mac: brew install ollama)"; exit 1
fi

echo "==> Creating Python environment"
python3 -m venv .venv
./.venv/bin/pip install --upgrade pip -q
./.venv/bin/pip install -r requirements.txt

[ -f config.yaml ] || cp config.example.yaml config.yaml

MODEL=$(./.venv/bin/python -c "import yaml;print(yaml.safe_load(open('config.yaml'))['llm']['model'])")
echo "==> Downloading AI model $MODEL (one time, a few GB)"
ollama pull "$MODEL"

echo
echo "Done. Edit config.yaml (Twitch keys + streamers), then run ./run.sh"
