# Installs Post Scheduler for the current Windows user and starts it at every log on.
$ErrorActionPreference = "Stop"
$TaskName = "Post Scheduler"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Here

Write-Host "== Post Scheduler setup ==" -ForegroundColor Cyan

# 1. Find Python 3.10 or newer (the py launcher comes with the python.org installer).
$py = $null
foreach ($cand in @(@("py", "-3"), @("python"))) {
    try {
        $exe = $cand[0]; $args0 = @($cand | Select-Object -Skip 1)
        $ver = & $exe @args0 -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $ver -and ([version]$ver -ge [version]"3.10")) { $py = $cand; break }
    } catch { }
}
if (-not $py) {
    Write-Host "Python 3.10 or newer wasn't found." -ForegroundColor Red
    Write-Host "Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run setup again."
    exit 1
}
Write-Host "Using Python $ver"

# 2. Stop a running copy so its files can be updated.
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}
$RunPy = Join-Path $Here "run.py"
# A venv's pythonw.exe starts the real Python as a separate process, which stopping
# the task can leave running. Stop every copy of this folder's run.py.
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$RunPy*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2

# 3. Private Python environment with the app's packages.
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating the app's Python environment..."
    & $py[0] @($py | Select-Object -Skip 1) -m venv .venv
}
Write-Host "Installing packages (this takes a minute the first time)..."
& ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
& ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host "Package install failed." -ForegroundColor Red; exit 1 }

# 4. Start at log on, in the background (pythonw = no console window).
$pythonw = Join-Path $Here ".venv\Scripts\pythonw.exe"
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$Here\run.py`"" -WorkingDirectory $Here
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Publishes scheduled social media posts. Page: http://localhost:8080" -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

# 5. Open the page.
$port = 8080
Write-Host "Starting..."
for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 1
    try { Invoke-WebRequest "http://localhost:$port/" -UseBasicParsing -TimeoutSec 2 | Out-Null; break } catch { }
}
Start-Process "http://localhost:$port/settings"
Write-Host ""
Write-Host "Done. Post Scheduler is running and will start whenever you log on." -ForegroundColor Green
Write-Host "Open it any time at http://localhost:$port (bookmark it)."
