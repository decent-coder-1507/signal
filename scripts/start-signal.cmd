@echo off
title Start SIGNAL
cd /d "%~dp0.."
echo Starting SIGNAL...
wsl -d Alpine -u root -- sh -c "cd '/mnt/d/Development/my software tools/signal' && docker compose --profile full up -d"
.venv\Scripts\python.exe scripts\social_collect.py --start-watcher
start "" http://localhost:3710
timeout /t 5 >nul
