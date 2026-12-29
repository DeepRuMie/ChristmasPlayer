@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call restart_server.bat
if errorlevel 1 goto fail
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $url='http://127.0.0.1:8000'; $path='/api/my-playlists'; for($i=0;$i -lt 15;$i++){try{$spec=Invoke-RestMethod ($url+'/openapi.json') -TimeoutSec 3; break}catch{Start-Sleep 1}}; if(!$spec){throw 'SERVER OFFLINE'}; $routes=$spec.paths.$path; if(!$routes.get -or !$routes.post){throw 'MISSING GET/POST /api/my-playlists'}; $r=Invoke-WebRequest -UseBasicParsing ($url+$path) -TimeoutSec 10; if(!([string]$r.Content).TrimStart().StartsWith('[')){throw 'INVALID RESPONSE'}; Write-Host '[OK] GET 200 / POST registered';"
if errorlevel 1 goto fail
start "" "http://127.0.0.1:8000/player/"
pause
exit /b 0
:fail
echo [FAILED] Check server output.
pause
exit /b 1
