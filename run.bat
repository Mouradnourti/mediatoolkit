@echo off
title MediaToolkit
cd /d "%~dp0"
python main.py
if errorlevel 1 (
    echo.
    echo Something went wrong. Make sure you ran install.bat first.
    pause
)
