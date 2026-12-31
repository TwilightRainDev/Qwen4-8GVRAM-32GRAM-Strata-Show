@echo off
rem The chat archive proxy, started with no window by launch-hidden.vbs.
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
rem The port opens only once the engine reports loaded, so a reachable port means ready.
set STRATA_ARCHIVE_WAIT_S=300
for %%I in ("%~dp0..") do set "ROOT=%%~fI\"
cd /d "%ROOT%"
"%ROOT%bench\venv-win\Scripts\python.exe" "%ROOT%tools\chat-archive.py" >> "%ROOT%logs\chat-archive.log" 2>&1
