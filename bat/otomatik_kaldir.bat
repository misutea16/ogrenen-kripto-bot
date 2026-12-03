@echo off
powershell -NoProfile -Command "Unregister-ScheduledTask -TaskName 'OgrenenBotTalimat' -Confirm:$false; Write-Host 'Gorev kaldirildi.'"
pause
