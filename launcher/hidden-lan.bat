@echo off
rem The outward layer: only ever started by the launcher menu, after you answer yes.
rem Same chat-archive.py as the inward layer, different port and mode; the key comes
rem from the menu through the environment (STRATA_LAN_KEY) and is never written here.
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set STRATA_ARCHIVE_HOST=0.0.0.0
set STRATA_ARCHIVE_PORT=18211
set STRATA_ARCHIVE_API_ONLY=1
for %%I in ("%~dp0..") do set "ROOT=%%~fI\"
cd /d "%ROOT%"
"%ROOT%bench\venv-win\Scripts\python.exe" "%ROOT%tools\chat-archive.py" >> "%ROOT%logs\lan-api.log" 2>&1
