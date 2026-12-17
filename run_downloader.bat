@echo off
REM NEMESIS Media Downloader launcher - runs the standalone download GUI.
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "downloader_app.py"
) else if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "downloader_app.py"
) else (
    echo No virtual environment found. Run install_deps.bat first.
    pause
)
