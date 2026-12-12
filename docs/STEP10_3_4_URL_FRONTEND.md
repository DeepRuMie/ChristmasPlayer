# STEP 10-3-4 — URL 음원 신청 프론트엔드 보완

## 기준과 적용 범위
- 기준 프론트엔드: `ChristmasPlayer_STEP10_3_4_Music_Add_Patch.zip` (이전 적용본).
- 기준 백엔드: `ChristmasPlayer_STEP10_3_4_BACKEND(1).zip` 및 `ChristmasPlayer_STEP10_3_4_FRONTEND_HANDOFF(1).md`.
- 사용자 보고: 회귀 200 성공/1 생략/0 실패, 실제 `full_pipeline_passed`. 제공 ZIP에는 개발 환경 테스트 로그가 있으나 사용자 PC에서 생성한 별도의 `report.json`은 포함되지 않아 사용자 보고와 독립 검증을 구분한다.
- URL 조회만 보완한다. 검색 탭 및 기본 선택, 검색 API, 내부 다음 트랙 필터, 재생 정책, 음원 엔진, HTML/CSS, DB/백엔드/패키지 목록을 변경하지 않는다.

## 변경 사항
1. `frontend/ui_preview/js/api_provider.js`: 공통 요청의 선택적 시간 제한 인자 추가. 메타데이터 조회에는 최소 50초(서버 40초 + 여유 10초), 기존 일반 요청에는 기본 20초 유지. 요청 본문과 결과 필드 보존. 네트워크 실패와 서버 오류 구분, 중복 조회 잠금 유지.
2. `frontend/ui_preview/js/player.js`: URL 조회 진행/확인 문구, URL 오류 400/404/422/502/503/504 구분. 검색 503의 키 안내는 기존 방식 유지. 기존 썸네일 허용 호스트에 백엔드 허용 이미지 호스트(`i1`~`i4`, `i9.ytimg.com`, `.googleusercontent.com`, `.ggpht.com`) 추가. HTTPS/인증정보/포트 검증과 눈송이 기본 표시 유지. 곡명·가수명 수정, 신청 확인 및 상태 조회 기존 방식 유지.
3. `tests/frontend/verify_url_timeout.mjs`, `tests/frontend/verify_url_music_add.py`: 신규 독립 검증 도구. 이전 검색 검증 스크립트는 변경하지 않음.

## 기존 API 계약
- `POST /api/music/metadata` / `{source_url}`. 기존 title, artist, thumbnail_url, source_url, metadata_status 등 사용. 추가 album/metadata_sources는 공급자에서 보존하지만 UI 항목이나 신청 데이터에 추가하지 않음. official_verified를 임의로 표시하지 않음.
- `POST /api/requests?auto_process=true` / `{title, artist, source_url}`. 권한 확인 후에만 신청. HTTP 201은 접수이며 기존 보관곡 재사용은 즉시 등록될 수 있음. 신규 등록은 스냅샷으로 확인. 처리 상태 갱신 3초 및 중복 신청/미확정 응답 보호 유지.
- 검색 코드, API 키 발급 및 검색 대안 변경은 보류한다. 검색 탭에 키 미설정 안내가 나타나더라도 URL 조회와 독립적이다.

## 적용
기존 최신 백엔드 패치가 적용된 프로젝트 루트 `E:\BHProjects\ChristmasPlayer`에 이 프론트엔드 패치만 풀어 덮어쓴다. 패치의 JavaScript 2개 파일은 전체 파일이다. HTML, CSS, mock_provider, DB, 음원, 백엔드 파일은 포함하지 않는다. 별도 설치 및 마이그레이션 불필요. 서버가 최신 백엔드로 실행 중이면 브라우저에서 `http://127.0.0.1:8000/player/`에 접속하고 Ctrl+F5. 최신 백엔드 적용 전 서버가 남아 있으면 종료 후 `.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`로 실행.

## 검증 범위
- 개발 환경: JavaScript 문법 검사 2개, 독립 제한 시간 검증 4그룹, 기존 공급자 단위 테스트 9개, 최신 FastAPI와 임시 SQLite DB 브라우저 테스트 19그룹 통과. 상세 실행 로그 참조.
- 브라우저: 1024x768 / 768x1024, 첨부되어 있던 HTML/CSS 사용(사용자 PC의 마지막 수동 CSS 변경분까지 확보한 것은 아님). 정적 파일 HTTP 응답 원문 검사 및 브라우저 내 실제 DOM 동작, 로컬 서버의 HTTP를 중계한 fetch 방식. 외부 yt-dlp/검색 응답 및 이미지 네트워크는 모의 응답. 신규 신청 등록에는 생성한 로컬 시험 MP3, 실제 파일 검사/등록/대기열, 모의 다운로드 및 분석 공급자 사용. 실제 외부 다운로드/AI는 사용자 PC 보고에 의존함. 기존 운영 DB와 음원에 접근하지 않음.
- 단위 테스트의 50초는 가상 타이머로 검증했으며 실시간 50초를 기다린 것이 아님. 422의 오류 문구는 구현했으나 정상 UI의 길이 검증으로 차단되므로 별도의 브라우저 422 강제 응답 검증은 하지 않음.
- 등록 직후 백엔드가 별도로 커버를 확보하므로 대기열의 커버 조회가 먼저 이루어지면 일시적으로 기본 커버가 남을 수 있다. 해당 경우 새로고침 후 실제 커버를 확인한다. 지연 커버 자동 재조회 기능은 이번 URL 조회 보완 범위에서 추가하지 않음.
- 테스트의 기본 임시 저장 경로는 `tests/temp/`이며 자동 정리된다. 기존 백엔드 `.gitignore`의 제외 정책 유지.

## 사용자 PC 검증
1. URL 탭에서 `https://music.youtube.com/watch?v=c_29BVsBMFg`를 조회. 제목 Merry & Happy, 가수 TWICE, 이미지 또는 기본 커버 확인. 조회만으로 운영 DB 변경 없음.
2. 제목/가수 편집 가능 여부, 잘못된 URL 안내 확인. 신청 없이 취소 가능.
3. 이미 수록 중인 동일 URL은 권한 확인 후 신청하면 중복 오류 예상. 실제 수록곡의 source_url이 동일한지 먼저 확인. noTube 수동 등록 데이터의 URL이 비어 있거나 다르면 신규 신청이 될 수 있으므로 확실하지 않으면 이 테스트는 생략.
4. 사용 권한을 확보하고 아직 등록하지 않은 곡의 URL을 조회/신청. 신청 현황에서 다운로드/분석 상태, 완료 후 대기열에 새 곡 반영 확인. 운영 DB에 실제 새 곡이 추가되는 테스트임. 완료 후에도 실제 재생 엔진은 미연동 상태.
5. 가로/세로 기존 디자인 확인. 곡명 기반 외부 검색은 별도 과제로 남긴다.

개발 환경 검증 재현(기존 프로젝트 루트): `node tests/frontend/verify_url_timeout.mjs`, `python tests/frontend/verify_url_music_add.py` (테스트용 Node.js, Playwright/Chromium, Pillow, FFmpeg/FFprobe 및 기존 백엔드 환경 필요; 실제 플레이어 이용에는 추가 설치 불필요). Chromium 경로 지정이 필요하면 `CP_CHROMIUM_PATH` 사용. 이전 공급자 단위 테스트는 Node 22에서 `node --experimental-default-type=module tests/frontend/api_provider_unit.mjs`로 실행함.
