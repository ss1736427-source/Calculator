@echo off
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
  echo Run START_UI_WINDOWS.bat once to install dependencies.
  pause
  exit /b 1
)
.venv\Scripts\python.exe collector_service.py %*
if errorlevel 1 pause
