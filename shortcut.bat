@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (echo Run setup.bat first. & pause & exit /b 1)
.venv\Scripts\python -m src.shortcut || (echo The shortcut was not made. The reason is above. & pause & exit /b 1)
echo Double-click Backflip on your desktop to open it.
pause
