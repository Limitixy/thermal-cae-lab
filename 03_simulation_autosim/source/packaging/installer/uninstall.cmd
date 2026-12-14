@echo off
setlocal
rem Run the uninstaller from %TEMP% so this folder can be deleted afterwards.
set "T=%TEMP%\AutoSim-uninstall.ps1"
copy /y "%~dp0uninstall.ps1" "%T%" >nul 2>&1
if errorlevel 1 (
    echo Cannot prepare the uninstaller.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%T%" -Target "%~dp0."
del "%T%" >nul 2>&1
endlocal
