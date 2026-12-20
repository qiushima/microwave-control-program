@echo off
setlocal
cd /d "%~dp0MicrowaveControl"
if errorlevel 1 exit /b 1
call launch.bat
