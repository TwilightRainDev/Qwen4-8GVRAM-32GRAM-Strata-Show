@echo off
rem Start the Strata server and the chat archive with no visible window, then return at once.
rem launch-hidden.vbs does the hiding; the menu judges success by port 18210, which the archive binds.
for %%I in ("%~dp0..") do set "ROOT=%%~fI\"
cd /d "%ROOT%"
if not exist "%ROOT%logs" mkdir "%ROOT%logs"
if not exist "%ROOT%bench\venv-win\Scripts\python.exe" (
  echo [error] python not found under bench\venv-win - run launcher\setup-python.bat first
  exit /b 1
)
if not exist "%ROOT%serve-config.template.json" (
  echo [error] template not found: serve-config.template.json
  exit /b 1
)
"%ROOT%bench\venv-win\Scripts\python.exe" -B -X utf8 "%ROOT%tools\render-config.py" >> "%ROOT%logs\server-console.log" 2>&1
if errorlevel 1 exit /b 1
start "" /B wscript //B //Nologo "%~dp0launch-hidden.vbs"
exit /b 0
