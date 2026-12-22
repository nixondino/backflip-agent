@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (echo Run setup.bat first. & pause & exit /b 1)
rem Install libraries only when requirements.txt has changed since last time.
fc /b requirements.txt .venv\installed.txt >nul 2>&1 && goto open
echo Backflip was updated. Installing what it needs, please wait...
.venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
copy /y requirements.txt .venv\installed.txt >nul
:open
start "" .venv\Scripts\pythonw.exe Backflip.pyw
