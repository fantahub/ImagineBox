@echo off
setlocal
where python >nul 2>nul
if not errorlevel 1 (
    python -B "%~dp0dashboard\server.py" --open
    exit /b %errorlevel%
)
py -3 -B "%~dp0dashboard\server.py" --open
if errorlevel 1 pause
