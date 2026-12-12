# STEP 10-4 프로토타입 통합 패치 — URL 전용 + 비밀번호 Quick Tunnel

## 이번 추가 패치 (로컬 고정 비밀번호 및 인증 유지)
- 기존 Prototype_Password_Tunnel_Patch 적용 상태에 추가로 덮어쓴다. 기존 UI, 재생 엔진, 백엔드, DB, BAT 파일 및 cloudflared 실행 파일은 수정하지 않는다.
- `tools/cloudflared/prototype_password.local`에 지정된 비밀번호를 사용한다. 해당 파일을 수정하면 다음 터널 실행부터 새 비밀번호가 적용된다. 최소 12자 검증은 유지한다. 파일은 평문이므로 개인 PC에서만 보관하고 ZIP 자체를 공유하거나 Git에 강제 추가하지 않는다. 중첩 .gitignore 규칙은 미추적 파일에만 적용된다.
- 비밀번호 입력/확인 절차는 제거하며 외부 접속 시작 Y/N 확인은 유지한다. 파일이 없거나 잘못된 경우 실행 중단한다.
- 브라우저 인증 쿠키 Max-Age 14일, Secure, HttpOnly, SameSite=Lax, Host 전용. 같은 터널 주소에서 쿠키가 보존된 경우 재방문 시 비밀번호 재입력이 필요 없다. 교차 출처 변경 요청은 기존 차단 유지. 쿠키의 14일은 브라우저 보존 기간이며 터널 재실행 시 토큰은 즉시 무효화한다. 새 Quick Tunnel 주소에는 이전 쿠키가 전송되지 않는다. 비밀번호는 유지되나 터널 재실행 뒤 최초 인증은 필요하다.
- 종료 시 터널과 원본 서버를 모두 종료한다. 이미 수행된 변경이나 기기에 다운로드된 데이터는 종료로 복구/회수되지 않는다.

## 적용 범위
- STEP10_4_Frontend_Integration_Patch 적용 상태 기준. 이전 Prototype_URL_Only_Patch 및 Prototype_Quick_Tunnel_Patch 별도 적용 불필요. 이미 적용했다면 이 패치로 덮어쓰기.
- URL 전용 패치의 player.js는 바이트 동일. 기존 API 공급자, HTML/CSS/폰트, 재생 엔진, API 45개, DB V5, start_server.bat, 루트 .gitignore 변경 없음.
- 기존 이메일 인증 대신 독립적인 Python 표준 라이브러리 기반 비밀번호 인증 프록시를 추가한다. Cloudflare는 임시 HTTPS 통로로 사용한다. 이메일, 계정, 도메인 구매 불필요. 기존 cloudflared.exe는 SHA256 검증 후 재사용.
- 추가/수정: tools/prototype_password_gateway.py, tools/start_prototype_tunnel.py, start_prototype_tunnel.bat(기존 통합 패치와 동일), tools/cloudflared/.gitignore, 두 신규 인증 검증 스크립트 및 문서. 기존 URL 전용 검증 스크립트/기록 보존.

## 실행
1. 기존 터널이 실행 중이라면 먼저 Ctrl+C로 종료. 기존 플레이어 탭을 닫고 프로젝트 루트에 ZIP을 압축 해제하여 덮어쓴다. 로컬에서 player.js를 수정한 경우에는 먼저 차이를 확인한다. 운영 DB 백업 권장.
2. 기존 start_server.bat 실행. http://127.0.0.1:8000/player/ 접속 확인. 이미 실행 중이면 중복 실행하지 않는다.
3. start_prototype_tunnel.bat 더블 클릭. 로컬 비밀번호 파일을 자동으로 읽는다(공백 없는 영문/숫자/기호 12~128자). 확인 질문에 Y 입력. 비밀번호는 콘솔에 표시하지 않으며 DB 및 명령행 인자에 넣지 않는다.
4. 첫 실행은 공식 Windows x64 cloudflared 2026.12.0 다운로드 및 SHA256 검사. 기존 검증된 실행 파일은 재사용한다. 별도 관리자 권한, 시스템 설치, 추가 Python 패키지 불필요.
5. 인증 프록시는 127.0.0.1의 임의 포트에서 시작되고, cloudflared는 그 포트에만 연결된다. 직접 8000번 포트를 공개하지 않는다. 콘솔에서 실제 trycloudflare.com 주소 확인 후 /player/를 붙인다.
6. 공유 전 새 시크릿 창에서 /player/가 비밀번호 화면인지, /api/songs 및 실제 /api/songs/{song_id}/audio가 인증 없이 401인지 확인. 잘못된 비밀번호가 거부되고 올바른 비밀번호로 페이지/음원/탐색이 작동하는지 확인한다. 인증 없이 데이터가 보이면 즉시 터널을 종료한다.
7. 친구에게 실제 URL과 비밀번호를 전달한다. Safari/Chrome에서 비밀번호를 한 번 입력하면 기존 플레이어가 표시된다. 이메일, 아이디, 설치 불필요. 비밀번호와 URL은 가능하면 별도 채널로 전달한다. 인증 상태는 해당 브라우저의 보안 쿠키로 최대 14일 유지된다(동일 터널 실행 및 동일 주소 기준).
8. 테스트 중 PC 절전 방지. 서버와 터널 실행창 유지, 플레이어는 친구 기기 한 대에서 조작. 종료 시 터널에서 Ctrl+C. 재실행 시 주소/인증 세션 변경, 로컬 비밀번호는 유지. 이전 인증 쿠키는 무효화.

## 보안 및 기술 범위
- 인증 전 API/음원/폰트/JS 등 차단. 인증 후 /player/, /api/, /fonts/만 전달. 프록시가 원본 로컬 서버에 HTTP 요청하며 인증 쿠키는 원본에 전달하지 않는다. Secure, HttpOnly, SameSite=Lax, no-store. 잘못된 비밀번호 60초 내 8회 시도 후 일시 제한(전체 접속 공통으로 다른 사용자도 일시 제한될 수 있음). 강한 임의 비밀번호 사용 권장.
- MP3 응답은 64KiB 단위로 전달하며 Range, If-Range, Content-Range, Accept-Ranges, HEAD를 지원한다. 요청 본문은 1MiB로 제한하며 현재 JSON 기반 UI 용도에 한정한다. 무제한 업로드, WebSocket, SSE 등 일반 목적 프록시가 아니다.
- 비밀번호를 아는 사람은 모든 플레이어 API의 권한을 갖는다. 역할 분리 없음. 신뢰할 수 있는 친구에게만 제공. 기존 LAN 접속은 별도이며 원본 서버의 방화벽/공유기 포트포워딩 설정을 변경하지 않는다. 원본 8000번 포트를 인터넷에 직접 열지 않는다.
- Cloudflare Quick Tunnel은 개발/테스트 용도, 가동률 보장 없음. Cloudflare 이용약관 및 음원 이용 권한 범위 내에서만 테스트한다. 음악 서비스의 상시 공개 용도로 사용하지 않는다. 프록시가 추가된 만큼 실제 처리량, CPU/RAM 및 모바일 백그라운드 성능은 실측 필요.
- Windows에서의 실행, 실제 Cloudflare 연결, 실제 브라우저 쿠키 전달, iPad 음원 재생/구간 탐색은 미검증. 로컬 HTTP 테스트는 모의 원본 서버를 사용했다. 기존 백엔드 및 UI 전체 회귀 테스트는 재실행하지 않았다.

## 공식 자료
- Quick Tunnel: https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/
- 릴리스: https://github.com/cloudflare/cloudflared/releases/tag/2026.12.0
- SHA256: d0e5ea55d46d0d28e5b55029f5a960b08751594634eb75e43652aeeb0082bcba
