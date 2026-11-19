#!/usr/bin/env bash
# Starts the desktop app (it starts the engine by itself).
cd "$(dirname "$0")"
if [ -x ./gta-clipper-app ]; then
  exec ./gta-clipper-app
else
  echo "Desktop app not built - opening the browser version instead."
  exec ./.venv/bin/python -m app.server
fi
