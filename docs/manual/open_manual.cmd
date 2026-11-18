@echo off
cd /d "%~dp0"
"..\..\.venv\Scripts\python.exe" -X utf8 build_manual.py
start "" "%~dp0index.html"
