# [개발 03] 프론트엔드 전달 — STEP 10-3-4

## 현재 상태
- STEP 10-3-1 최종 백엔드를 기준으로 URL 메타데이터 조회만 공식 API → yt-dlp로 변경. 신규 곡명·가수명 검색 구현은 보류.
- DB Version 5 및 API 38개, 이전 재생 제어/분석/등록 정책 유지. `main.py`, `audio_downloader.py`, 분석 모듈, UI 파일, requirements.txt 변경 없음.
- 운영 적용용 `ChristmasPlayer_STEP10_3_4_PATCH.zip`은 실제 프로젝트 루트에만 압축 해제/덮어쓰기. `ChristmasPlayer_STEP10_3_4_BACKEND.zip`은 최신 전체 백엔드 참조용으로 이 채팅에 그대로 업로드. 전체 ZIP을 운영 프로젝트에 적용하지 않음.
- 우선 `docs/STEP10_3_4.md`를 읽고, 나머지 기존 API/재생 계약은 STEP10-3-1 최종 명세와 OpenAPI를 유지. `docs/examples/STEP10_3_4_METADATA_EXAMPLE.json`은 새 URL 조회 응답 예시. 기존 STEP10-3-1의 공식 API 조회 설명은 과거 기준.

## 프론트엔드 연동 지침
1. URL 입력/조회: 기존 `POST /api/music/metadata`, 본문 `{"source_url":"..."}`. 공식 YouTube Data API 키 요구/입력 UI 및 키 없는 URL 조회 차단 로직이 있다면 제거. 공식 키를 넣는 대신 서버의 기존 yt-dlp 사용. URL 조회의 시간 제한은 40초이므로 클라이언트의 짧은 타임아웃(예: 기존 10초)이 있다면 검토하고 중복 클릭 방지 및 진행 상태 표시. 오류 400/404/422/502/503/504를 구분. 503은 URL 조회에서 yt-dlp 환경 문제이며 공식 API 키 문제가 아님.
2. 기존 성공 필드 유지. `title`, `artist`, `thumbnail_url`을 기존 UI에 반영. 곡명/가수 수정 가능 상태 유지. 앨범 `album`, 정보 출처 `metadata_sources`는 신규 부가 필드. 기존 `metadata_status` inferred/incomplete 및 provider youtube는 유지. `official_verified:false`이며 공식 음원 확정 표시 금지. 이미지 null/오류 시 기존 기본 커버. 앨범을 반드시 화면에 노출하거나 디자인 변경할 필요 없음.
3. 사용자 확인 후 기존 `POST /api/requests`에 `title`, `artist`, `source_url`만 전달. 권한 있는 콘텐츠만 신청. 등록 상태는 기존 신청 현황/스냅샷 조회로 확인(201 접수와 registered 완료 구분). 커버 등록 실패는 기본 이미지로 처리하고 음원 등록을 취소하지 않음. 제목/가수 수정값을 등록하며 앨범은 조회 정보로만 유지.
4. 곡명·가수명 검색은 보류. 기존 `/api/music/search` API와 코드 유지(키가 없으면 503). URL 기능과 검색 기능을 독립적으로 처리하고 검색을 자동 공식 API 호출/우회 방식으로 변경하지 않음. 기존 디자인을 임의 변경하지 말고 검색 보류 상태의 표시가 필요하면 사용자와 협의.
5. 기존 UI, 재생 엔진/크로스페이드, 스냅샷/대기열/셔플·반복·보관곡 정책 유지. URL 조회 코드에만 필요한 변경 적용.

## 검증 및 다음 행동
- 개발 환경 전체 회귀 201/201 성공(기존 193개 + 신규 8개, 실제 로컬 FFmpeg/DB + 모의 네트워크/AI). 실제 외부 조회는 yt-dlp 미설치로 503 반환 후 중단했으므로 외부 연동 성공으로 분류하지 않는다. 사용자 PC의 기존 GPU 환경과 실제 다운로드 권한 있는 콘텐츠로 확인 필요.
- 사용자 PC: 기존 가상환경에서 `python -m tools.run_step10_3_4_tests`, `python -m tools.verify_music_pipeline --url "https://music.youtube.com/watch?v=c_29BVsBMFg" --metadata-only`, 권한을 확보한 콘텐츠로 `python -m tools.verify_music_pipeline --url "<권한을 확보한 영상 URL>" --confirm-authorized`. `tests/temp/live_pipeline_.../report.json`을 백엔드 채팅에 전달. 운영 DB의 마이그레이션이나 초기화 불필요.
- 실제 외부 연동 검증 통과 후 프론트엔드 URL 기능 실제 연결 검증. 검색 대안은 별도 단계에서 검토.
