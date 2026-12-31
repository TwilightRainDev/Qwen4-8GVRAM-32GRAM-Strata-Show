@echo off
rem Stop everything this model runs: the chat archive, the API server, the engine.
rem Matching on the command line catches the interpreter and any child it started.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$me='Qwen4-35B-A3B-UD-IQ4XS'; Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine -match 'chat-archive\.py|serve\.server' -and $_.CommandLine -match $me } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
taskkill /IM strata.exe /F >nul 2>&1
for %%P in (18210 18220) do for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%%P" ^| findstr LISTENING') do taskkill /PID %%p /F >nul 2>&1
echo Stopped the chat archive, the server and the engine.
exit /b 0
