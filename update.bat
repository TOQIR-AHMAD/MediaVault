@echo off
rem Social sites change often. When a site stops working, run this first.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m pip install --upgrade gallery-dl "yt-dlp[default,curl-cffi]"
pause
