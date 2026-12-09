# CI(windows-latest)で、組み立てたインストーラーを本物の Windows に入れて確かめる。
#   新規インストール → サービスとローカルサーバー → 記録を1件 → アンインストール(データは残る) → 入れ直して記録が見える
# 使い方(PowerShell 7): ./installer/ci/smoke.ps1 -Setup installer/build/out/ProcessPlanningOS-Setup-x.y.z.exe
param([Parameter(Mandatory = $true)][string]$Setup)
$ErrorActionPreference = 'Stop'
$App = Join-Path $env:ProgramFiles 'ProcessPlanningOS'
$Data = Join-Path $env:ProgramData 'ProcessPlanningOS'
$Logs = Join-Path $env:RUNNER_TEMP 'ppos-logs'
New-Item -ItemType Directory -Force $Logs | Out-Null

function Fail($msg) {
  Write-Host "::error::$msg"
  Get-ChildItem "$Data\logs", "$Data\pgdata\log" -File -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "--- $($_.FullName)"; Get-Content $_.FullName -Encoding UTF8 }
  Get-WinEvent -LogName Application -MaxEvents 30 -ErrorAction SilentlyContinue | Where-Object { $_.ProviderName -match 'Postgre|ppos' } | Format-List TimeCreated, ProviderName, Message
  Get-WinEvent -LogName System -MaxEvents 30 -ErrorAction SilentlyContinue | Where-Object { $_.ProviderName -eq 'Service Control Manager' } | Format-List TimeCreated, Message
  exit 1
}

function Install-Ppos($name) {
  Write-Host "== install ($name)"
  $p = Start-Process -FilePath $Setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$Logs\setup-$name.log" -Wait -PassThru
  if ($p.ExitCode -ne 0) { Fail "setup exit code $($p.ExitCode)" }
  $log = Get-Content "$Logs\setup-$name.log" -Raw
  if ($log -notmatch 'ppos_setup install exit code: 0') { Get-Content "$Logs\setup-$name.log"; Fail 'ppos_setup install failed' }
  $svc = Get-Service ppos-postgresql
  if ($svc.Status -ne 'Running' -or $svc.StartType -ne 'Automatic') { Fail "service: $($svc.Status) $($svc.StartType)" }
}

function Start-Server {
  Start-Process -FilePath "$App\python\pythonw.exe" -ArgumentList '-m', 'ppos_setup', 'serve' -WorkingDirectory $App
  for ($i = 0; $i -lt 60; $i++) {
    try { return Invoke-RestMethod 'http://127.0.0.1:8765/api/v1/health' -TimeoutSec 3 } catch { Start-Sleep 1 }
  }
  Fail 'local server did not answer'
}

function Uninstall-Ppos {
  Write-Host '== uninstall'
  $p = Start-Process -FilePath "$App\unins000.exe" -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -Wait -PassThru
  if ($p.ExitCode -ne 0) { Fail "uninstall exit code $($p.ExitCode)" }
  for ($i = 0; $i -lt 30 -and (Test-Path "$App\unins000.exe"); $i++) { Start-Sleep 1 }  # 本体は別プロセスで消える
  if (Get-Service ppos-postgresql -ErrorAction SilentlyContinue) { Fail 'service is still registered' }
  if (Test-Path "$App\python") { Fail "$App\python remains" }
  if (-not (Test-Path "$Data\pgdata\PG_VERSION")) { Fail 'data was removed' }
  if (-not (Test-Path "$Data\config\admin.ini")) { Fail 'admin.ini was removed' }
}

# 1. 新規インストール
Install-Ppos 'first'
& "$App\engine\ppos-engine.exe" version
$h = Start-Server
Write-Host ($h | ConvertTo-Json -Compress)
if ($h.status -ne 'ok' -or $h.schema_version -ne '0004' -or $h.engine_version -eq 'unknown') { Fail "health: $($h | ConvertTo-Json -Compress)" }
$page = Invoke-WebRequest 'http://127.0.0.1:8765/' -UseBasicParsing
if ($page.StatusCode -ne 200 -or $page.Content -notmatch 'main.js') { Fail 'UI is not served' }
# PostgreSQL は 127.0.0.1 だけで待ち受ける
$listen = Get-NetTCPConnection -LocalPort 55432 -State Listen
if ($listen | Where-Object { $_.LocalAddress -ne '127.0.0.1' }) { Fail "PostgreSQL listens on $($listen.LocalAddress)" }
# 記録の代わりに祝日を1件足す
$body = [System.Text.Encoding]::UTF8.GetBytes('{"name":"創立記念日"}')
Invoke-RestMethod -Method Put 'http://127.0.0.1:8765/api/v1/holidays/2027-06-15' -Body $body -ContentType 'application/json; charset=utf-8' | Out-Null
& "$App\python\python.exe" -m ppos_setup status
if ($LASTEXITCODE -ne 0) { Fail 'status failed' }

# 2. 上書きインストール(サーバーが動いたまま)
Install-Ppos 'overwrite'
$h = Start-Server
if ($h.status -ne 'ok') { Fail 'health after overwrite' }

# 3. アンインストール(データは残る)
Uninstall-Ppos

# 4. 入れ直すと、前の記録が見える
Install-Ppos 'again'
$null = Start-Server
$hol = Invoke-RestMethod 'http://127.0.0.1:8765/api/v1/holidays?year=2027'
if (-not ($hol.items | Where-Object { $_.date -eq '2027-06-15' -and $_.name -eq '創立記念日' })) { Fail 'record was lost after reinstall' }
Write-Host 'records kept after uninstall and reinstall'

Uninstall-Ppos
Copy-Item "$Data\logs\*" $Logs -ErrorAction SilentlyContinue
Write-Host 'smoke test ok'
