@echo off
chcp 65001 >nul
title Ogrenen bot - rapor
cd /d "%~dp0.."
python saglik.py
pause
