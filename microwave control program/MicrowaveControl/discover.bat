@echo off
setlocal
cd /d "%~dp0"
call setup_env.bat
if errorlevel 1 goto end
".venv\Scripts\python.exe" tools\discover_instruments.py --folder ".."
:end
pause
