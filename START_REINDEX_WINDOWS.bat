@echo off
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
  echo Run START_UI_WINDOWS.bat first to install dependencies.
  pause
  exit /b 1
)
.venv\Scripts\python.exe catalog_index.py
set "INDEX_EXIT=%ERRORLEVEL%"
echo Catalog: output\catalog.csv
pause
exit /b %INDEX_EXIT%
