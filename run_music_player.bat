@echo off
REM NEMESIS Music Player launcher — runs the standalone GUI player.
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "music_player.py"
) else if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "music_player.py"
) else (
    echo No virtual environment found. Run install_deps.bat first.
    pause
)
