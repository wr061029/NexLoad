@echo off
rem NexLoad launcher (Windows)
rem
rem Why .cmd instead of .ps1: PowerShell scripts here hit two extra obstacles
rem on a stock Windows box -- execution policy, and UTF-8 without BOM being
rem decoded with the ANSI codepage (which mangles non-ASCII text). A .cmd file
rem sidesteps both.
rem
rem Usage:
rem   scripts\run.cmd
rem   set NEXLOAD_PASSWORD=yourpassword && scripts\run.cmd
rem   scripts\run.cmd -Port 9000     (extra args are forwarded to uvicorn)

setlocal
chcp 65001 >nul
cd /d "%~dp0.."

if not exist "venv\Scripts\python.exe" (
    echo [!] venv not found. Create it first:
    echo     python -m venv venv
    echo     venv\Scripts\activate
    echo     pip install -e ".[dev]"
    exit /b 1
)

if not exist "web\dist\index.html" (
    echo [*] Frontend not built yet, building now...
    set "NPM=.tools\node\npm.cmd"
    if not exist ".tools\node\npm.cmd" set "NPM=npm"
    pushd web
    if not exist "node_modules" call "%NPM%" install
    call "%NPM%" run build
    popd
)

if "%NEXLOAD_PASSWORD%"=="" (
    echo [i] NEXLOAD_PASSWORD not set - a random password will be printed at startup.
)

if "%NEXLOAD_PORT%"=="" set "NEXLOAD_PORT=8388"
if "%NEXLOAD_BIND%"=="" set "NEXLOAD_BIND=127.0.0.1"

echo [*] Starting NexLoad on http://%NEXLOAD_BIND%:%NEXLOAD_PORT%
echo     (for LAN access set NEXLOAD_BIND=0.0.0.0)
echo.

"venv\Scripts\python.exe" -m uvicorn app.main:app --host %NEXLOAD_BIND% --port %NEXLOAD_PORT% --workers 1 %*

endlocal
