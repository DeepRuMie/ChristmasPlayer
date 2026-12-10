
@echo off
chcp 65001 > nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo Christmas Player - FastAPI Server Shutdown
echo ============================================================
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0end_server.ps1"
set "RESULT=%ERRORLEVEL%"

rem 재시작 배치에서 호출된 경우 대기 없이 복귀
if /i "%~1"=="--no-wait" goto :finish

echo.
echo 3초 후 창이 자동으로 닫힙니다.
timeout /t 3 /nobreak > nul

:finish
endlocal & exit /b %RESULT%
