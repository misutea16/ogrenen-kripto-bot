@echo off
cd /d "%~dp0.."
echo Ayni kuralin 2020-bugun gecmis sonucu hesaplaniyor (1-2 dakika)...
python calistir.py --gecmis
pause
