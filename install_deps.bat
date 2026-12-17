@echo off
title NEMESIS - Install dependencies
cd /d "%~dp0"
echo Installing NEMESIS dependencies (this may take a minute)...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
echo.
echo Done. Run Nemesis with:  run_nemesis.bat
pause
