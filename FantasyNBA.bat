@echo off
chcp 65001 >nul
title FantasyNBA Launcher

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "URL=http://127.0.0.1:8000/?refresh=true"

cd /d "%APP_DIR%"

netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul
if errorlevel 1 (
    echo Starting Fantasy NBA server...
    start "FantasyNBA Server" cmd /k "cd /d ""%APP_DIR%"" && .\.venv\Scripts\python.exe -m uvicorn web_app:app --host 127.0.0.1 --port 8000"
    timeout /t 3 /nobreak >nul
) else (
    echo Fantasy NBA server is already running. Refreshing live ESPN data...
)

start "" "%URL%"
