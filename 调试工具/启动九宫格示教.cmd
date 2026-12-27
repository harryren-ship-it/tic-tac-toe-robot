@echo off
cd /d "%~dp0.." || exit /b 1
if exist ".venv\Scripts\python.exe" set "PATH=%CD%\.venv\Scripts;%PATH%"
python -B -m pc.home_cal --board
if errorlevel 1 pause
