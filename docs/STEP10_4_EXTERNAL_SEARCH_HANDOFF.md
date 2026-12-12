# [개발 03] 프론트엔드 인수인계 — STEP 10-4 외부 검색 잠정 연동

기준: 사용자 최신 Frontend_Integration_Patch의 player.js와 api_provider.js 확인. API 요청/응답 기존 필드 그대로, 신규 키 없는 기본 yt-dlp 검색, album/duration/media_type/search_source 선택적 부가. DB5, API45 유지. 최신 사용자 PC 전체 회귀 217개 중 216개 성공/1개 생략 및 실제 GPU 재분석 성공을 무효화하지 않음. 개발 환경의 변경 후 227개 통과, 실제 검색 품질/TEST07 외부 연동 미검증. 사용자가 제공하는 report.json을 보고 잠정 기본 공급자 확정 여부 결정 후 외부 검색 연동. 검색 실패 시 URL 입력 유지.

## 실제 프론트엔드 확인 및 최소 수정 권고
- api_provider.js search()는 q/title/artist/limit로 요청하고 items를 반환하므로 계약 수정 불필요. 20초 기본 제한은 backend 12초 프로세스 제한보다 큼.
- player.js findMusic()은 기존 결과의 video_id/title/artist/source_url을 검사하고 row.onclick=()=>showMeta(t)로 단순 표시함. 검색 후보는 추정값이므로 선택 시 provider.metadata(t.source_url)로 기존 URL 조회를 호출하고 사용자 수정 화면으로 연결 권장. 기존 세대 ticket, modal 생존 여부, 중복 요청 방지, URL 탭과 같은 오류 처리를 유지. 조회 실패 시 사용자에게 URL 입력 또는 재시도 안내, 실제 신청 자동 실행 금지.
- musicError(error, kind)의 search 503 안내가 API 키 설정을 요구하는 기존 문구. 키 없는 기본 검색에서는 yt-dlp 설치/실행 또는 검색 설정 확인으로 변경. 기존 URL 503 안내 그대로 유지.
- 유형/앨범/길이는 선택적으로 표시 가능하나 UI 변경을 사용자와 합의하고 정보 누락 허용. 검색 결과 필드 이름과 provider 값 유지. 공식 여부 인증 표시 금지. 권한 확인 후 기존 submit() 사용.
- 재생 세션 복구는 이번 범위 밖. docs/STEP10_4_SESSION_RECOVERY_REVIEW.md에서 identity, 분석 pin, 로컬 위치, 소유권 lease 및 heartbeat의 별도 설계 검토. 현재 팝업을 무조건 제거하지 말 것. 완료곡 전용 영역 및 사용자용 재생 이력 메뉴 재도입 금지.
- HTML/CSS/폰트/JS/재생 엔진 변경 없음. 사용자 PC 재검증은 직접 영향 검색 및 URL 메타데이터 회귀 27개와 실제 검색 보고서, 이후 브라우저 검색/선택/URL 입력에 한정. 기존 실제 다운로드/GPU 재분석을 반복 요구하지 않음.
