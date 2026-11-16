# Optional: run the bot at logon and restart it if it fails (Windows equivalent of the systemd unit).
# Run in PowerShell:  powershell -ExecutionPolicy Bypass -File deploy\windows\install-task.ps1
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$action = New-ScheduledTaskAction -Execute "$root\run.bat" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "VideoDownloaderBot" -Action $action -Trigger $trigger -Settings $settings -Force
Write-Host "Registered. Start now with: Start-ScheduledTask -TaskName VideoDownloaderBot"
