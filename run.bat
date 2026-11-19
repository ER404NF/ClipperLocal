@echo off
rem Starts the desktop app (it starts the engine by itself).
cd /d "%~dp0"
if exist "ClipperLocal.exe" (
  start "" "ClipperLocal.exe"
) else (
  echo Desktop app not built - opening the browser version instead.
  .venv\Scripts\python.exe -m app.server
  pause
)
