$TaskName = "Post Scheduler"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Post Scheduler stopped and removed from startup."
} else {
    Write-Host "Post Scheduler isn't installed as a startup task."
}
Write-Host "Your posts and settings are still in the 'data' folder. Delete the whole folder to remove everything."
