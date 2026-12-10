@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
    echo Existing project virtual environment not found.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -X utf8 "tools\start_prototype_tunnel.py" --stop
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="0" (
    timeout /t 3 /nobreak >nul
) else (
    pause
)
exit /b %RESULT%
