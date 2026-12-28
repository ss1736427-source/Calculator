@echo off
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
 echo Run START_WINDOWS.bat first to install dependencies.
 pause
 exit /b 1
)
.venv\Scripts\python.exe -m unittest -v
if errorlevel 1 (
 pause
 exit /b 1
)
.venv\Scripts\python.exe data_collector.py --offline %*
set "RUN_EXIT=%errorlevel%"
echo Exit code: %RUN_EXIT%
echo Results: output\report.json and output\candidates.csv
pause
exit /b %RUN_EXIT%
