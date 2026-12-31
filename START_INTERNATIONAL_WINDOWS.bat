@echo off
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
if errorlevel 1 goto fail
.venv\Scripts\python.exe -c "import pymupdf, numpy, PIL, defusedxml, openpyxl, xlrd, docx, odf, truststore, lxml.html"
if errorlevel 1 (
 .venv\Scripts\python.exe -m pip install -r requirements.txt
 if errorlevel 1 goto fail
)
.venv\Scripts\python.exe ocr_support.py
.venv\Scripts\python.exe local_ui.py --international
:fail
pause
