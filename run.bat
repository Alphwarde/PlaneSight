@echo off
rem PlaneSight launcher for Windows.
rem Finds Python 3.10+ (offers to install it with winget if missing), then runs run.py,
rem which installs the Python libraries automatically on first start.
setlocal EnableExtensions
cd /d "%~dp0"

set "PYCMD="
for %%C in ("py -3" "python" "python3") do (
    if not defined PYCMD (
        %%~C -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PYCMD=%%~C"
    )
)

if not defined PYCMD (
    echo Python 3.10 or newer was not found.
    where winget >nul 2>nul
    if errorlevel 1 (
        echo Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^) and run this file again.
        pause
        exit /b 1
    )
    choice /m "Install Python 3.12 now using winget"
    if errorlevel 2 exit /b 1
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    echo.
    echo Python was installed. Close this window and run run.bat again so the new PATH is picked up.
    pause
    exit /b 0
)

%PYCMD% run.py %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo PlaneSight exited with code %RC%.
    pause
)
exit /b %RC%
