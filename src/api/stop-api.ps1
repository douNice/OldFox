$taskName = "OldFox-AstraQuant"
$dataDir = Join-Path $PSScriptRoot "data"
$stopFile = Join-Path $dataDir "api-stop.requested"
New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
New-Item -ItemType File -Path $stopFile -Force | Out-Null
Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
Write-Output "Stop requested for $taskName."
