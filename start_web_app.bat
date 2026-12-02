@echo off
cd /d "%~dp0"
echo Starting IT Asset Management Web Portal on http://127.0.0.1:8080 ...
start "" "http://127.0.0.1:8080"
python app.py
pause
