@echo off
cd /d "%~dp0"
if exist "ClipperLocal.exe" (
  start "" "ClipperLocal.exe"
) else (
  echo ClipperLocal isn't installed yet. Double-click "INSTALL ClipperLocal.bat" first.
  pause
)
