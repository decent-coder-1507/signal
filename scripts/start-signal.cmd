@echo off
title Start SIGNAL
cd /d "%~dp0.."
echo Starting SIGNAL...
schtasks /run /tn SIGNAL >nul
:wait
curl -sf -o nul http://localhost:8710/health || (timeout /t 3 >nul & goto wait)
.venv\Scripts\python.exe scripts\social_collect.py --start-watcher
start "" http://localhost:3710
timeout /t 5 >nul
