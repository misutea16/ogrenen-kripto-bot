@echo off
cd /d "%~dp0.."
echo Demo/gercek botun TUM coinleri satilacak ve bot kilitlenecek.
set /p E=Emin misin? (E/H): 
if /i not "%E%"=="E" exit /b
echo KAPAT > HEPSINI_KAPAT
echo Bot bir dakika icinde her seyi satacak.
pause
