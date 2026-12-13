<#
.SYNOPSIS
    Nightly offline Active Learning batch retrain runner for Synapse ABSA (ViSoBERT + RouteLLM).
.DESCRIPTION
    Checks SQLite for unconsumed Gold/Silver comments (<50ms, 0 GPU). Only launches training when
    unconsumed batch threshold is met (default >= 200 total or >= 50 Gold). Runs at BelowNormal
    CPU priority so live video streaming and AI worker are never starved.

    Register daily 02:00 AM Windows Scheduled Task (run once in PowerShell):
      $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"d:\Cac_Cuoc_Thi\Seal_Hackathon_FA26\scripts\run-nightly-absa-retrain.ps1`""
      $trigger = New-ScheduledTaskTrigger -Daily -At 2:00AM
      Register-ScheduledTask -TaskName "SynapseNightlyAbsaRetrain" -Action $action -Trigger $trigger -Description "Nightly batch retrain for Synapse ViSoBERT & RouteLLM"

    Equivalent Linux crontab entry (02:00 AM daily):
      0 2 * * * nice -n 15 /path/to/.venv/bin/python -m services.streaming.sentiment_retrain --db tmp/react-dashboard.sqlite3 --base-splits tmp/sentiment-pilot/splits-v2 --min-unconsumed-total 200 --min-unconsumed-gold 50 --reload-url http://127.0.0.1:8000/api/analytics/absa/reload-model >> tmp/logs/nightly-retrain.log 2>&1
#>

param(
    [string]$DbPath = "tmp/react-dashboard.sqlite3",
    [string]$BaseSplits = "tmp/sentiment-pilot/splits-v2",
    [string]$Contrasts = "data/eval/sentiment_contrasts.csv",
    [int]$MinUnconsumedTotal = 200,
    [int]$MinUnconsumedGold = 50,
    [string]$ReloadUrl = "http://127.0.0.1:8000/api/analytics/absa/reload-model",
    [string]$Gold,
    [switch]$Promote,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $RepoRoot "tmp\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "nightly-retrain.log"

$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}

$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
$env:PYTHONIOENCODING = "utf-8"

# Lower current shell priority to BelowNormal so child Python retrain inherits low CPU priority
[System.Diagnostics.Process]::GetCurrentProcess().PriorityClass = [System.Diagnostics.ProcessPriorityClass]::BelowNormal

$Stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
"[$Stamp] Starting nightly ABSA batch retrain check..." | Out-File -FilePath $LogFile -Append -Encoding utf8

$ArgsList = @(
    "-m", "services.streaming.sentiment_retrain",
    "--db", $DbPath,
    "--base-splits", $BaseSplits,
    "--contrasts", $Contrasts,
    "--min-unconsumed-total", "$MinUnconsumedTotal",
    "--min-unconsumed-gold", "$MinUnconsumedGold",
    "--gpu-yield-ms", "15",
    "--teacher-sleep-ms", "1000",
    "--reload-url", $ReloadUrl
)
if ($Force) {
    $ArgsList += "--force"
}
if ($Gold) {
    $ArgsList += @("--gold", $Gold)
}
if ($Promote) {
    $ArgsList += "--promote"
}

Push-Location $RepoRoot
try {
    & $PythonExe @ArgsList 2>&1 | Out-File -FilePath $LogFile -Append -Encoding utf8
    $ExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}

$EndStamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
"[$EndStamp] Finished nightly ABSA batch retrain with exit code $ExitCode" | Out-File -FilePath $LogFile -Append -Encoding utf8
exit $ExitCode
