@echo off
setlocal
cd /d "%~dp0\.."

echo === RigForge Standalone Windows Build (zero-Python bundle) ===
python -m pip install --upgrade pyinstaller
if errorlevel 1 (
    echo Failed to install PyInstaller. Make sure Python 3.8+ is installed.
    exit /b 1
)

python -m PyInstaller --noconfirm --clean packaging\rigforge.spec
if errorlevel 1 (
    echo PyInstaller build failed.
    exit /b 1
)

echo.
echo Built standalone executable: dist\RigForge-Standalone.exe
endlocal
