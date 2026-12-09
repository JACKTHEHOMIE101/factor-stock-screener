@echo off
rem Runs the screener and tracker once (the same thing the scheduled task does).
cd /d "%~dp0"
".venv\Scripts\python.exe" daily.py
pause
