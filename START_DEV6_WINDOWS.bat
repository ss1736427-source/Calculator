@echo off
cd /d "%~dp0"
findstr /c:"v0.8-dev6" Calculator_preview.html >nul 2>nul
if errorlevel 1 goto wrong
findstr /c:"0.8-dev6" data_collector.py >nul 2>nul
if errorlevel 1 goto wrong
call START_UI_WINDOWS.bat
exit /b %errorlevel%
:wrong
echo ERROR: Extract the dev6 update into the existing Calculator folder, replacing matching files.
pause
exit /b 1
