# One-time setup for Windows. Run in PowerShell:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Need($cmd, $wingetId, $name) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    Write-Host "==> Installing $name with winget"
    winget install -e --id $wingetId --accept-source-agreements --accept-package-agreements
    Write-Host "Installed $name. CLOSE this window, open a new PowerShell, and run setup.ps1 again."
    exit 0
  }
}
Need "python" "Python.Python.3.12" "Python"
Need "ffmpeg" "Gyan.FFmpeg" "ffmpeg"
Need "ollama" "Ollama.Ollama" "Ollama"

Write-Host "==> Creating Python environment"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip -q
.\.venv\Scripts\pip.exe install -r requirements.txt

if (-not (Test-Path config.yaml)) { Copy-Item config.example.yaml config.yaml }

$model = .\.venv\Scripts\python.exe -c "import yaml;print(yaml.safe_load(open('config.yaml'))['llm']['model'])"
Write-Host "==> Downloading AI model $model (one time, a few GB)"
ollama pull $model

Write-Host ""
Write-Host "Done. Edit config.yaml (Twitch keys + streamers), then double-click run.bat"
