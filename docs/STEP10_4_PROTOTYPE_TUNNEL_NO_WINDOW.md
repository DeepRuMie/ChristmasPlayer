# STEP 10-4 터널 콘솔창 제거 패치

## 적용 기준
기존 Background Patch가 적용된 상태. 먼저 end_prototype_tunnel.bat으로 기존 터널을 정상 종료한 뒤 프로젝트 루트에 압축 해제 및 덮어쓰기. FastAPI 서버는 유지한다. 이전 Python 창을 직접 닫거나 전체 Python 프로세스를 강제 종료하지 않는다.

## 변경 범위
- tools/prototype_tunnel_lifecycle.py: Windows 워커 실행기를 현재 가상환경의 pythonw.exe로 변경하고 CREATE_NO_WINDOW 및 CREATE_NEW_PROCESS_GROUP 사용. DETACHED_PROCESS 제거. pythonw.exe가 없다면 오류를 표시하고 실행하지 않는다. 원본 서버 직접 공개로 대체하지 않는다.
- tests/frontend/test_prototype_tunnel_lifecycle.py: Windows 실행 옵션 및 실행기 누락 처리에 대한 모의 검증 2개 추가, 기존 시작 실패 검증에 실행 옵션 전달 확인 추가.
- 기존 BAT, 인증 정책, 로컬 비밀번호, 백엔드, 프론트엔드, DB, 음원, cloudflared 바이너리는 변경하지 않는다.

## 실행 및 검증
1. start_prototype_tunnel.bat 실행. 정상 실행 시 기존과 같이 주소 발급 및 비인증 차단 확인 후 3초 뒤 창 종료. 워커는 콘솔 없이 유지되어야 한다.
2. tools/cloudflared/prototype_tunnel_url.txt의 새 주소 확인. 시작 전후에 다른 Python 프로세스 창이 남아 있는지 확인.
3. 외부 주소에서 로그인 및 재생 확인. 새 터널은 새 주소와 인증 쿠키가 필요하다.
4. end_prototype_tunnel.bat 실행. 터널과 워커 종료 및 로컬 FastAPI 유지 확인.
5. 429 응답은 Cloudflare 발급 문제이며 이 패치는 해결하지 않는다. 실제 Windows 콘솔 생성 및 외부 연결은 사용자 PC에서 검증해야 한다.

## 테스트
Linux 개발 환경에서 기존 36개 및 신규 2개, 총 38개 통과. Windows 실행기 선택과 플래그는 모의 검증이다. 실제 Windows의 pythonw 및 Cloudflare 연결을 실행하지 않았다.
