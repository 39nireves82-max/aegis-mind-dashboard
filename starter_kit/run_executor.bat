@echo off
title INVARIX EXECUTOR DAEMON

if exist "%~dp0Trading Dashboard\executor_daemon.py" (
    cd /d "%~dp0Trading Dashboard"
) else (
    cd /d "C:\Project Code\Trading Dashboard"
)

:loop
echo [%date% %time%] Starte INVARIX Executor Daemon...
python executor_daemon.py
echo [%date% %time%] Executor Daemon beendet. Neustart in 5 Sekunden...
timeout /t 5 /nobreak
goto loop