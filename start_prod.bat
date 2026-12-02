@echo off
cd /d "%~dp0"
set APP_ENV=production
echo Starting IT Asset Management [PRODUCTION - Waitress WSGI] on http://0.0.0.0:8080 ...
python wsgi.py
pause
