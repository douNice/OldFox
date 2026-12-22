$ErrorActionPreference = "Continue"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $AppDir ".venv\Scripts\python.exe"
$DataDir = Join-Path $AppDir "data"
$StopFile = Join-Path $DataDir "api-stop.requested"
$GuardLog = Join-Path $DataDir "api-guard.log"
$mutex = New-Object System.Threading.Mutex($false, "Global\OldFox-AstraQuant-8080")
$ownsMutex = $false

try {
    $ownsMutex = $mutex.WaitOne(0)
    if (-not $ownsMutex) {
        Add-Content -Path $GuardLog -Value "$(Get-Date -Format o) Another guard already owns the API; exiting"
        exit 0
    }

    Set-Location $AppDir
    $env:PYTHONUTF8 = "1"
    $env:PYTHONPATH = "$AppDir;$AppDir\scripts;$env:PYTHONPATH"
    Remove-Item $StopFile -Force -ErrorAction SilentlyContinue

    while (Test-Path $PythonExe) {
        $listener = Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($listener) {
            Add-Content -Path $GuardLog -Value "$(Get-Date -Format o) Port 8080 is already owned by PID $($listener.OwningProcess); waiting instead of starting a duplicate"
            if (Test-Path $StopFile) { break }
            Start-Sleep -Seconds 5
            continue
        }

        Add-Content -Path $GuardLog -Value "$(Get-Date -Format o) Starting Uvicorn with $PythonExe"
        & $PythonExe -m uvicorn astra_backend.app:app --host 0.0.0.0 --port 8080
        $exitCode = $LASTEXITCODE
        if (Test-Path $StopFile) { break }
        Add-Content -Path $GuardLog -Value "$(Get-Date -Format o) Uvicorn exited with code $exitCode; restarting in 5 seconds"
        Start-Sleep -Seconds 5
    }
    Add-Content -Path $GuardLog -Value "$(Get-Date -Format o) Guard stopped"
}
finally {
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
