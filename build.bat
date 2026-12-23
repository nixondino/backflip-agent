@echo off
cd /d "%~dp0"
echo Making Backflip.exe. This takes a few minutes. Please keep this window open.
echo.
if not exist .venv\Scripts\python.exe (echo Run setup.bat first. & goto failed)
.venv\Scripts\python -m pip install --disable-pip-version-check -q -r requirements.txt -r requirements-build.txt || goto failed
copy /y requirements.txt .venv\installed.txt >nul
.venv\Scripts\python -m PyInstaller --noconfirm --clean --log-level WARN --windowed --name Backflip ^
  --icon "%~dp0assets\backflip.ico" --add-data "%~dp0assets\backflip.ico;assets" --contents-directory app ^
  --distpath build\out --workpath build\work --specpath build --paths . Backflip.pyw || goto failed
rem The program goes next to config.yaml and .env, so the settings, keys, logs and notes stay where they are.
copy /y build\out\Backflip\Backflip.exe . >nul || (echo Close Backflip, then run this again. & goto failed)
robocopy build\out\Backflip\app app /mir /njh /njs /ndl /nfl /np >nul
if errorlevel 8 (echo Close Backflip, then run this again. & goto failed)
echo Done. Double-click Backflip.exe to open Backflip.
echo.
choice /m "Put a Backflip shortcut on your desktop"
if errorlevel 2 exit /b 0
powershell -NoProfile -Command "$s = New-Object -ComObject WScript.Shell; $l = $s.CreateShortcut($s.SpecialFolders('Desktop') + '\Backflip.lnk'); $l.TargetPath = \"$pwd\Backflip.exe\"; $l.WorkingDirectory = \"$pwd\"; $l.Save()" || goto failed
echo The shortcut is on your desktop.
pause
exit /b 0
:failed
echo.
echo Backflip.exe was not made. The reason is above.
pause
exit /b 1
