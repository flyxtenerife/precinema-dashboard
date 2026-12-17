@echo off
rem ===== FlyX Precinema - one-time setup on the cinema PC =====
rem Double-click this file. Windows will ask for permission (needed for the firewall rule).
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
pause
