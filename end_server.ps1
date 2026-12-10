
$ErrorActionPreference = "Stop"

$ProjectDir = "E:\BHProjects\ChristmasPlayer"
$PythonDir = Join-Path $ProjectDir ".venv\Scripts"

Write-Host "Searching for ChristmasPlayer servers..."

# Find all Uvicorn processes belonging to this project
$Targets = @(
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^python(w)?\.exe$' -and
        $_.ExecutablePath -and
        $_.ExecutablePath.StartsWith(
            $PythonDir,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -and
        $_.CommandLine -and
        $_.CommandLine.Contains("backend.main:app") -and
        $_.CommandLine.Contains("uvicorn")
    }
)

if ($Targets.Count -eq 0) {
    Write-Host "No running ChristmasPlayer server found."
    exit 0
}

Write-Host ("Servers found: {0}" -f $Targets.Count)

# Stop all matching processes
foreach ($Target in $Targets) {
    try {
        Stop-Process -Id $Target.ProcessId -Force -ErrorAction Stop
        Write-Host ("Stop requested. PID: {0}" -f $Target.ProcessId)
    }
    catch {
        Write-Host ("Failed to stop PID: {0}" -f $Target.ProcessId)
        Write-Host $_.Exception.Message
    }
}

Start-Sleep -Seconds 2

# Verify that all matching processes have stopped
$Remaining = @(
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^python(w)?\.exe$' -and
        $_.ExecutablePath -and
        $_.ExecutablePath.StartsWith(
            $PythonDir,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -and
        $_.CommandLine -and
        $_.CommandLine.Contains("backend.main:app") -and
        $_.CommandLine.Contains("uvicorn")
    }
)

if ($Remaining.Count -eq 0) {
    Write-Host ""
    Write-Host "SUCCESS: All ChristmasPlayer servers stopped."
}
else {
    Write-Host ""
    Write-Host "ERROR: Some servers are still running."

    foreach ($Process in $Remaining) {
        Write-Host ("Remaining PID: {0}" -f $Process.ProcessId)
    }

    exit 1
}
