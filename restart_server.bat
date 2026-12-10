@echo off
chcp 65001 > nul
setlocal

rem 배치 파일이 위치한 프로젝트 폴더로 이동
cd /d "%~dp0" || (
    echo [오류] 프로젝트 폴더로 이동하지 못했습니다.
    set "RESULT=1"
    goto :finish
)

echo ============================================================
echo Christmas Player - FastAPI Server Restart
echo ============================================================

rem 기존 시작 및 종료 배치 파일 존재 여부 확인
if not exist "%~dp0end_server.bat" (
    echo [오류] end_server.bat 파일을 찾을 수 없습니다.
    set "RESULT=1"
    goto :finish
)
if not exist "%~dp0start_server.bat" (
    echo [오류] start_server.bat 파일을 찾을 수 없습니다.
    set "RESULT=1"
    goto :finish
)

echo.
echo [1/3] 기존 서버 종료
rem 종료 배치의 자동 닫기 대기를 생략하고 복귀
call "%~dp0end_server.bat" --no-wait

echo.
echo [2/3] 서버 포트 해제 확인
rem 서버가 완전히 종료되었는지 포트를 직접 확인
rem 최대 10초 동안 8000번 포트의 TCP 수신 상태 확인
powershell -NoProfile -Command "try { for ($i = 0; $i -le 10; $i++) { $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners(); if (-not ($listeners | Where-Object { $_.Port -eq 8000 })) { exit 0 }; if ($i -lt 10) { Start-Sleep -Seconds 1 } }; exit 1 } catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 (
    echo [오류] 8000번 포트가 해제되지 않았거나 포트 확인에 실패했습니다.
    echo 서버 시작을 중단합니다.
    set "RESULT=1"
    goto :finish
)

echo.
echo [3/3] 서버 시작
rem 시작 배치의 자동 닫기 대기를 생략하고 복귀
call "%~dp0start_server.bat" --no-wait
set "RESULT=%ERRORLEVEL%"
rem 재시작이 완료되거나 오류가 발생하면 3초 후 종료
:finish
echo.
echo 3초 후 창이 자동으로 닫힙니다.
timeout /t 3 /nobreak > nul
endlocal & exit /b %RESULT%
