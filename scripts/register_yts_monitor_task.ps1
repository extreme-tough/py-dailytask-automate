# Registers a Windows Task Scheduler task that runs the YTS monitor every day at 10:00.
# Run once from PowerShell:  .\scripts\register_yts_monitor_task.ps1
param(
    [string]$TaskName = "DailyTaskAutomate - YTS Monitor",
    [string]$At = "10:00"
)

$repo   = Split-Path -Parent $PSScriptRoot
$python = (Get-Command python -ErrorAction Stop).Source

$action   = New-ScheduledTaskAction -Execute $python -Argument "-m yts_monitor" -WorkingDirectory $repo
$trigger  = New-ScheduledTaskTrigger -Daily -At $At
# StartWhenAvailable: if the PC was off/asleep at 10:00, run as soon as possible afterwards.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
            -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 30)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Downloads new YTS movie torrents (2160p preferred) to this PC's Downloads folder." -Force

Write-Host "Registered '$TaskName' daily at $At using $python (working dir $repo)."
