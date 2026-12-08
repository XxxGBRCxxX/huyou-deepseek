@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo stopping panel and ops loop...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'webui\.py|daily_ops\.py|weekly_report\.py' } | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; Write-Host ('killed ' + $_.ProcessId) } catch {} }"
echo done.