@echo off
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
 py -3 -m venv .venv
 if errorlevel 1 goto fail
)
.venv\Scripts\python.exe -c "import pymupdf, numpy, PIL, defusedxml, openpyxl, xlrd, docx, odf"
if errorlevel 1 (
 .venv\Scripts\python.exe -m pip install -r requirements.txt
 if errorlevel 1 goto fail
)
.venv\Scripts\python.exe collector_service.py --request offline --wait %*
set "RUN_EXIT=%errorlevel%"
echo Exit code: %RUN_EXIT%
echo Results: output\report.json and output\candidates.csv
echo Archive replay: output\archive_report.json and output\archive_candidates.csv
echo Archive inventory: output\archive_index.json
pause
exit /b %RUN_EXIT%
:fail
echo Setup failed. Check Python and dependency installation.
pause
exit /b 1

