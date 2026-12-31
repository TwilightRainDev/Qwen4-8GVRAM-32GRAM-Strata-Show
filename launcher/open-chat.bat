@echo off
rem Open the chat page. If the service is down, start it first and wait for the port.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$me = '%~dp0start-strata.bat'; if (-not (Get-NetTCPConnection -LocalPort 18210 -State Listen -ErrorAction SilentlyContinue)) { Start-Process -FilePath $me -WindowStyle Hidden; for ($i = 0; $i -lt 480; $i++) { Start-Sleep -Milliseconds 500; if (Get-NetTCPConnection -LocalPort 18210 -State Listen -ErrorAction SilentlyContinue) { break } } }; Start-Process 'http://127.0.0.1:18210/'"
