@echo off
cd /d "%~dp0.."
echo GERCEK hesapta ~7 USDT DOGE al-sat testi (maliyeti birkac sent).
set /p E=Devam icin E yaz: 
if /i not "%E%"=="E" exit /b
python calistir.py --emir-testi --mod gercek
pause
