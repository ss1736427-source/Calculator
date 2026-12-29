@echo off
cd /d "%~dp0"
findstr /c:"v0.8-dev8" Calculator_preview.html >nul 2>nul
if errorlevel 1 goto wrong
findstr /c:"0.8-dev8" data_collector.py >nul 2>nul
if errorlevel 1 goto wrong
call START_UI_WINDOWS.bat
exit /b %errorlevel%
:wrong
echo ERROR: Extract the dev8 update into the existing Calculator folder, replacing matching files.
pause
exit /b 1
