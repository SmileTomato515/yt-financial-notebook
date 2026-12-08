param(
    [string[]]$ExtraArgs = @()
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$LogDir = Join-Path $RepoRoot "logs"

if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment python not found at: $PythonExe. Run 'python -m venv .venv' and install requirements.txt first."
    exit 1
}

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$DateTag = Get-Date -Format "yyyy-MM-dd"
$LogFile = Join-Path $LogDir "daily_$DateTag.log"

$env:PYTHONPATH = Join-Path $RepoRoot "src"
$env:PYTHONUTF8 = "1"

Push-Location $RepoRoot
try {
    $StartBanner = "===== Run started at $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ====="
    Add-Content -Path $LogFile -Value $StartBanner -Encoding UTF8

    $PrevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $PythonExe -u -m yt_notebook.main @ExtraArgs 2>&1 | ForEach-Object {
            $line = if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message } else { $_.ToString() }
            Write-Host $line
            Add-Content -Path $LogFile -Value $line -Encoding UTF8
        }
        $ExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $PrevEap
    }

    $EndBanner = "===== Run finished at $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') (exit=$ExitCode) ====="
    Add-Content -Path $LogFile -Value $EndBanner -Encoding UTF8
    exit $ExitCode
}
finally {
    Pop-Location
}
