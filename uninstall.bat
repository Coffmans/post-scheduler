@echo off
rem Stops Post Scheduler and removes it from startup. Your posts in the data folder are kept.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
pause
