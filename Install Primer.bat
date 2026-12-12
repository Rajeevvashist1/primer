@echo off
setlocal
cd /d "%~dp0"
title Primer setup
echo ==============================
echo   Primer - one-time setup
echo ==============================
echo.
echo [1/4] Looking for Python 3.10 or newer...
set "PYCMD="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PYCMD=py -3"
if not defined PYCMD (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 set "PYCMD=python"
)
if not defined PYCMD goto :nopython
echo       Found: %PYCMD%
echo.
echo [2/4] Creating a private Python environment...
if not exist ".venv\Scripts\python.exe" (
  %PYCMD% -m venv .venv
  if errorlevel 1 goto :fail
)
echo.
echo [3/4] Installing components (a few minutes the first time)...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :fail
echo.
echo [4/4] Creating the Primer icon...
powershell -NoProfile -ExecutionPolicy Bypass -File "tools\make_shortcut.ps1"
if errorlevel 1 echo       Could not create the icon. You can still open Primer with "Start Primer.bat".
echo.
echo Done! Primer is starting. Next time, use the Primer icon on your Desktop.
echo Keep this folder where it is; if you move it, run this setup again.
start "" ".venv\Scripts\pythonw.exe" -m primer gui
timeout /t 8 >nul
exit /b 0

:nopython
echo.
echo Python 3.10 or newer was not found.
echo 1. Download Python 3.12 from https://www.python.org/downloads/windows/
echo 2. In the installer, TICK "Add python.exe to PATH", then click Install.
echo 3. Run this file ("Install Primer.bat") again.
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:fail
echo.
echo Setup failed. Please read the messages above. Check your internet connection and run this file again.
pause
exit /b 1
