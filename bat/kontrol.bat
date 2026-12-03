@echo off
chcp 65001 >nul
title Ogrenen bot - kurulum kontrolu
cd /d "%~dp0.."
python kontrol.py
pause
