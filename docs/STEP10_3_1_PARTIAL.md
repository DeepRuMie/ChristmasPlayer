# STEP 10-3-1 — 독립 기능 보완 (과거 부분 완료 기록)

> 최종 구현 및 최신 적용 절차는 `STEP10_3_1_FINAL.md`를 우선한다. 아래 Version 4 및 미구현 표기는 당시 상태이다.

## 적용 기준 및 범위
STEP 09-EX 인수인계 ZIP을 기준으로 한다. 신규 기능 3개 API 및 정적 파일 제공만 추가했다. 프론트엔드 파일과 기존 분석/재생 순서/DB 관리 모듈, 기존 테스트 142개는 변경하지 않았다. DB Version 4 유지. 최신 STEP 10-2 UI 원본은 확보되지 않았으므로 완성된 프론트엔드와의 연동을 의미하지 않는다.

적용용 ZIP을 서버 종료 후 프로젝트 최상위에 압축 해제한다. 전체 백엔드 참고 ZIP은 UI 소스를 포함하지 않으며, 최신 UI에 덮어쓰지 않는다. 별도 패키지 설치 및 DB 마이그레이션 불필요. `python -m unittest discover -s tests -p "test_*.py" -v` 실행. 현재 작업 환경 Python 3.13.5 / FastAPI 0.128.2 / Starlette 0.50.0 / requests 2.32.5, 사용자 고정 requirements 버전과 다름. 실제 사용자 환경 재검증 필요.

## API 명세
### GET /api/music/search
`q`, `title`, `artist`는 선택 문자열이며 공백 제거 후 공백으로 연결한다. 세 필드 중 하나 이상 필요, 각 최대 200자, 합계 최대 400자. `limit` 1~25(기본 10). YouTube Data API의 search.list, type=video, videoCategoryId=10, order=relevance 사용. 반환된 관련도 순서 유지. 검색 결과 공식 음원 여부를 확정하지 않는다.

요청: `/api/music/search?title=Snowman&artist=Sia&limit=10`

응답 예시(가상 메타데이터):
```json
{"query":"Snowman Sia","total":1,"items":[{"video_id":"abcdefghijk","title":"Snowman (Official Audio)","artist":"Sia","channel_name":"Sia - Topic","video_title":"Snowman (Official Audio)","source_url":"https://www.youtube.com/watch?v=abcdefghijk","thumbnail_url":null,"metadata_status":"inferred","official_hints":["topic_channel_name","official_title_text"],"official_verified":false,"provider":"youtube"}]}
```
`title`은 영상 제목 원문 기반, `artist`는 채널명 기반 추정값. `metadata_status`는 `inferred`(제목과 채널 존재), `incomplete`(하나 이상 누락). `official_hints`는 표시용 추정 단서이며 검증이 아님. 사용자 수정 가능해야 한다. 검색 0건은 200, 빈 배열. `total`은 이번 응답 항목 수이며 전체 검색 결과 건수가 아님. 자동 입력 시점의 모든 키 입력마다 검색하지 않는다.

### POST /api/music/metadata
요청: `{"source_url":"https://music.youtube.com/watch?v=abcdefghijk"}`. 기존 URL 정규화 사용, 지원 호스트의 단일 영상 ID만 허용. videos.list의 snippet 조회. 응답은 위 검색 항목 하나와 동일(배열 아님). URL의 추적 파라미터 제거, music 호스트 유지. 실제 영상 부재/접근 불가 404. 두 조회 API 모두 DB/음원 파일/분석/다운로드를 변경하거나 호출하지 않는다.

오류: 400 입력 오류, 422 요청 모델 오류, 429 외부 호출 한도, 502 네트워크/상류 응답 오류, 503 키 없음 또는 서버 인증 설정 오류, 504 타임아웃. 오류 메시지에 키/상류 원문을 포함하지 않는다. 키는 프로세스 환경변수 `YOUTUBE_API_KEY`에서만 읽는다. 키를 깃허브, 프론트엔드, 로그에 기록하지 않는다. 키 미설정 상태에서는 호출하지 않고 503 반환. 별도 .env 자동 로딩은 추가하지 않았다. 사용 권한 및 YouTube API 정책 확인 전 실제 키 활성화를 권장하지 않는다. YouTube 콘텐츠 출처 표시 의무와 다운로드·오디오 분리·변형 제한이 있으므로 기존 다운로드 경로와 자동 연결하지 않았다. API를 사용해도 음원 이용 권한이 생기지 않는다. 최신 공식 문서: https://developers.google.com/youtube/terms/developer-policies ; https://developers.google.com/youtube/data/determine_quota_cost ; https://developers.google.com/youtube/data/reference/rest/v3/search/list ; https://developers.google.com/youtube/data/reference/rest/v3/videos/list

### POST /api/playlist/restore-all
본문 없음. GET /api/playlist/available과 동일한 기준으로 현재 보관곡 중 분석 및 파일 존재 여부가 확인된 곡을 등록 순으로 기존 수록 목록 뒤에 일괄 추가한다. 수록 중/자동 처리 중인 동일 영상 ID, 중복 별칭, 미분석, 파일 누락은 제외한다. 기존 대기열 고정 슬롯과 현재 재생 항목을 유지한다. 대기열 동기화 실패 시 전체 롤백. 0건이면 기존 목록과 대기열 변경 없이 200. 다운로드/재분석 없음. 기존 단건 복원 유지. 기존 Version 4 재생 정책을 사용하므로 C 모드의 신규 순환 정책은 별도 단계에서 연결한다.

응답 예시(일부 필드 생략, playlist 전체 구조는 기존 GET /api/playlist의 playlist와 동일):
```json
{"restored_count":2,"restored_song_ids":["song_0003","song_0004"],"playlist":{"id":"playlist_0002","song_count":4,"song_ids":["song_0001","song_0002","song_0003","song_0004"]}}
```
UI는 복원 후 보관 목록, 수록 목록, 대기열을 다시 조회한다. 현재곡이 수록 제거된 상태에서도 재생은 계속하며 명시적 복원만 수록 관계를 되살린다.

## 정적 파일
`/player` → 307 `/player/`, `/player/` → `frontend/ui_preview/index.html`, `/player/{asset_path}` → 해당 폴더 내 허용 HTML/CSS/JS/이미지 파일, `/fonts/{font_name}` 및 `/player/fonts/{font_name}` → 루트 fonts 내 직접 위치한 OTF/TTF/WOFF/WOFF2 파일. 숨김 경로, 경로 이탈, 심볼릭 링크, JSON/DB/Python 등의 비허용 확장자는 404. 전체 루트나 backend/data/.env/.git/ 운영 DB를 제공하지 않는다. UI 내부 HTML/JS에 비밀정보를 작성하면 노출되므로 금지. 별도 인증은 추가하지 않았다. UI가 없으면 404. 실제 UI 파일명/정적 경로는 최신 UI 제공 후 확인 필요. 기본 `/`, `/health`, `/docs`, `/api` 유지. 정적 라우트는 OpenAPI에서 제외.

`python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000` → PC `http://127.0.0.1:8000/player/`. LAN 테스트에서만 `--host 0.0.0.0` 사용, Windows 개인 네트워크 방화벽 및 신뢰된 LAN으로 제한, iPad는 PC의 내부 IP 사용. 인터넷 포트 포워딩 금지. 실제 iPad/LAN/글꼴 미검증.

## 미구현 및 사용자 정책 검토
- 기존 `_sync()`는 A/B/C 모두 수록곡 순환 재편입. 기존 `_start()`는 첫 대기 항목만 시작. `test_start_finish_mode_and_history`는 B→C 전환 후 순환 재편입 기대값이 있으므로 기존 테스트를 변경하지 않고 새 재생 제어 API/명시적 정책 활성화 경계를 설계해야 한다.
- 사용자 확정: 모드 전환 및 C 재진입은 현재 재생곡·위치·전체 수록 관계를 유지. 보관곡 자동 복원 금지. 수동 위치 고정 및 재생 이력 보존. 다음곡부터 새 모드.
- 제안(미확정): C 진입 시 당시 수록곡으로 새 주기 생성, 현재 재생 중인 수록곡은 이미 시작한 항목으로 간주하고 중복 대기 방지. 이전 C 완료곡을 새 주기에 다시 포함할지, C→A/B→C에서 이전 주기를 복원할지는 최신 모의 데이터 공급자와 대조 후 확정. 수록 여부와 현재 주기 소비 여부 분리. 제거 후에도 현재곡은 유지, 자동 재수록 금지.
- 탐색 경로와 실제 이력 분리. 재생 경과 3초 초과 시 프론트에서 현재 구간 시작점으로 seek, 나머지는 이전곡 API. 이전→다음은 기존 경로 우선, 다른 곡 직접 선택 시 이후 탐색 경로를 교체하는 방안 검토. 탐색 중 주기 소비/잠금 해제/모드 변경 정책은 검토 필요.
- DB Version 5 제안: 기존 7개 테이블 유지, `playback_state` 추가(모드·셔플·반복·주기 ID/상태·주기 순서/소비 목록·탐색 경로/커서·revision). DB 백업 및 원자적 마이그레이션, 기존 ID/재생 이력/음원 유지. 미확정이므로 이번 패치에서 미적용.
- 새 재생 API 6개(settings GET/PATCH, select, previous, next, restart) 미구현. 현재 API 32개(기존 29+신규 3), 최종 개수 38개는 제안 기준. 최신 `frontend/ui_preview/` ZIP 필요. 기존 및 신규 재생 API를 섞어 호출할 때 정책 충돌 방지 설계 필요.
- 크로스페이드 A/B 항상 ON, C OFF. C가 포함되는 전환에서 중첩 금지 제안은 아직 확정하지 않음. 실제 Web Audio 재생은 프론트엔드 단계에서 구현.

## 검증
기존 142 + 신규 17 = 159개 통과(4.048초). 실제 YouTube 키/외부 검색/운영 DB/최신 UI/PC 및 iPad LAN/실제 음원 디코딩은 검증하지 않았다. 자동화 테스트는 임시 DB, 가짜 음원·글꼴·UI 파일, 모의 외부 응답 사용. 실제 운영 DB와 프론트엔드 코드는 변경하지 않았다.
