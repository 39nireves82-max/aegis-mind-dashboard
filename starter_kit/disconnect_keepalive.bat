@echo off
title INVARIX RDP KEEPALIVE DISCONNECT
setlocal EnableDelayedExpansion

set "SESSION_ID="
for /f "tokens=1-4" %%a in ('query session') do (
    if /i "%%d"=="Aktiv" set "SESSION_ID=%%c"
    if /i "%%d"=="Active" set "SESSION_ID=%%c"
)

if not defined SESSION_ID (
    echo [FEHLER] Keine aktive RDP-Sitzungs-ID ueber "query session" gefunden.
    echo Bitte diese Datei per Rechtsklick "Als Administrator ausfuehren" starten.
    pause
    exit /b 1
)

echo Uebergebe aktive RDP-Sitzung (ID !SESSION_ID!) an Konsole 0...
%windir%\System32\tscon.exe !SESSION_ID! /dest:console
if errorlevel 1 (
    echo [FEHLER] tscon fehlgeschlagen. Bitte als Administrator ausfuehren.
    pause
    exit /b 1
)