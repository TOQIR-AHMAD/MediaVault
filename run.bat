@echo off
rem Starts MediaVault. The first run creates .venv and installs everything.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo First run: installing MediaVault...
  python -m venv .venv || goto :error
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :error
)

echo.
echo MediaVault is running at http://127.0.0.1:8000   (press Ctrl+C to stop)
echo.
start "" "http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
goto :eof

:error
echo.
echo Setup failed. Make sure Python 3.10 or newer is installed and on PATH.
pause
