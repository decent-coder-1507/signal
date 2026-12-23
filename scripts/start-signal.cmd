@echo off
title Start SIGNAL
cd /d "%~dp0.."
echo Starting SIGNAL...
schtasks /run /tn SIGNAL >nul
wsl -d Alpine -u root -- sh -c "until docker info >/dev/null 2>&1; do sleep 2; done; cd '/mnt/d/Development/my software tools/signal' && docker compose --profile full up -d"
:wait
curl -sf -o nul http://localhost:8710/health || (timeout /t 3 >nul & goto wait)
.venv\Scripts\python.exe scripts\social_collect.py --start-watcher
start "" http://localhost:3710
timeout /t 5 >nul
