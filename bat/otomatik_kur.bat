@echo off
cd /d "%~dp0.."
for %%I in ("%CD%") do set "KOK=%%~fI"
echo Her gun 22:03'te bilgisayari UYKUDAN uyandirip talimati hazirlayan Windows gorevi kurulacak.
echo (Bilgisayari kapatma, UYKUYA al. Prize takili olsun.)
set /p E=Devam icin E yaz: 
if /i not "%E%"=="E" exit /b
powershell -NoProfile -ExecutionPolicy Bypass -Command "$py=(Get-Command python).Source; $a=New-ScheduledTaskAction -Execute $py -Argument 'manuel.py --otomatik' -WorkingDirectory '%KOK%'; $t=New-ScheduledTaskTrigger -Daily -At 22:03; $s=New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 60); Register-ScheduledTask -TaskName 'OgrenenBotTalimat' -Action $a -Trigger $t -Settings $s -Force | Out-Null; Write-Host 'Gorev kuruldu: OgrenenBotTalimat (her gun 22:03)'"
echo.
echo Not: Denetim Masasi ^> Guc Secenekleri ^> Plan ayarlari ^> Gelismis ^> Uyku ^> "Uyandirma zamanlayicilarina izin ver" = Etkin olmali.
pause
