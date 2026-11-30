@echo off
title INVARIX ALERT SCANNER

if exist "%~dp0RSI Bot\rsi_alerts.py" (
    cd /d "%~dp0RSI Bot"
) else (
    cd /d "C:\Project Code\RSI Bot"
)

:loop
echo [%date% %time%] Starte INVARIX Alert Scanner...
python rsi_alerts.py
echo [%date% %time%] Alert Scanner beendet. Neustart in 5 Sekunden...
timeout /t 5 /nobreak
goto loop