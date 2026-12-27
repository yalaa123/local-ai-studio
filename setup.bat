@echo off
cd /d "%~dp0"
set "PY=..\ComfyUI\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
echo Setting up AI Studio. This downloads PySide6 and can take a few minutes.
"%PY%" -m venv .venv || goto fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto fail
echo.
echo Done. Now double-click "Start AI Studio.bat".
pause
exit /b 0
:fail
echo.
echo Setup failed. Check the error above.
pause
exit /b 1
