# One-time setup for Windows. Don't open this file directly:
# double-click "INSTALL ClipperLocal.bat" instead (it runs this for you).
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
              [Environment]::GetEnvironmentVariable("Path", "User") + ";" +
              "$env:USERPROFILE\.cargo\bin;$env:LOCALAPPDATA\Microsoft\WinGet\Links"
}
function Has($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function RealPython {
  # Windows ships a fake "python" that only opens the Microsoft Store. Check it really runs.
  try { $v = & python -c "import sys;print(sys.version_info[1])" 2>$null; return [int]$v -ge 10 } catch { return $false }
}
function Fail($msg) {
  Write-Host ""; Write-Host "PROBLEM: $msg" -ForegroundColor Red
  Write-Host "Take a screenshot of this window and send it over." -ForegroundColor Red
  exit 1
}
function Install-Tool($id, $name, $extra = @()) {
  Write-Host "==> Installing $name" -ForegroundColor Cyan
  winget.exe install -e --id $id --accept-source-agreements --accept-package-agreements --silent @extra
  Refresh-Path
}

if (-not (Has "winget.exe")) { Fail "winget is missing. Open the Microsoft Store, update 'App Installer', then try again." }
Refresh-Path

if (-not (RealPython)) { Install-Tool "Python.Python.3.12" "Python"; if (-not (RealPython)) {
  # the Store alias can still win; point straight at the installed Python
  $py = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe","$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($py) { $env:Path = (Split-Path $py.FullName) + ";" + $env:Path } } }
if (-not (RealPython)) { Fail "Python didn't install. In Windows Settings search 'App execution aliases' and turn OFF both 'python' entries, then try again." }

if (-not (Has "ffmpeg")) { Install-Tool "Gyan.FFmpeg" "ffmpeg (video editing)" }
if (-not (Has "ollama")) { Install-Tool "Ollama.Ollama" "Ollama (runs the AI)" }
if (-not (Has "git"))    { Install-Tool "Git.Git" "Git (for updates)" }
if (-not (Has "adb"))    { Install-Tool "Google.PlatformTools" "adb (controls the Android phone)" }
if (-not (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")) { Install-Tool "Tailscale.Tailscale" "Tailscale (private link to the Italy box)" }
if (-not (Has "cargo"))  { Install-Tool "Rustlang.Rustup" "Rust (builds the app)" }
if (Has "rustup") { rustup default stable 2>$null | Out-Null }

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$hasVC = (Test-Path $vswhere) -and (& $vswhere -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
if (-not $hasVC) {
  Write-Host "==> Installing C++ Build Tools (needed once to build the app, 10-20 min, be patient)" -ForegroundColor Cyan
  winget.exe install -e --id Microsoft.VisualStudio.2022.BuildTools --accept-source-agreements --accept-package-agreements `
    --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
}
Refresh-Path
foreach ($c in "ffmpeg","ollama","cargo") { if (-not (Has $c)) { Fail "$c didn't install. Restart the PC and double-click INSTALL again." } }

Write-Host "==> Python packages (a few minutes)" -ForegroundColor Cyan
if (-not (Test-Path .venv\Scripts\python.exe)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip -q
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Fail "Python packages failed to install." }
if (-not (Test-Path config.yaml)) { Copy-Item config.example.yaml config.yaml }
.\.venv\Scripts\python.exe -m playwright install chromium

setx OLLAMA_NUM_PARALLEL 2 | Out-Null
$env:OLLAMA_NUM_PARALLEL = "2"
try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 3 | Out-Null } catch {
  Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden; Start-Sleep 5 }
$model = .\.venv\Scripts\python.exe -c "import sys;sys.path.insert(0,'.');from app import config;print(config.load()['team']['model'])"
Write-Host "==> Downloading the AI model $model (one time, ~6 GB)" -ForegroundColor Cyan
ollama pull $model

Write-Host "==> Building ClipperLocal.exe (first time 5-10 min)" -ForegroundColor Cyan
Push-Location desktop\src-tauri
cargo build --release
$ok = $LASTEXITCODE -eq 0
Pop-Location
if (-not $ok) { Fail "Building the app failed." }
Copy-Item desktop\src-tauri\target\release\clipperlocal.exe "ClipperLocal.exe" -Force

# Desktop shortcut
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut("$([Environment]::GetFolderPath('Desktop'))\ClipperLocal.lnk")
$lnk.TargetPath = "$PSScriptRoot\ClipperLocal.exe"; $lnk.WorkingDirectory = $PSScriptRoot; $lnk.Save()

try { New-NetFirewallRule -DisplayName "ClipperLocal phone share" -Direction Inbound -Protocol TCP -LocalPort 8766 -Action Allow -Profile Private -ErrorAction Stop | Out-Null } catch {}

Write-Host ""
Write-Host "DONE! Open ClipperLocal from the icon on the Desktop." -ForegroundColor Green
