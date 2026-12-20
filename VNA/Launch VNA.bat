@echo off
setlocal
cd /d "%~dp0"
set "PY=..\MicrowaveControl\MicrowaveControl\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=..\microwave control program\MicrowaveControl\.venv\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" viewer.py
if errorlevel 1 pause
