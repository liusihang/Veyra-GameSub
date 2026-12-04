@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
runtime\python.exe -X utf8 -m gamesub.police_live --wav demo.wav --loop
if errorlevel 1 pause
