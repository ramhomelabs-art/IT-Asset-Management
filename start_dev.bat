@echo off
cd /d "%~dp0"
set APP_ENV=development
echo Starting IT Asset Management [DEVELOPMENT] on http://127.0.0.1:8080 ...
start "" "http://127.0.0.1:8080"
python app.py
pause
