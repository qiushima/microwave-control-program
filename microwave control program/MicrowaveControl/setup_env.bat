@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto dependencies
where py >nul 2>&1
if errorlevel 1 goto usepython
py -3.12 -m venv ".venv"
if not errorlevel 1 goto dependencies
py -3 -m venv ".venv"
if not errorlevel 1 goto dependencies
:usepython
if exist "%USERPROFILE%\miniconda3\envs\magnet\python.exe" (
 "%USERPROFILE%\miniconda3\envs\magnet\python.exe" -m venv ".venv"
 if not errorlevel 1 goto dependencies
)
python -m venv ".venv"
if errorlevel 1 goto failed
:dependencies
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.prefix != sys.base_prefix and sys.version_info >= (3,11) and sys.maxsize > 2**32 else 1)"
if errorlevel 1 goto failed
if exist ".venv\microwave.ready" exit /b 0
".venv\Scripts\python.exe" -m pip --isolated --require-virtualenv install -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -c "import PySide6.QtWidgets,pyqtgraph,pyvisa,numpy,scipy,pandas,h5py"
if errorlevel 1 goto failed
echo Installed> ".venv\microwave.ready"
exit /b 0
:failed
echo Setup failed. Check the messages above. Use 64-bit Python 3.12 and an internet connection.
exit /b 1
