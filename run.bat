@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo  myAISky backend server
echo  Dashboard : http://127.0.0.1:8000/
echo  Weather   : http://127.0.0.1:8000/api/weather
echo  DB logs   : http://127.0.0.1:8000/api/weather/logs
echo  Stop      : Ctrl+C
echo ============================================================
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
pause
