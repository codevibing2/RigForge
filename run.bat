@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "PY_CMD="
where py >nul 2>&1
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info[0] == 3 else 1)" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3"
)

if not defined PY_CMD (
    where python3 >nul 2>&1
    if not errorlevel 1 (
        python3 -c "import sys; raise SystemExit(0 if sys.version_info[0] == 3 else 1)" >nul 2>&1
        if not errorlevel 1 set "PY_CMD=python3"
    )
)

if not defined PY_CMD (
    where python >nul 2>&1
    if not errorlevel 1 (
        python -c "import sys; raise SystemExit(0 if sys.version_info[0] == 3 else 1)" >nul 2>&1
        if not errorlevel 1 set "PY_CMD=python"
    )
)

if not defined PY_CMD (
    echo [RigForge] Python 3.8+ was not found on this PC.
    echo.
    echo Install it from: https://www.python.org/downloads/windows/
    echo Or run:          winget install -e --id Python.Python.3.12
    echo.
    echo Make sure to check "Add python.exe to PATH" during setup.
    pause
    exit /b 1
)

%PY_CMD% app.py --open %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [RigForge] Exited with code %RC%.
    pause
)
exit /b %RC%
