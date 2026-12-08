@echo off
chcp 65001 >nul
rem NexLoad one-click installer (Windows).
rem
rem ASCII ONLY. cmd.exe parses a batch file with the OEM codepage that was in
rem effect when the file was opened, so CJK text here would mangle the lines
rem after it even with chcp above. All Chinese output comes from install.ps1,
rem which is saved as UTF-8 with BOM so PowerShell 5.1 decodes it correctly.
rem
rem Args are forwarded to install.ps1, e.g.:
rem   -Yes        install Python without asking
rem   -SkipDeps   only prepare Python + venv

setlocal
cd /d "%~dp0"

where powershell >nul 2>nul
if errorlevel 1 (
    echo [X] powershell.exe not found. Windows 10 or later is required.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\install.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
pause
exit /b %RC%