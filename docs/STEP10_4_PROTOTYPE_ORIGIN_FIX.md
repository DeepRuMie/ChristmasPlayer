# STEP 10-4 프로토타입 로그인 출처 검증 오류 수정

## 원인
기존 인증 프록시가 모든 응답에 `Referrer-Policy: no-referrer`를 지정한다. Fetch 규격상 일반 HTML 폼 POST에서 Origin 값이 null로 직렬화될 수 있다. 기존 same_origin()은 명시적 null을 거부하므로 비밀번호를 확인하기 전 403 Cross-origin request blocked가 발생한다. 로컬 HTTP 테스트에서 Origin: null을 보내 동일한 응답을 재현했다. 사용자 PC의 실제 요청 헤더는 아직 직접 확인하지 않았다.

## 수정
`tools/prototype_password_gateway.py`의 headers_common()에서 Referrer-Policy를 same-origin으로 변경한다. 동일 출처 요청은 정상적인 Origin을 유지하고 다른 출처에는 Referer를 보내지 않는다. same_origin(), 비밀번호 검증, 실패 제한, 쿠키, 오디오 전송 및 백엔드/프론트엔드는 변경하지 않는다.

## 적용
1. end_prototype_tunnel.bat 실행 후 종료 확인.
2. 프로젝트 최상위에 패치 ZIP 압축 해제 및 덮어쓰기.
3. start_prototype_tunnel.bat 실행. 기존 FastAPI는 유지 가능.
4. tools/cloudflared/prototype_tunnel_url.txt의 새 주소로 접속. 정상 비밀번호로 인증한다. 이전 주소는 재사용하지 않는다.
5. 별도의 비인증 시크릿 창에서 /api/songs가 401인지 확인한다.

## 검증
기존 38개와 신규 3개, 총 41개 자동 테스트 통과. 실제 로컬 HTTP 요청 및 모의 원본 서버/외부 응답을 이용했다. Chromium 실기 브라우저 시험은 개발 환경의 URL 접근 정책(ERR_BLOCKED_BY_ADMINISTRATOR)으로 실행할 수 없었다. 실제 Cloudflare와 사용자 Chrome/iPad의 로그인은 사용자 PC에서 검증해야 한다. 문제 지속 시 개발자 도구 Network의 로그인 POST에서 Origin, Host 또는 :authority, Sec-Fetch-Site, 상태 코드를 확인한다. 비밀번호, 쿠키 및 폼 데이터는 공유하지 않는다.

참고: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Referrer-Policy
