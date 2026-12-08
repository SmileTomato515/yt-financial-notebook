param(
    [string]$TaskName = "GeminiNotebookYTDaily",
    [string]$TriggerTime = "00:05"
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RunScript = Join-Path $RepoRoot "scripts\run_daily.ps1"

if (-not (Test-Path $RunScript)) {
    Write-Error "Runner script not found: $RunScript"
    exit 1
}

$ParsedTime = $null
try {
    $ParsedTime = [datetime]::ParseExact($TriggerTime, "HH:mm", $null)
}
catch {
    Write-Error "Invalid TriggerTime '$TriggerTime'. Expected 24-hour HH:mm format, e.g. '00:05'."
    exit 1
}

$Argument = "-NoProfile -ExecutionPolicy Bypass -File `"$RunScript`""
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $Argument -WorkingDirectory $RepoRoot
$Trigger = New-ScheduledTaskTrigger -Daily -At $ParsedTime
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Daily at ${TriggerTime}: fetch latest financial YouTube videos and import them into Gemini Notebook." `
    -Force | Out-Null

Write-Host "Scheduled task '$TaskName' registered successfully (daily at $TriggerTime)."
Write-Host "Action: powershell.exe $Argument"
