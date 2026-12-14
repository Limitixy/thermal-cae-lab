@echo off
setlocal
rem Entry point run by the 7-Zip SFX installer (files are already extracted next to this script).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if errorlevel 1 (
    echo.
    echo AutoSim installation failed. See the messages above.
    pause
    exit /b 1
)
endlocal
