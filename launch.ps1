param(
    [switch]$NoBrowser,
    [int]$Port = 8790
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Url = "http://127.0.0.1:$Port"

function Test-PenelopeReady {
    try {
        $resp = Invoke-WebRequest -Uri "$Url/api/status" -UseBasicParsing -TimeoutSec 2
        if ($resp.StatusCode -ne 200) { return $false }
        $data = $resp.Content | ConvertFrom-Json
        return $data.app_name -eq "Penelope"
    } catch {
        return $false
    }
}

$alreadyRunning = Test-PenelopeReady
if (-not $alreadyRunning) {
    Write-Host "Starting Penelope local server on $Url ..." -ForegroundColor Cyan
    $dataDir = Join-Path $Root "data"
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
    $stdoutLog = Join-Path $dataDir "server.out.log"
    $stderrLog = Join-Path $dataDir "server.err.log"

    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) {
        $proc = Start-Process -FilePath $uv.Source `
            -ArgumentList @("run", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "$Port") `
            -WorkingDirectory $Root `
            -WindowStyle Hidden `
            -RedirectStandardOutput $stdoutLog `
            -RedirectStandardError $stderrLog `
            -PassThru
    } else {
        $venvPy = Join-Path $Root ".venv\Scripts\python.exe"
        $proc = Start-Process -FilePath $venvPy `
            -ArgumentList @("-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "$Port") `
            -WorkingDirectory $Root `
            -WindowStyle Hidden `
            -RedirectStandardOutput $stdoutLog `
            -RedirectStandardError $stderrLog `
            -PassThru
    }

    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 400
        if (Test-PenelopeReady) {
            $ready = $true
            break
        }
    }
    if (-not $ready) {
        Write-Error "Penelope backend failed to respond on $Url."
        exit 1
    }
    Write-Host "Penelope is online (PID $($proc.Id)) at $Url" -ForegroundColor Green
} else {
    Write-Host "Penelope is already running at $Url" -ForegroundColor Green
}

if (-not $NoBrowser) {
    # Prefer native app-window mode via Edge or Chrome
    $edge = @(
        "$env:ProgramFiles (x86)\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1

    $chrome = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "$env:ProgramFiles (x86)\Google\Chrome\Application\chrome.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1

    if ($edge) {
        Start-Process -FilePath $edge -ArgumentList "--app=$Url", "--window-size=1280,860"
    } elseif ($chrome) {
        Start-Process -FilePath $chrome -ArgumentList "--app=$Url", "--window-size=1280,860"
    } else {
        Start-Process $Url
    }
}
