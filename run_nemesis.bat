@echo off
title NEMESIS
cd /d "%~dp0"
python main.py %*
if errorlevel 1 (
    echo.
    echo Nemesis hit an error - check data\logs\nemesis.log
    pause
)
