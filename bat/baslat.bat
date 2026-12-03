@echo off
cd /d "%~dp0.."
title Ogrenen Bot - PAPER (odul/ceza)
:tekrar
python calistir.py
echo Bot durdu. 60 sn sonra yeniden baslatilacak (tamamen kapatmak icin bu pencereyi kapat)...
timeout /t 60
goto tekrar
