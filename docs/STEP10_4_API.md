# STEP 10-4 API 변경 명세

기준: STEP 10-3-4 백엔드. SQLite Version 5, snapshot schema_version 1 유지. 기존 38개 공개 API 경로/메서드 및 요청 모델을 유지하고 7개를 추가한다. OpenAPI는 실제 app.openapi()로 재생성했다. 기존 응답의 필드는 제거하지 않고 추가 필드만 제공한다.

## 신규 API 7개

| 메서드 | 경로 | 요청 | 정상 응답 |
|---|---|---|---|
| PATCH | `/api/songs/{song_id}` | `{"title":"새 제목","artist":"새 가수"}` (둘 중 하나 이상) | 200 `{"song": ...}` 기존 상세 조회와 동일 |
| GET | `/api/songs/{song_id}/audio-diagnosis` | 없음 | 200 파일 진단 객체 |
| POST | `/api/songs/{song_id}/recover` | 없음 | 200 `{"song_id":"song_0011","audio_available":true,"synced_playlist_ids":["playlist_0002"]}` |
| POST | `/api/songs/{song_id}/reanalyze` | 없음 | 202 작업 예약 객체 (`status: queued`) |
| GET | `/api/songs/{song_id}/reanalyze` | 없음 | 200 작업 상태 객체 |
| PATCH | `/api/playback/rotation/{song_id}/position` | `{"expected_revision":12,"position":1}` | 200 최신 대기열/순환 목록 |
| PATCH | `/api/playback/rotation/{song_id}/lock` | `{"expected_revision":12,"is_locked":false}` | 200 최신 대기열/순환 목록 |

### 곡명·가수명 수정

- `title`, `artist` 각각 최대 200자 문자열. 제목은 공백 제거 후 비어 있으면 안 됨. 가수명 빈 문자열 허용. 생략 필드는 유지. null, 빈 요청, 알 수 없는 필드, 제어 문자 거부. 400/422 입력 오류, 404 없는 곡.
- `songs.title`, `songs.artist`만 UPDATE. 요청 당시의 `requests.title/artist`는 신청 기록이므로 변경하지 않음. `song_id`, `audio_filename`, `source_url`, 파일, 커버, 분석 행, 수록 관계, 재생 행, ID 카운터 및 현재 재생 상태 유지. 조회/스냅샷/대기열 및 곡과 JOIN하는 이력의 표시 제목은 갱신됨.

### 누락/복구

예시(설명용):
```json
{"song_id":"song_0011","expected_filename":"song_0011_happy together - 박지헌+강민경.mp3","status":"missing","candidate_filenames":["song_0011_변경된 이름.mp3"],"candidate_identity_verified":false,"audio_available":false}
```
- status: `present` (등록 경로의 파일 존재), `missing`, `unsafe` (등록 경로 안전 검사 실패). `audio_available`는 분석 완료와 파일 존재 조건을 모두 충족한 경우 true. 파일 내용 동일성/정상 디코딩까지 보증하는 값은 아님.
- 같은 접두어 후보는 파일 이름만 진단한다. 자동 파일명 변경, 파일 이동, DB 연결 변경, 후보 자동 선택, 재다운로드, 재등록은 하지 않는다. 기존 DB에 원본 해시가 없으므로 후보 동일성 판단을 사용자에게 맡긴다. 사용자가 동일 원본임을 확인하여 원래 이름으로 복원한 뒤 recover 호출. 누락 404, 안전하지 않은 경로 500, 미분석 409. 보관곡은 자동으로 수록하지 않는다(빈 synced_playlist_ids).
- 기존 `POST /api/playback/sync`도 복원 후 동기화에 사용 가능. 조회 GET을 자동 갱신 트랜잭션으로 변경하지 않는다. 프론트에서 아래 sync_required를 확인하고 필요 시 sync를 호출해야 한다.

### 재분석

예약/조회 예시(설명용):
```json
{"job_id":"<작업 ID>","song_id":"song_0011","status":"queued","requested_at":"2026-12-10T00:00:00.000000","started_at":null,"finished_at":null,"error":null}
```
- 상태 `idle`(작업 없음), `queued`(분석 잠금 대기), `running`, `succeeded`, `failed`. 실패 시 `error` 및 `error_type`을 제공한다. 퍼센트 진행률은 미지원. 동일 곡 작업 대기/실행 중 POST 및 영구삭제 409; 없는 곡 또는 원본 누락 404; 잘못된 경로 500. 일반 곡 정보 수정은 작업 중에도 가능.
- POST는 백그라운드 작업 예약. 신규 신청 분석과 동일 `analysis_lock`을 공유하여 단일 서버 프로세스에서 GPU를 한 번에 하나만 사용한다. GPU 분석 함수/모델 자체는 변경하지 않았다. 단일 프로세스 전제이며 여러 uvicorn worker 또는 별도 분석 프로세스에 대한 전역 잠금은 제공하지 않는다.
- 기존 등록 MP3를 분석하고 전후 SHA-256을 검사한다. `audio_analysis` 기존 행만 하나의 트랜잭션에서 갱신. 기존 songs 행(파일명, 원곡 duration, review_status 포함), 신청, ID 카운터, 커버, 수록 및 재생 이력 보존. 실패 및 DB 저장 실패 시 분석 행 그대로 유지. 재분석 중 원본을 외부에서 교체/수정하지 말 것. 작업 상태는 현재 서버 프로세스 메모리에만 보관되어 서버 재시작 후 idle로 돌아갈 수 있다. 분석 결과 자체는 DB에 영구 보관한다. 재시작 후 미완료 작업 자동 재실행 없음.
- 기존 재생 세션에서 분석 구간을 변경하지 않도록 스냅샷에 `current_playback_song`을 추가했다. 현재 재생 중인 곡이 재분석되어도 해당 playback_id + created_at에 대한 기존 analysis/highlight/playback_modes/playback_durations를 보존하고, 다음 재생 세션부터 신규 분석 적용. 관리형 세션의 고정 데이터는 기존 playback_state.settings_json 내부에 보관/정리한다. 기존 비관리형 세션은 프로세스 메모리에서만 고정한다.

## 기존 API 응답의 추가 필드

`GET /api/playback/queue`, `POST /api/playback/sync`, 설정/이동/재생 제어의 대기열 응답:
- `rotation`: C 관리형 모드에서 화면 표시용 통합 목록 배열(현재곡 제외, 완료곡 포함, 누락곡 포함). A/B 또는 비관리형 모드에서는 null. 순서는 실제 회전 순서와 수동 이동을 반영한다.
- `unavailable_songs`: 현재 수록된 재생 불가 곡의 `song_id`, `playlist_item_id`, 수록 `position`, `title`, `artist`, `audio_available:false`, `cover_url`. 기존 `unavailable_song_ids` 유지.
- `sync_required`: 파일 가용성/수록 관계와 기존 대기 행이 불일치하면 true. 현재곡과 C 모드에서 이미 소비된 곡을 다음 자동 재생 후보로 오인하지 않는다. true일 때 프론트는 재생 이벤트와 직렬화하여 기존 POST sync 호출 후 최신 상태 갱신.
- `waiting`: 기존 계약 그대로 다음 자동 재생 후보(미소비 C곡). `completed_song_ids`: 구형 클라이언트 호환용으로 유지, 신규 UI에 표시 금지. `cycle.remaining`: 다음 후보 수. `state_revision`과 기존 식별자 검증 유지.

`rotation` 항목 예시(설명용, 실제 DB 응답 아님):
```json
{"song_id":"song_0011","playlist_item_id":13,"title":"happy together","artist":"박지헌+강민경","position":3,"playback_id":null,"created_at":null,"is_locked":false,"audio_available":true,"audio_url":"/api/songs/song_0011/audio","cover_url":"/api/songs/song_0011/cover"}
```
- `position`은 통합 목록에서 1부터 시작. 기존 `waiting.position`과 다를 수 있으므로 C 모드의 드래그/고정은 신규 song_id 기반 rotation API 사용. stale revision 409, 비 C 관리형 모드/현재곡/비수록곡 409, 범위 오류 400/422.
- `playback_id`와 `created_at`은 실제 WAITING 행이 있을 때만 제공, 완료곡은 null. 재생 가능 여부는 `audio_available`로 판단하며, 누락곡은 선택 재생 금지. `POST /api/playback/select`에 현재 세션 identity + revision + song_id, 대기 행이 있으면 target_playback_id/target_created_at, 없으면 null로 요청. 완료곡 선택도 신규 재생 이력 생성.
- 현재곡 자연 종료 또는 수동 다음/다른 곡 선택/이전 이동 시 떠나는 곡은 통합 목록 맨 뒤로 이동(수록 유지 시). C 한 곡 자연 반복은 목록 순서 유지. 반복 없음은 미소비 가용곡 소진 시 정지. 전체 반복은 다음 주기 생성(셔플 ON이면 비고정곡을 재셔플). 기존 수동 다음곡의 마지막 주기 재시작 동작 유지. 이전 탐색 후 다음 이동은 기존 탐색 경로 우선. 3초 재시작 판단은 프론트 재생 엔진에서 그대로 유지.
- 완료곡을 앞에 수동 이동해도 현재 주기에서 자동 재생은 반복 없음/전체 반복의 미소비곡을 우선한다. 사용자가 직접 선택하면 재생할 수 있으며 주기를 초기화하지 않는다. 이동/고정한 완료곡은 다음 주기의 순서/셔플 고정에 반영. 기존 수록 순서(playlist_songs.position)와 화면 순환 순서는 독립.

`GET /api/playback/snapshot`: 기존 필드 + `current_playback_song`(현재 세션의 곡 정보 또는 null). 새 재생 시작 시 이 객체의 분석 구간을 사용. `songs`는 항상 최신 등록곡 분석 데이터. 재생 중 폴링이나 제목 수정으로 동일 identity의 오디오를 다시 시작하지 않는다. `queue`에는 위 확장 필드 포함.

`GET /api/playlist/available`: 기존 `songs`(선택 가능한 보관곡) 유지. `unavailable_songs` 추가(분석 완료된 보관곡 중 재생 불가). 현재 수록곡은 누락 여부와 무관하게 보관곡 아님.

`GET /api/playback/history`: 내부 이력은 이전곡 탐색 및 A/B 자동 순서 결정에 계속 사용. UI 메뉴만 제거할 것. 기존 API는 삭제하지 않음.
