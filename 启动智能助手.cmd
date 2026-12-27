@echo off
cd /d "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" set "PATH=%CD%\.venv\Scripts;%PATH%"
python -B -m pc.robot_ui --agent
if errorlevel 1 pause
