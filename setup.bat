@echo off
cd /d "%~dp0"
echo === IT Asset Management - Clean Setup ===
if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo Created .env from .env.example
)
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -c "import app; print('Database & schema initialized successfully.')"
echo === Setup Complete ===
echo Run start_dev.bat for Development or start_prod.bat for Production.
pause
