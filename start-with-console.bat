@echo off
rem Runs Post Scheduler in this window so you can see what it's doing (for troubleshooting).
rem Stop the background copy first (uninstall.bat, or end "pythonw.exe" in Task Manager).
cd /d "%~dp0"
".venv\Scripts\python.exe" run.py
pause
