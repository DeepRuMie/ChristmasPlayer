# STEP 10-4 — 단일 재생 기기의 세션 복구

## 적용 기준
- 기존 STEP10_4_Frontend_Integration 및 Prototype Password Tunnel 적용 상태.
- 기준 player.js SHA256: d595f436873c4a66e66d132ce31912c1061ec67a9a41d35afda6803848bd7903 (URL Only, Password Tunnel ZIP의 파일과 동일).
- 백엔드 API 45개, DB V5, api_provider.js, HTML/CSS, 폰트, 기존 인증 및 터널 관리 도구는 변경하지 않는다. 고정 주소 Pages 배포는 보류한다.
- 로컬 PC와 원격 기기 등 여러 브라우저에서 동시에 재생하지 않는 프로토타입 운영을 전제로 한다. 서버 identity는 재생권 소유권 토큰이 아니므로 동시 기기 감지 또는 강제 인수는 지원하지 않는다. 실제 다중 기기 지원에는 백엔드 소유권 정책이 필요하다.

## 변경
- 새 페이지에서 서버 현재곡을 확인하더라도 자동 재생/오류 종료하지 않는다. 명시적인 재생 버튼 클릭 시 최신 스냅샷을 확인하고 현재 playback_id, created_at, song_id, 모드 및 고정된 분석 구간을 유지한 채 Audio를 준비한다. 음원 준비 후 서버 현재곡을 다시 확인한다.
- 같은 출처의 localStorage에 실제 누적 재생 위치를 대략 1초 간격 및 일시정지/탐색 완료/페이지 종료/백그라운드 이동 시 저장한다. 저장소 제한은 재생을 막지 않는다. 위치 복구는 세션 identity, 모드 및 구간이 일치할 때만 적용한다. 다른 기기, 브라우저 또는 변경된 터널 주소에서는 기존 위치를 공유하지 않는다. 저장값이 없다면 해당 세션의 첫 구간부터 재생한다.
- 현재곡을 직접 선택하면 기존 정책대로 처음부터 재생한다. 다른 곡을 직접 선택하면 기존 정상 select API를 사용하고 이전곡은 SKIPPED로 기록한다. 이전/다음은 기존 탐색 및 3초 기준 유지. 실제 음원 준비 오류 및 실제 재생 오류는 구분한다. 복원 전 준비 실패는 서버 현재곡을 ERROR로 종료하지 않는다.
- 첫 재생의 기존 오류 종료 확인 팝업과 목록 선택 제한을 제거한다. 서버 최신 identity 변경이나 파일/연결 오류 경고는 유지한다. 신규 신청의 이용권한 확인 팝업은 유지한다.
- 서버 읽기 과정에서 파일 가용성 변경이 감지되면 기존 동기화 정책을 유지한다. 크로스페이드, 오디오 객체 재사용, 백그라운드 구간 전환은 변경하지 않는다.

## 적용
1. 모든 기기의 기존 플레이어 탭에서 음악을 멈추고 탭을 닫는다. 터널과 FastAPI는 유지해도 된다.
2. 프로젝트 루트에 ZIP을 해제하여 player.js를 덮어쓴다. 직접 수정한 JS가 있다면 먼저 백업한다. 운영 DB 초기화 금지.
3. 기존 주소에서 Ctrl+F5 후 현재곡 재생, 일시정지, 위치 이동, 새로고침, 기존 위치 복원 확인. 다른 곡도 첫 조작으로 직접 선택 가능한지 확인.
4. 브라우저를 전환할 때는 기존 플레이어를 닫는다. iPad는 Safari 또는 Chrome에서 동일한 주소를 열고 단일 기기로 시험한다.

## 검증
- Chromium 가로/세로, 실제 FastAPI TestClient 및 격리 SQLite, FFmpeg 생성 테스트용 MP3. 브라우저 네트워크 직접 연결은 제한되어 응답을 브리지하고 MP3 바이트를 Blob URL로 전달했다.
- 새로고침 검증은 페이지를 새로 만들고 출처별 저장소를 모의하여 실행했다. 실제 URL 이동 시도는 ERR_BLOCKED_BY_ADMINISTRATOR로 차단됐다. 실제 Chrome/Safari localStorage 유지 및 터널을 통한 오디오 연결은 사용자 PC/실기기 검증 필요.
- 신규 20개, 기존 오디오 40개, STEP10-4 통합 22개, URL Only UI 6개 모두 성공. 백엔드 전체 회귀 및 다른 과거 프론트 테스트는 재실행하지 않음. 운영 DB/음원 및 실제 GPU는 사용하지 않았다.
- 사용자 PC의 전체 기존 기능을 다시 테스트할 필요는 없다. 이번 변경에 영향받는 복구/탐색 기능과 실기기 백그라운드 동작을 확인한다.

## 테스트 명령 (개발 환경)
CP_CHROMIUM_PATH=/usr/bin/chromium python tests/frontend/verify_playback_recovery.py
CP_CHROMIUM_PATH=/usr/bin/chromium python tests/frontend/verify_audio_engine.py
CP_CHROMIUM_PATH=/usr/bin/chromium python tests/frontend/verify_step10_4_handoff.py
CP_CHROMIUM_PATH=/usr/bin/chromium python tests/frontend/verify_prototype_url_only.py
