@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Huyou Panel

set "PYTHONIOENCODING=utf-8"
set "PY=python"
if not exist "%PY%" set "PY=python"

echo [1/3] checking pillow...
"%PY%" -c "import PIL" 1>nul 2>nul
if errorlevel 1 "%PY%" -m pip install --quiet pillow

echo [2/3] starting panel on http://127.0.0.1:8899
rem open the browser 2s later so the server owns the port first
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8899'"
echo [3/3] panel running. Close this window to stop.
"%PY%" webui.py
if errorlevel 1 echo panel exited with code %errorlevel% - port 8899 busy? run stop.bat first.

echo.
echo panel stopped. Press any key to close.
pause >nul
