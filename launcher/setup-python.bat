@echo off
rem Build bench\venv-win on this PC from bench\strata-terminal\requirements.txt.
set "PS=powershell"
where pwsh >nul 2>nul
if not errorlevel 1 set "PS=pwsh"
"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-python.ps1" %*
if errorlevel 1 pause
