@echo off
chcp 65001 >nul
rem NexLoad startup wrapper (Windows).
rem
rem ASCII ONLY. cmd.exe parses a batch file with the OEM codepage that was in
rem effect when the file was opened, so CJK text here mangles the following
rem lines even after chcp (we hit exactly that: "setlocal" got swallowed).
rem Chinese prompts therefore live in scripts\msg\*.txt and are printed with
rem `type`, which does respect chcp; the rest comes from install.ps1 (UTF-8+DOM).
rem
rem Usage: double-click. Args are forwarded to scripts\run.cmd.

setlocal
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    type "scripts\msg\need-install.txt"
    pause
    exit /b 1
)

call "scripts\run.cmd" %*