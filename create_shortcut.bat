@echo off
title Create Desktop Shortcut
echo Creating desktop shortcut for MediaToolkit...

set "SCRIPT_DIR=%~dp0"
set "SHORTCUT=%USERPROFILE%\Desktop\MediaToolkit.lnk"

powershell -NoProfile -Command ^
  "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT%'); $s.TargetPath = '%SCRIPT_DIR%run.bat'; $s.WorkingDirectory = '%SCRIPT_DIR%'; $s.Description = 'MediaToolkit - Media Downloader and Toolkit'; $s.Save()"

if exist "%SHORTCUT%" (
    echo [OK] Shortcut created on Desktop!
) else (
    echo [ERROR] Could not create shortcut.
)
echo.
pause
