# STEP 10-4 프로토타입 고정 연결 주소

## 적용
기존 Origin Fix 패치 위에 적용한다. 추가 파일만 포함하며 기존 BAT, 프론트엔드, 백엔드, DB, 비밀번호, 터널 설정을 수정하지 않는다. 실행 중인 터널을 종료할 필요도 없다.

## 최초 등록
1. 기존 서버 및 터널이 실행 중인지 확인한다.
2. 프로젝트 루트의 `create_prototype_pages.bat`를 실행한다. 기존 공개 주소의 비인증 API 차단 및 로그인 화면을 검사한다.
3. `tools\\cloudflared\\prototype_tunnel_pages.zip`이 생성된다. 이 ZIP만 업로드한다. 소스 패치 ZIP 또는 프로젝트 전체를 업로드하지 않는다.
4. https://dash.cloudflare.com/ 에 접속하여 무료 계정으로 로그인한다. Workers & Pages에서 Pages의 Direct Upload(Drag and drop)를 선택한다. 프로젝트 이름은 `jjby-xmas`를 지정한다. 이미 사용 중이면 다른 이름을 할당받을 수 있다. 도메인 구매 또는 유료 플랜 활성화는 필요하지 않다.
5. 생성된 ZIP을 업로드하고 배포한다. 실제 발급된 pages.dev 주소를 확인한다. 예: https://jjby-xmas.pages.dev/
6. 시크릿 창에서 고정 주소를 접속하여 임시 주소의 기존 로그인 화면으로 이동하는지, 비인증 /api/songs가 401인지 확인한다.

## 터널 재시작
동일한 터널을 실행하는 동안 재배포하지 않는다. 주소가 바뀌면 BAT를 다시 실행하여 같은 Pages 프로젝트에 새 Production deployment로 ZIP을 올린다. Preview deployment는 고정 주소를 갱신하지 않는다. 이 단계는 아직 자동화되지 않았다. 계정 생성과 실제 이름 확보 이후 자동 배포를 별도 검토한다. 자동화를 위해 자격 증명을 채팅에 전달하지 않는다.

## 종료
`end_prototype_tunnel.bat`으로 터널을 종료하면 기존 서버를 외부에서 이용할 수 없다. Pages는 계속 존재하고 이전 주소로 연결되므로 필요하면 `create_prototype_pages.bat --offline`을 실행하고 새 ZIP을 Production으로 배포한다. 생성 실패 시 기존 ZIP을 재사용하지 않는다. 연결 주소는 공개 정보이며 인증은 기존 게이트웨이에서 수행된다. Quick Tunnel 주소가 바뀌면 쿠키가 새 호스트로 이전되지 않는다.

## 한계
Cloudflare Pages는 302 연결만 제공한다. 플레이어의 주소창은 실제 trycloudflare.com 주소로 바뀐다. 실제 Cloudflare 계정에 접속하거나 프로젝트를 생성하지 않았다. Windows BAT, 실제 Pages 업로드, 외부 이동 검증은 사용자 PC에서 실시한다. 기존 재생 복구 정책은 이번 패치에서 변경하지 않았다.

공식 문서: https://developers.cloudflare.com/pages/get-started/direct-upload/ 및 https://developers.cloudflare.com/pages/configuration/redirects/
