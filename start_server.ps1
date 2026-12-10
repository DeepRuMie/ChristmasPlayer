
$ErrorActionPreference = "Stop"

# Project paths
$ProjectDir = "E:\BHProjects\ChristmasPlayer"
$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$LogDir = Join-Path $ProjectDir "logs"
$StdOutLog = Join-Path $LogDir "server.log"
$StdErrLog = Join-Path $LogDir "server_error.log"

# Create log directory
if (!(Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

Write-Host "Project: $ProjectDir"

# Check Python executable
if (!(Test-Path $PythonExe)) {
    Write-Host "[ERROR] Python executable not found."
    Write-Host $PythonExe
    exit 1
}

# Check existing server
$PythonDir = Join-Path $ProjectDir ".venv\Scripts"

$Existing = @(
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

if ($Existing.Count -gt 0) {
    Write-Host "[INFO] ChristmasPlayer server is already running."

    foreach ($Process in $Existing) {
        Write-Host ("PID: {0}" -f $Process.ProcessId)
    }

    exit 0
}

# Clear previous logs
Clear-Content -Path $StdOutLog -ErrorAction SilentlyContinue
Clear-Content -Path $StdErrLog -ErrorAction SilentlyContinue

# Start FastAPI in background
try {
    $Process = Start-Process `
        -FilePath $PythonExe `
        -ArgumentList @(
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000"
        ) `
        -WorkingDirectory $ProjectDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $StdOutLog `
        -RedirectStandardError $StdErrLog `
        -PassThru

    Write-Host ("Process created. PID: {0}" -f $Process.Id)
}
catch {
    Write-Host "[ERROR] Failed to create server process."
    Write-Host $_.Exception.Message
    exit 1
}

# Verify actual HTTP response
$ServerReady = $false

for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 500

    if ($Process.HasExited) {
        break
    }

    try {
        $Response = Invoke-WebRequest `
            -Uri "http://127.0.0.1:8000/health" `
            -TimeoutSec 1 `
            -UseBasicParsing

        if ($Response.StatusCode -eq 200) {
            $ServerReady = $true
            break
        }
    }
    catch {
        # Retry until the server is ready
    }
}

if ($ServerReady) {
    Write-Host ""
    Write-Host "[SUCCESS] FastAPI server is running."
    Write-Host ("PID: {0}" -f $Process.Id)
    Write-Host "Address: http://127.0.0.1:8000"
    Write-Host "API Docs: http://127.0.0.1:8000/docs"
}
else {
    Write-Host ""
    Write-Host "[FAILED] FastAPI server did not start correctly."

    if ($Process.HasExited) {
        Write-Host ("Exit code: {0}" -f $Process.ExitCode)
    }

    Write-Host "Check logs/server_error.log"
    Write-Host "Check logs/server.log"

    exit 1
}
