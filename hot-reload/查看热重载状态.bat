@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Invoke-KcpsHotReload.ps1" -Status
echo.
pause
