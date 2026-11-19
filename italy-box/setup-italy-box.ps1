# ClipperLocal - Italy box setup (run ONCE on the old Windows laptop in Turin).
# Right-click -> Run with PowerShell (as Administrator).
#
# What it does:
#  1. Installs Tailscale (private network between your devices, nothing opened to the internet)
#  2. Makes this laptop a Tailscale "exit node" (the Android phone sends its traffic through it)
#  3. Runs a small SOCKS5 proxy that ONLY listens on the Tailscale address (the account tabs use it)
#  4. Starts the proxy automatically at boot and stops the laptop from sleeping
$ErrorActionPreference = "Stop"

function Has($c) { [bool](Get-Command $c -ErrorAction SilentlyContinue) }
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  Write-Host "Please run this as Administrator (right-click -> Run as administrator)." -ForegroundColor Yellow; exit 1
}
$restart = $false
if (-not (Has "python")) { winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements; $restart = $true }
if (-not (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")) { winget install -e --id Tailscale.Tailscale --accept-source-agreements --accept-package-agreements; $restart = $true }
if ($restart) { Write-Host "Installed tools. Close this window, open a new Administrator PowerShell and run this script again." -ForegroundColor Yellow; exit 0 }

$ts = "$env:ProgramFiles\Tailscale\tailscale.exe"
Write-Host "==> Logging in to Tailscale (a browser opens: use YOUR account)"
& $ts up --advertise-exit-node --unattended
Start-Sleep 3
$ip = (& $ts ip -4).Trim()
if (-not $ip) { Write-Host "Tailscale isn't connected yet. Log in, then run this again." -ForegroundColor Red; exit 1 }

Write-Host "==> Installing the proxy"
python -m pip install --upgrade pip -q
python -m pip install pproxy -q
$py = (Get-Command python).Source

Write-Host "==> Starting the proxy at every boot (only reachable inside your Tailscale network)"
$action = New-ScheduledTaskAction -Execute $py -Argument "-m pproxy -l socks5://${ip}:1080"
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit 0
Register-ScheduledTask -TaskName "ClipperLocal Italy box proxy" -Action $action -Trigger $trigger -Settings $settings -User "SYSTEM" -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskName "ClipperLocal Italy box proxy"
try { New-NetFirewallRule -DisplayName "ClipperLocal Italy box proxy" -Direction Inbound -Protocol TCP -LocalPort 1080 -LocalAddress $ip -Action Allow | Out-Null } catch {}

Write-Host "==> Keeping the laptop awake (plugged in, lid closed is fine)"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
powercfg /setactive SCHEME_CURRENT

Write-Host ""
Write-Host "Done! Italy box address for ClipperLocal (Settings -> Italy box proxy):" -ForegroundColor Green
Write-Host "    socks5://${ip}:1080" -ForegroundColor Green
Write-Host ""
Write-Host "Last steps:"
Write-Host " 1. In the Tailscale admin page (login.tailscale.com/admin/machines): this laptop -> ... -> Edit route settings -> allow 'Use as exit node'."
Write-Host " 2. Invite your brother to your Tailscale network (Users -> Invite), so his PC and phone can reach this laptop."
Write-Host " 3. In Windows Settings -> Update -> Advanced -> Active hours, so updates don't restart it in the evening."
