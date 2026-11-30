@echo off
REM Double-click on Windows to start StockSense at http://127.0.0.1:5050
REM Requires uv: https://docs.astral.sh/uv/  (Ctrl+C or close the window to stop)
cd /d "%~dp0.."
where uv >nul 2>nul || (echo Install uv first - see HOW_TO_RUN\README.md & pause & exit /b 1)
uv sync --frozen || (pause & exit /b 1)
start "" powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 180;$i++){try{Invoke-WebRequest -UseBasicParsing http://127.0.0.1:5050/health | Out-Null; break}catch{Start-Sleep 1}}; Start-Process http://127.0.0.1:5050/login"
uv run python scripts\run_mvp.py %*
pause
