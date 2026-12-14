@echo off
rem AutoSim fallback launcher. The recommended launcher is AutoSim.vbs
rem (no console at all); Windows always flashes a console for a .bat file.
setlocal
cd /d "%~dp0"
if exist "%~dp0AutoSim.vbs" (
    start "" wscript.exe //nologo "%~dp0AutoSim.vbs"
    exit /b 0
)
set "PYW=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"
if exist "%PYW%" (
    start "" "%PYW%" "%~dp0AutoSim.pyw"
    exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0AutoSim.pyw"
    exit /b 0
)
echo pythonw.exe not found. Install Python 3.10+ or double-click AutoSim.pyw.
pause
