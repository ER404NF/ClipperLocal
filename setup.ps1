# One-time setup for Windows. Right-click -> "Run with PowerShell", or:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Has($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
$restart = $false
function Need($cmd, $wingetId, $name, $extra = @()) {
  if (-not (Has $cmd)) {
    Write-Host "==> Installing $name"
    winget install -e --id $wingetId --accept-source-agreements --accept-package-agreements @extra
    $script:restart = $true
  }
}
Need "python" "Python.Python.3.12" "Python"
Need "ffmpeg" "Gyan.FFmpeg" "ffmpeg"
Need "ollama" "Ollama.Ollama" "Ollama"
Need "cargo"  "Rustlang.Rustup" "Rust"
Need "git"    "Git.Git" "Git"
Need "adb"    "Google.PlatformTools" "Android platform-tools (adb, for the phone)"
if (-not (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")) {
  Write-Host "==> Installing Tailscale (private link to the Italy box)"
  winget install -e --id Tailscale.Tailscale --accept-source-agreements --accept-package-agreements
}
# C++ build tools are needed to compile the Rust app (one time, ~2-4 GB)
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$hasVC = (Test-Path $vswhere) -and (& $vswhere -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
if (-not $hasVC) {
  Write-Host "==> Installing Visual Studio C++ Build Tools (takes a while)"
  winget install -e --id Microsoft.VisualStudio.2022.BuildTools --accept-source-agreements --accept-package-agreements `
    --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
  $restart = $true
}
if ($restart) {
  Write-Host ""
  Write-Host "Installed new tools. CLOSE this window, open a new PowerShell and run setup.ps1 again." -ForegroundColor Yellow
  exit 0
}

Write-Host "==> Python environment"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip -q
.\.venv\Scripts\pip.exe install -r requirements.txt

if (-not (Test-Path config.yaml)) { Copy-Item config.example.yaml config.yaml }

Write-Host "==> Browser engine for the account tabs (fallback when not inside the app)"
.\.venv\Scripts\python.exe -m playwright install chromium

# Two agents can think at the same time (Clipper A + Clipper B)
setx OLLAMA_NUM_PARALLEL 2 | Out-Null

$model = .\.venv\Scripts\python.exe -c "import sys;sys.path.insert(0,'.');from app import config;print(config.load()['team']['model'])"
Write-Host "==> Downloading AI model $model (one time, a few GB)"
ollama pull $model

Write-Host "==> Building the desktop app (first time ~5 min)"
Push-Location desktop\src-tauri
cargo build --release
Pop-Location
Copy-Item desktop\src-tauri\target\release\clipperlocal.exe "ClipperLocal.exe" -Force

# Let phones on the same Wi-Fi download clips (Send to phone / Edits)
try { New-NetFirewallRule -DisplayName "ClipperLocal phone share" -Direction Inbound -Protocol TCP -LocalPort 8766 -Action Allow -Profile Private -ErrorAction Stop | Out-Null } catch {}

Write-Host ""
Write-Host "Done! Double-click 'ClipperLocal.exe'." -ForegroundColor Green
Write-Host "Next: open Tailscale and log in with the invite, put the Twitch keys + streamers in config.yaml,"
Write-Host "plug in the Android phone (USB debugging on) and paste the Italy box address in Settings." 
