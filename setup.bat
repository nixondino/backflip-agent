@echo off
cd /d "%~dp0"
py -3.12 -m venv .venv || (echo Python 3.12 was not found. Install it from python.org, then run this again. & pause & exit /b 1)
.venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
copy /y requirements.txt .venv\installed.txt >nul
if not exist .env copy .env.example .env >nul
echo.
echo Done. Now double-click shortcut.bat to put Backflip on your desktop.
pause
