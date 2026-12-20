$TaskName = "Post Scheduler"
$RunPy = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "run.py"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Post Scheduler stopped and removed from startup."
} else {
    Write-Host "Post Scheduler isn't installed as a startup task."
}
# A venv's pythonw.exe starts the real Python as a separate process, which stopping
# the task can leave running. Stop every copy of this folder's run.py.
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$RunPy*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host "Your posts and settings are still in the 'data' folder. Delete the whole folder to remove everything."
