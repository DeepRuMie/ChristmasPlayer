# STEP 10-4 추가 — 외부 검색 (잠정 구현, 실제 검색 품질 검증 대기)

## 기준 및 범위
- 기준: ChristmasPlayer_STEP10_4_BACKEND.zip (78개 파일), 사용자 첨부 최신 Frontend_Integration_Patch ZIP(5개 파일, 백엔드 없음).
- 변경 전 전체 217개 테스트 통과(9.224초). 변경 후 227개 테스트 통과(8.361초), 직접 영향 27개 통과(0.492초). 테스트 환경: Linux, 외부 응답 모의 처리, 기존 테스트용 파일/SQLite/FFmpeg 사용. 실제 외부 검색은 아래 한계 참조.
- 변경 실행 코드: backend/music_metadata.py의 search_music만 수정; backend/external_music_search.py 신규. 기존 URL lookup_metadata는 원문 그대로. main.py, DB, 재생, 음원, 분석, 커버, 프론트엔드, requirements.txt, openapi.json은 변경하지 않음.
- 기존 검색 회귀 테스트 6개에 공식 공급자 명시 설정을 추가(기대값 및 검증식 유지). 신규 10개 테스트. 기존 나머지 테스트 유지.
- 공식 API 키 필요 조건을 제거하고 기존 운영 의존성 yt-dlp만 활용하는 잠정 기본 경로. 정식 음원 검색 정확도는 실측 후 확정. 추가 설치 및 마이그레이션 없음.

## 기술 비교와 실제 실험 한계
| 방식 | 기존 사용자 실험 | 이번 실제 개발 환경 | 판단 |
|---|---|---|---|
| yt-dlp 일반 검색 | 10개 반환, 목표 정식 ID 누락, 1.592초 | 모듈 미설치(503), DNS 실패 | 기존 의존성 활용, 후보 확대+순위 정제 잠정 적용 |
| ytmusicapi songs | 세 검색 모두 0개 | 재실험 안 함 | 보류 유지 |
| ytmusicapi albums → get_album | 앨범 검색 3개 사례 상위 성공, 수록곡 미검증 | 설치 실패, ModuleNotFoundError | TEST 07 실험 도구만 제공 |
| 두 방식 조합 | 미검증 | 모의 데이터 병합/순위 테스트 성공 | 실제 품질/시간 실측 후 채택 여부 결정 |
| MusicBrainz 등 공개 카탈로그 | 미검증 | 문서 검토만 | 곡/앨범 식별 도움, YouTube 영상 ID 확보 보장 없음. 이번에는 미도입 |
| 공식 YouTube Data API | 기존 모의 테스트 | 모의 테스트 유지, 실제 호출 없음 | 명시적 최후 수단 |

실제 연결 확인: music.youtube.com, www.youtube.com, pypi.org 모두 DNS NameResolutionError. 별도 tests/temp/search_experiment_env에서 ytmusicapi==1.12.4 및 yt-dlp 설치 시도 실패. 따라서 새로운 실제 검색 성공, TEST 07 성공, 응답 5초 이내, 목표 ID 순위 개선을 입증하지 못했다. 첨부 보고서는 실패/환경 제한을 기록하며 빈 후보는 검색 품질의 실패 증거가 아니다. 사용자 PC에서 실제 실험 필요. 기존 사용자가 확인한 URL 파이프라인의 성공은 별도로 유지.

공개 문서(2026-12-10 검토):
- https://ytmusicapi.readthedocs.io/en/stable/reference/browsing.html (앨범 browseId, 수록곡 videoId/isAvailable)
- https://ytmusicapi.readthedocs.io/en/stable/reference/api/ytmusicapi.html (1.12.4 생성자)
- https://github.com/yt-dlp/yt-dlp (flat-playlist 및 검색/다운로드 옵션)
- https://musicbrainz.org/doc/MusicBrainz_API (공개 음악 식별 메타데이터)
- https://developers.google.com/youtube/data/reference/rest/v3/search/list (공식 API, 할당량)

## API 명세
GET /api/music/search?q=TWICE%20Merry%20%26%20Happy&limit=10. q/title/artist 각각 최대 200자, 합계 최대 400자, limit 1~25(기본10), 기존 합성 쿼리 유지. 응답 query, total(반환 개수), items. 기존 항목의 video_id/title/artist/channel_name/video_title/source_url/thumbnail_url/metadata_status/official_hints/official_verified/provider 유지. 새 기본 공급자는 album(string|null), duration(number|null, 초), media_type(audio/music_video/video/cover/version/performance/lyrics/dance), search_source(yt_dlp) 부가 필드 제공. 명시적 공식 공급자의 기존 응답은 유지되므로 새 필드는 선택적이다. media_type/official_hints는 휴리스틱, official_verified=false이며 공식 음원이나 권한을 인증하지 않는다. 일반 영상 후보의 source_url은 유효한 영상 ID를 사용한 www.youtube.com 주소. 실험 앨범 후보는 music.youtube.com 주소. thumbnail은 기존 커버 모듈의 호스트 검증과 정사각형 우선 규칙 재사용, 없으면 null. 원본 언어 보존, 제목/가수 임의 번역/삭제 없음. 검색 후보에 실제 가창자나 트랙 필드가 없으면 영상 제목/채널 기반 추정. 선택 시 기존 POST /api/music/metadata를 호출해 실제 트랙/아티스트 필드를 보완하고 사용자가 수정하도록 권장. 신청은 기존 POST /api/requests 그대로.

설명용 응답(실제 조회 결과 아님):
```json
{"query":"곡 가수","total":1,"items":[{"video_id":"abcdefghijk","title":"곡","artist":"가수","channel_name":"가수 - Topic","video_title":"곡","source_url":"https://www.youtube.com/watch?v=abcdefghijk","thumbnail_url":null,"metadata_status":"inferred","official_hints":["topic_channel_name"],"official_verified":false,"provider":"youtube","album":null,"duration":193,"media_type":"audio","search_source":"yt_dlp"}]}
```
기존 400/422 검증 유지, 429 요청 제한, 502 외부 실패 또는 잘못된 응답, 503 모듈/설정 누락, 504 제한 시간 초과. 실제 빈 결과는 200 items=[]; 외부 오류를 빈 결과로 숨기지 않음. 외부 오류 원문 및 비밀 정보 반환 금지. 검색 단계에서 음원 다운로드, DB 등록, 분석 및 개별 영상 메타데이터 재조회 없음.

기본 환경 변수 미설정 또는 CHRISTMAS_MUSIC_SEARCH_PROVIDER=yt_dlp. 명시적으로 CHRISTMAS_MUSIC_SEARCH_PROVIDER=official 설정한 경우에만 기존 공식 공급자(YOUTUBE_API_KEY 필요) 사용. 자동 공식 API 호출 없음. 검색 실패 시 기존 URL 입력은 독립적으로 사용 가능. 공개 API 45개 및 openapi.json 기존 바이트 그대로.

## 순위 및 제약
- 15~50개 후보(요청 개수의 3배, 최대50)를 평면 조회. 12초 프로세스 상한, 소켓 4초/재시도 0. 프론트엔드 검색 대기 제한 20초 이내 여유. 5초는 목표이며 실제 시간 미측정.
- NFKC/casefold 및 토큰 비교는 순위 산정 전용. 제목/가수와 일치한 토큰 수, 앨범/채널 부가 일치, 음악 유형 순으로 비교. 관련도 비슷할 때 Topic/공식 음원 단서 우선, MV 다음, 공연/가사/안무 후순위. 명시적으로 커버 등 검색 시 해당 버전 우대. 동일 영상 ID만 제거, 다른 ID의 원곡/커버/리메이크 보존. 문자열 순위는 번역·별칭·실제 가창자 인증을 보장하지 않음. 결과 목록에 없던 ID는 순위 알고리즘으로 찾을 수 없음.
- ytmusicapi는 미채택: 별도 실험 가상환경에서만 조회. 앨범명과 곡명이 다른 사례, 곡명만, 가수명만, 복합 언어 및 커버 포함 9개 쿼리. 최대 3개 앨범(조절 가능), 실험 공급자 제한 15초, 오류 개별 기록. 결합 순위는 평가용이며 실제 API에서 아직 사용하지 않는다. known_id_rank는 사용자 확인 ID만 대상으로 측정. 그 외 사람이 판단 필요. 오류/미요청 공급자의 target_in_candidates는 null.

## 사용자 검증
서버 종료 후 PATCH만 프로젝트 루트에 덮어쓰기. 기존 DB 백업/마이그레이션/실제 음원 재등록/전체 파이프라인 재실행 불필요. 기존 검증을 유지하고 직접 영향 27개만 재검증. 다음 명령은 PowerShell:
```powershell
cd "E:\BHProjects\ChristmasPlayer"
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\.venv\Scripts\Activate.ps1
.\.venv\Scripts\python.exe -m tools.run_external_search_tests
```
기대 27 tests / OK(skipped=1 가능). 성공 후 실제 비교용 독립 가상환경 생성. 기존 .venv/.venv_structure 변경 금지.
```powershell
cd "E:\BHProjects\ChristmasPlayer"
New-Item -ItemType Directory -Force "tests\temp\search_install_tmp" | Out-Null
$env:TEMP = (Resolve-Path "tests\temp\search_install_tmp").Path
$env:TMP = $env:TEMP
.\.venv\Scripts\python.exe -m venv "tests\temp\ytmusic_search_env"
.\tests\temp\ytmusic_search_env\Scripts\python.exe -m pip install "ytmusicapi==1.12.4"
if ($LASTEXITCODE -eq 0) {
    .\.venv\Scripts\python.exe -m tools.verify_external_music_search --album-python ".\tests\temp\ytmusic_search_env\Scripts\python.exe"
}
```
실험 설치 실패해도 기존 일반 검색만 실행 가능:
```powershell
.\.venv\Scripts\python.exe -m tools.verify_external_music_search
```
추가 입력 없음. 새 tests/temp/external_music_search_.../report.json 및 전체 콘솔 로그 제출. report는 실제 후보/순위/공급자별 시간/오류 기록. 실험 성공 코드가 모든 쿼리의 정확도를 의미하지 않음. 반복 검색은 --query "TWICE Merry & Happy" --query "TWICE Merry & Happy" 추가. 실제 HTTP GET 검증은 서버 기동 후 Invoke-RestMethod로 별도 수행 가능. UI 자체는 프론트엔드 단계에서 검증. 실험 결과 이후 채택 기술 확정, 필요하면 앨범 공급자 별도 연동. 본 패치로 실제 성공이라고 분류하지 않는다.
