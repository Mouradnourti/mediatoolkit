@echo off
title MediaToolkit Installer
color 0A
cd /d "%~dp0"
echo ============================================
echo       MediaToolkit - Installer
echo ============================================
echo.

REM Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python from https://python.org
    echo Make sure to check "Add Python to PATH" during install.
    echo.
    pause
    exit /b 1
)

echo [OK] Python found:
python --version
echo.

REM Install Python packages
echo [1/2] Installing Python packages...
echo This may take a few minutes...
echo.
pip install --upgrade pip >nul 2>&1
pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Could not install the Python packages. Check your internet connection.
    pause
    exit /b 1
)

echo.
echo [2/2] Setting up ffmpeg...

REM Check if ffmpeg already exists
if exist "ffmpeg\ffmpeg.exe" (
    echo [OK] ffmpeg already installed.
    goto :done
)

REM Try winget first
winget --version >nul 2>&1
if not errorlevel 1 (
    echo Downloading ffmpeg via winget...
    winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements >nul 2>&1
    where ffmpeg >nul 2>&1
    if not errorlevel 1 (
        echo [OK] ffmpeg installed via winget.
        goto :done
    )
)

REM Manual download as fallback
echo Downloading ffmpeg (this may take a minute)...
mkdir ffmpeg 2>nul
curl -L -o ffmpeg\ffmpeg-release.zip https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip 2>nul
if exist "ffmpeg\ffmpeg-release.zip" (
    echo Extracting ffmpeg...
    cd ffmpeg
    tar -xf ffmpeg-release.zip 2>nul
    if exist "ffmpeg-master-latest-win64-gpl\bin\ffmpeg.exe" (
        move "ffmpeg-master-latest-win64-gpl\bin\ffmpeg.exe" . >nul
        move "ffmpeg-master-latest-win64-gpl\bin\ffprobe.exe" . >nul
    )
    rmdir /s /q ffmpeg-master-latest-win64-gpl 2>nul
    del ffmpeg-release.zip 2>nul
    cd ..
    echo [OK] ffmpeg downloaded.
) else (
    echo [WARNING] Could not download ffmpeg automatically.
    echo The app will still work for downloads, but video conversion
    echo and some audio features need ffmpeg.
    echo You can install it manually: https://ffmpeg.org/download.html
)

:done
echo.
echo ============================================
echo   Installation complete!
echo.
echo   To run the app: double-click run.bat
echo   Or: python main.py
echo ============================================
echo.
pause
