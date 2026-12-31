@echo off
rem The API server, started with no window by launch-hidden.vbs. Logs go to logs\server-console.log.
for %%I in ("%~dp0..") do set "ROOT=%%~fI\"
cd /d "%ROOT%bench\strata-terminal"
rem PYTHONHOME must stay unset: setting it breaks the venv's stdlib and sys.prefix.
set "PYTHONHOME="
"%ROOT%bench\venv-win\Scripts\python.exe" -m serve.server --engine strata --config "%ROOT%strata-serve.json" --port 18220 >> "%ROOT%logs\server-console.log" 2>&1
