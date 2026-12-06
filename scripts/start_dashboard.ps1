# Start/restart only our dashboard when its code changes. Used at login and hourly.
param(
    [string]$DataRoot = 'D:\histold\YT-Automation',
    [int]$Port = 8799
)
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
# Both login and strategist callers use one installed dashboard checkout.
if (Test-Path 'D:\YT-Automation\scripts\dashboard_server.py') { $Repo='D:\YT-Automation' }
$HomeDir = Split-Path -Parent $DataRoot
$StartupLock=$null
try { $StartupLock=[IO.File]::Open((Join-Path $HomeDir 'dashboard-start.lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None) }
catch [IO.IOException] { Write-Output 'Another dashboard startup check is running.'; exit 0 }
try {
$Py = Join-Path $DataRoot '.venv\Scripts\python.exe'
$Script = Join-Path $Repo 'scripts\dashboard_server.py'
$MetaPath = Join-Path $HomeDir 'dashboard_server.json'
$CodeFiles = @('scripts/dashboard_server.py','scripts/build_dashboard.py','scripts/clipping_dashboard.py','scripts/shotsnip_page.html','scripts/shotsnip_studio.html','scripts/shotsnip_studio.css','scripts/shotsnip_studio.js','scripts/shotsnip_queue.js','scripts/shotsnip_insights.js','scripts/shotsnip_library.js','scripts/bot_workspace.html','src/bot_workspace.py','src/growth_lab.py','src/creative.py','src/ai_router.py','src/bot_decisions.py','src/bot_findings.py','src/metric_gaps.py','src/telegram_control.py','scripts/weekly_review.py',
    'src/ollama_policy.py','scripts/content_insights.py','scripts/refresh_private_earnings.py','scripts/operations_tick.py','scripts/export_audience.py','src/operations.py','src/recovery.py','src/insights.py','src/facebook_monetization.py','src/control.py','src/strategy.py','src/growth.py','src/web_tools.py','src/ai_providers.py','src/evidence_prompt.py')
$Digest = ($CodeFiles | ForEach-Object { (Get-FileHash (Join-Path $Repo $_) -Algorithm SHA256).Hash }) -join ''
$Prior = $null
if (Test-Path $MetaPath) { try { $Prior = Get-Content $MetaPath -Raw | ConvertFrom-Json } catch {} }
if ($Prior) {
    $Proc = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$Prior.pid)" -ErrorAction SilentlyContinue
    if (-not $Proc) {
        # A venv launcher can exit while its Python child keeps serving the port.
        $Listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($Listener) {
            $Candidate = Get-CimInstance Win32_Process -Filter "ProcessId=$($Listener[0].OwningProcess)" -ErrorAction SilentlyContinue
            if ($Candidate.ParentProcessId -eq [int]$Prior.pid) { $Proc = $Candidate }
        }
    }
    $ManagedDashboard = $Proc -and $Proc.CommandLine -and $Proc.CommandLine.Contains('dashboard_server.py')
    # Some scheduled-task processes hide CommandLine from a normal shell. Only
    # recognize one through BOTH the recorded parent/child PID and authenticated
    # dashboard response; never kill an unrelated listener just because of its port.
    if (-not $ManagedDashboard) {
        $KnownListener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($KnownListener) {
            $KnownProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$($KnownListener[0].OwningProcess)" -ErrorAction SilentlyContinue
            if ($KnownProcess -and ($KnownProcess.ProcessId -eq [int]$Prior.pid -or $KnownProcess.ParentProcessId -eq [int]$Prior.pid)) {
                try {
                    $LocalKey = (Get-Content -LiteralPath (Join-Path $HomeDir 'dashboard_key.txt') -Raw).Trim()
                    # Windows PowerShell 5.1 silently drops a Cookie passed through -Headers, so the
                    # server answered with its sign-in page and every check failed. Use a cookie jar.
                    $ProofSession = New-Object Microsoft.PowerShell.Commands.WebRequestSession
                    $ProofSession.Cookies.Add((New-Object System.Net.Cookie('hk', $LocalKey, '/', '127.0.0.1')))
                    $Proof = Invoke-WebRequest "http://127.0.0.1:$Port/api/data" -WebSession $ProofSession -UseBasicParsing -TimeoutSec 20
                    # Match fields instead of ConvertFrom-Json, which fails above ~2 MB in 5.1.
                    if ($Proof.StatusCode -eq 200 -and "$($Proof.Headers['Content-Type'])" -like 'application/json*' -and
                        $Proof.Content -match '"built"\s*:\s*"' -and $Proof.Content -match '"videos"\s*:\s*\[') {
                        $ManagedDashboard = $true
                        $Proc = $KnownProcess
                    }
                } catch {}
            }
        }
    }
    if ($ManagedDashboard) {
        if ($Prior.digest -eq $Digest -and $Prior.repo -eq $Repo -and $Prior.port -eq $Port) {
            try {
                $Response = Invoke-WebRequest "http://127.0.0.1:$Port/login" -UseBasicParsing -TimeoutSec 3
                if ($Response.StatusCode -eq 200) { Write-Output "dashboard: running at http://localhost:$Port"; exit 0 }
            } catch {}
        }
        # Stop only the verified dashboard listener and its venv launcher.
        # Capture/analysis workers spawned by the server must survive UI updates.
        foreach ($Entry in @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
            $Serving=Get-CimInstance Win32_Process -Filter ('ProcessId='+[string]$Entry.OwningProcess) -ErrorAction SilentlyContinue
            if ($Serving -and ($Serving.ProcessId -eq $Proc.ProcessId -or $Serving.ParentProcessId -eq $Proc.ProcessId -or $Serving.ParentProcessId -eq [int]$Prior.pid)) {
                try { Stop-Process -Id $Serving.ProcessId -Force -ErrorAction Stop }
                catch {
                    # The admin runner starts the dashboard elevated; a normal shell may not stop it.
                    throw "Dashboard (PID $($Serving.ProcessId)) is verified but could not be stopped: $($_.Exception.Message) It probably runs elevated; restart it from an elevated shell or let the hourly runner do it."
                }
            }
        }
        if (Get-Process -Id $Proc.ProcessId -ErrorAction SilentlyContinue) { try { Stop-Process -Id $Proc.ProcessId -Force -ErrorAction Stop } catch [Microsoft.PowerShell.Commands.ProcessCommandException] { } }  # it may exit once its child stops
        Start-Sleep -Seconds 1
    }
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is occupied by an unmanaged process. Leave it running and inspect it."
}
$env:PYTHONUTF8 = '1'
$env:OLLAMA_EXE = 'D:\Ollama\app\ollama.exe'
$env:OLLAMA_MODELS = 'D:\Ollama\models'
$Arguments = @('"' + $Script + '"', '--port', "$Port", '--data-root', '"' + $DataRoot + '"',
    '--key-file', '"' + (Join-Path $HomeDir 'dashboard_key.txt') + '"',
    '--log', '"' + (Join-Path $HomeDir 'strategist.log') + '"')
$Child = Start-Process -FilePath $Py -ArgumentList $Arguments -WorkingDirectory $Repo -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $HomeDir 'dashboard-server.log') `
    -RedirectStandardError (Join-Path $HomeDir 'dashboard-server.err')
$Metadata=@{pid=$Child.Id; digest=$Digest; repo=$Repo; port=$Port} | ConvertTo-Json
$TempMeta=$MetaPath+'.'+[guid]::NewGuid().ToString('N')+'.tmp'
[IO.File]::WriteAllText($TempMeta,$Metadata,(New-Object Text.UTF8Encoding $false))
Move-Item -LiteralPath $TempMeta -Destination $MetaPath -Force
for ($Attempt=0; $Attempt -lt 15; $Attempt++) {
    Start-Sleep -Seconds 1
    try {
        if ((Invoke-WebRequest "http://127.0.0.1:$Port/login" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) {
            Write-Output "dashboard: started at http://localhost:$Port"; exit 0
        }
    } catch {}
}
throw 'Dashboard did not start; inspect dashboard-server.err'
} finally { if ($StartupLock) { $StartupLock.Dispose() } }
