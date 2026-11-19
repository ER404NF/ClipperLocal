@echo off
title ClipperLocal setup
cd /d "%~dp0"
if not exist "%~dp0requirements.txt" (
  echo.
  echo  You are running this from inside the zip.
  echo  Close this, right-click the zip file - "Extract All..." - then open the extracted folder
  echo  and double-click "INSTALL ClipperLocal.bat" again.
  echo.
  pause
  exit /b 1
)
echo.
echo  Installing ClipperLocal. This takes 20-40 minutes the first time.
echo  Click "Yes" if Windows asks for permission. Don't close this window.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-ChildItem -LiteralPath '%~dp0' -Recurse -File | Unblock-File" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
echo.
pause
