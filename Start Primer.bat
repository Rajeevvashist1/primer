@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Primer is not set up yet. Running the setup first...
  call "Install Primer.bat"
  exit /b
)
start "" ".venv\Scripts\pythonw.exe" -m primer gui
