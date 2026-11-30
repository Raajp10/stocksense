@echo off
REM StockSense class demo, one click (Windows): double-click this file.
REM Fresh demo store dated today, starts the app, opens the browser and the bills folder.
cd /d "%~dp0.."
title StockSense demo
where uv >nul 2>nul || (echo uv is not installed. See HOW_TO_RUN\README.md & pause & exit /b 1)
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set DAY=%%i
set DATABASE_URL=sqlite:///demo-%DAY%.db
echo Preparing (first run downloads packages, about 1-2 minutes)...
uv sync --frozen -q || (pause & exit /b 1)
uv run python scripts\run_mvp.py --check >nul || (pause & exit /b 1)
echo.
echo   Open:   http://127.0.0.1:5050
echo   Owner:  owner@stocksense.test
echo   Staff:  staff@stocksense.test
echo   Passwords (from .env):
findstr /b "DEMO_OWNER_PASSWORD DEMO_STAFF_PASSWORD" .env
echo   Demo bills: DEMO\bills    Script: DEMO\DEMO_SCRIPT.md
echo   Keep this window open. Press Ctrl+C to stop.
start "" powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 180;$i++){try{Invoke-WebRequest -UseBasicParsing http://127.0.0.1:5050/health | Out-Null; break}catch{Start-Sleep 1}}; Start-Process http://127.0.0.1:5050/login; Start-Process explorer.exe DEMO\bills"
uv run python scripts\run_mvp.py --port 5050
pause
