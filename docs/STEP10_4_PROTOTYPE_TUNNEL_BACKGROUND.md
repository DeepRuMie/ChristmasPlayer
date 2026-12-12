# STEP 10-4 프로토타입 터널 백그라운드 실행

## 적용 기준

Password Tunnel 패치와 Password Persistence 패치가 적용된 상태를 기준으로 한다. 이번 ZIP에는 기존 비밀번호 설정, cloudflared.exe, 인증 프록시, 운영 서버, 프론트엔드, DB를 포함하지 않는다. 기존 비밀번호와 14일 인증 쿠키 설정은 그대로 유지한다.

## 적용 및 실행

1. 이전 방식으로 실행 중인 터널 콘솔에서 Ctrl+C로 종료한다. 이전 방식의 터널은 새 종료 도구의 관리 대상이 아니다.
2. 프로젝트 루트에 ZIP을 해제하여 파일을 덮어쓴다. 기존 FastAPI는 종료할 필요가 없다.
3. start_server.bat으로 기존 서버를 실행한 상태에서 start_prototype_tunnel.bat을 더블 클릭한다.
4. 비밀번호 설정 파일을 읽고, 별도의 Y/N 확인 없이 인증 프록시 및 cloudflared를 백그라운드에서 실행한다. 공식 바이너리 무결성 검사와 기존 서버 정체성 검사는 유지한다.
5. 등록 로그와 발급 주소를 확인한 뒤 외부 HTTPS 주소의 /api/songs 인증 차단(401 및 응답 본문) 및 /player/ 로그인 화면(200 및 비밀번호 입력 요소)을 검사한다. 성공한 경우에만 접속 주소를 표시, 파일 저장 및 클립보드 복사를 시도하고 3초 후 BAT가 종료된다. 실패하면 오류를 표시하고 키 입력을 기다린다. 클립보드 복사에 실패해도 주소 파일은 남는다.
6. 주소는 tools/cloudflared/prototype_tunnel_url.txt에서 다시 확인할 수 있다. 이미 실행 중인 경우 start_prototype_tunnel.bat을 재실행해도 기존 터널을 재사용한다.
7. end_prototype_tunnel.bat으로 종료한다. 자신의 실행 식별자에 해당하는 워커에게 종료 요청을 전달하여 그 워커가 소유한 cloudflared와 프록시를 종료한다. 기존 FastAPI 및 다른 프로세스는 종료하지 않는다. 성공 시 주소 파일을 제거하고 3초 뒤 창을 닫는다.
8. 전체 서비스를 종료할 경우 end_prototype_tunnel.bat을 먼저 실행하고 이후 기존 end_server.bat을 실행한다.

## 로그 및 관리

- tools/cloudflared/prototype_tunnel.log: 현재/직전 실행의 cloudflared 출력. 실행마다 덮어쓴다.
- tools/cloudflared/prototype_tunnel_state.json: 실행 식별자 및 상태.
- tools/cloudflared/prototype_tunnel_stop.json 및 잠금 파일: 내부 제어용. 실행 중 삭제하거나 수정하지 않는다.
- 모두 Git 제외 대상. 비밀번호는 기존 로컬 설정 파일에만 저장되고 새 패치에 포함하지 않는다.
- Quick Tunnel 주소 및 인증 토큰은 터널 재시작 시 변경되므로 재인증 필요.
- 인증되지 않은 API 요청이 200인 경우 터널 종료 요청을 전송한다. 시작 검사는 외부 연결과 비인증 차단을 확인하는 것이며 실제 인증 성공, 재생 및 iPad 검증을 대신하지 않는다.
- Windows 실제 콘솔 분리, BAT 종료, 클립보드 및 실제 Cloudflare 연결은 사용자 PC에서 검증해야 한다. Linux에서는 실제 로컬 자식 프로세스 및 모의 공개 응답으로 검증했다.
- 비정상 강제 종료 시 이전 주소 파일이 남거나 cloudflared가 남을 수 있다. 인증 프록시가 사라지면 원본 FastAPI로 우회 연결하지 않으므로 접근은 실패한다. 정상 종료는 전용 BAT를 이용한다. 기존 포그라운드 실행 또는 다른 프로젝트의 터널은 새 도구의 종료 대상이 아니다.
