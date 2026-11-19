@echo off
title ClipperLocal Italy box setup
cd /d "%~dp0"
net session >nul 2>&1 || (
  echo Asking Windows for admin permission...
  powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0'"
  exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "Unblock-File -LiteralPath '%~dp0setup-italy-box.ps1'" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-italy-box.ps1"
echo.
pause
