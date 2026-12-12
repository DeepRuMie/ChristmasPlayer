# STEP 10-3-1 — 백엔드 보완 완료 명세

기준: STEP 09-EX + STEP 10-3-1 독립 기능 보완 + 확정된 Version 5 및 C 재생 정책. API 1.7.0, SQLite 스키마 5, snapshot 스키마 1(기존 필드 유지, 신규 필드 추가). 이 문서는 이전 STEP09/부분 완료 문서의 재생 제어 및 버전 관련 내용보다 우선한다. 최신 `ui_preview.zip`은 읽기 전용 검토 및 ASGI 정적 파일 검증에 사용했으며, UI 파일은 변경하거나 패치에 포함하지 않았다.

## 1. 적용 및 검증

- PC의 STEP 09-EX 백엔드가 기준이다. 이전 중간 ZIP 두 개는 적용하지 않아도 된다.
- 서버를 완전히 종료한 후 `ChristmasPlayer_STEP10_3_1_FINAL_PATCH.zip`을 프로젝트 루트 `E:\BHProjects\ChristmasPlayer`에 덮어쓴다. 현재 로컬에 독자적으로 수정한 백엔드 파일이 있으면 먼저 보존한다. 전체 백엔드 ZIP은 인수인계용이며 운영 폴더에 덮어쓰지 않는다.
- 기존 가상환경에서 아래 순서로 실행한다. 추가 패키지 설치나 재분석, DB 초기화(삭제)는 필요하지 않다.

```powershell
python -m tools.backup_database
python -m backend.database_manager
python -m unittest discover -s tests -p "test_*.py" -v
```

첫 명령은 기존 운영 DB를 읽기 전용으로 열고 SQLite backup API로 WAL의 커밋된 변경까지 일관되게 복제한다. 기본 저장 위치는 프로젝트 외부 `E:\BHProjects\ChristmasPlayer_db_backups`이며 파일명에 시각 및 고유 접미사를 붙인다. 백업이 실패하면 마이그레이션을 진행하지 않는다. 두 번째 명령은 이름이 초기화로 표시되지만, 기존 DB를 삭제하지 않고 Version 4→5를 트랜잭션으로 적용한다. 마이그레이션이 성공한 뒤 193개 테스트의 정상 통과를 확인한다. 테스트는 별도 임시 DB를 사용한다.

읽기 전용 운영 DB 검사(서버를 실행하기 전):

```powershell
python -c "from backend.database_manager import DB_PATH; import sqlite3; c=sqlite3.connect(DB_PATH.resolve().as_uri()+'?mode=ro',uri=True); print('schema_version:', c.execute('PRAGMA user_version').fetchone()[0]); print('integrity:', c.execute('PRAGMA integrity_check').fetchone()[0]); print('foreign_keys:', c.execute('PRAGMA foreign_key_check').fetchall()); print('counters:', c.execute('SELECT * FROM id_counters ORDER BY entity_type').fetchall()); c.close()"
```

기대값은 version=5, integrity=ok, foreign_keys=[]이다. 카운터는 원래 값 그대로여야 하며 운영 데이터 수치를 임의로 고정하지 않는다. 백업 복원이 필요한 경우 서버와 DB 접근 프로세스를 모두 종료하고 현재 DB 및 WAL/SHM 파일을 별도로 보존한 뒤 백업 파일을 `data/christmas.db`로 복원한다. Version 4 백업을 이전 코드와 함께 사용하거나 Version 5 코드로 다시 마이그레이션할 수 있다. 서로 다른 DB의 WAL/SHM 파일을 혼합하지 않는다.

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Swagger: http://127.0.0.1:8000/docs ; UI: http://127.0.0.1:8000/player/ . 실제 UI는 아직 mock_provider를 사용하므로 이 화면이 실제 DB와 연결됐다는 뜻이 아니다. GET `/api/playback/settings`는 신규 제어 활성화 전 상태를 확인할 수 있다. 운영 DB에서 가짜 재생 이력을 만들기 위해 select/next를 반복 호출하지 않아도 된다.

## 2. DB 변경

기존 7개 테이블 및 행을 그대로 유지하고 `playback_state` 한 테이블만 추가한다. 실제 생성 SQL: `STEP10_DATABASE_SCHEMA.sql`. 기존 Version 1~4에서 순차 갱신 가능하며 실패 시 롤백한다. 기존 ID 카운터와 기존 playback_id/created_at, 잠금, 재생 이력 및 MP3/커버는 그대로 유지된다. 재생 제어 활성화 전에 상태 행을 자동 생성하지 않는다.

| 필드 | 의미 |
|---|---|
| playlist_id | 기존 플레이리스트 FK, PK, 삭제 시 상태만 CASCADE |
| selected_mode | 다음 곡에 적용할 A/B/C |
| settings_json | 확장형 JSON 객체, 현재 구현: shuffle_enabled=false, repeat_mode=none |
| cycle_id | C 주기 번호, 신규 주기마다 증가, A/B 전환 시 번호 유지 |
| cycle_status | inactive(A/B), idle(수록 후보 없음), active, ended |
| cycle_song_ids_json | 현재 C 주기의 수록 음원 ID 및 대기 순서 |
| cycle_consumed_json | 주기에서 재생 시작된 음원 ID, 중복 없음 |
| navigation_json | 별도 탐색 경로(음원 ID 배열) |
| navigation_cursor | 현재 탐색 위치, 초기 빈 경로 -1 |
| state_revision | 변경 번호, 활성화 전 0(응답에서만), 활성화 후 1 이상 |
| updated_at | 마지막 상태 갱신 시각 |

JSON 신규 설정 누락 시 기본값 적용; 기존 미인식 설정 키 보존. 알려진 설정값은 검증한다. 현재 셔플/반복만 서버 설정으로 구현했다. 크로스페이드나 AI 임계값의 미래 설정은 기존 `settings_json`에 새 키와 로직을 추가하는 설계가 가능하지만 이번에 해당 조정 API나 임계값 변경을 구현한 것은 아니다. 재생 이력은 계속 `playback_items`에 누적하고 재사용하지 않는다. 탐색 커서 이동과 신규 주기 생성 때문에 이력을 삭제하지 않는다.

## 3. 기존 호환성 및 활성화

기존 공개 API 29개 유지. 신규 9개, 총 38개. 기존 29개 OpenAPI 연산 정의 동일, 기존 모델에서 Move/Lock에 선택적인 `expected_revision`만 추가. 다른 기존 요청 필드·응답 필드는 삭제/이름 변경 없음. 기존 C 순환 정책에 의존한 회귀 테스트의 동작 보존을 위해 신규 제어는 **PATCH /api/playback/settings를 처음 호출할 때 해당 플레이리스트에 영속적으로 활성화**한다. 단순 GET, 기존 sync 또는 DB 마이그레이션만으로는 활성화하지 않는다. 활성화 이후 기존 sync/start/finish/advance와 수록 추가/제거/복원에도 신규 주기 정책을 적용한다. GET settings는 활성화 전에도 `managed:false, state_revision:0`을 반환한다. 신규 select/previous/next/restart는 활성화 전 409. 임의 과거 탐색 경로를 생성하지 않으며 활성화 당시 current가 존재할 경우 그 곡부터 탐색 경로를 기록한다. 기존 과거 이력은 계속 조회 가능하다.

## 4. 신규 API 계약

실제 모의 데이터 ASGI 요청과 응답 전체 예제: `examples/STEP10_API_EXAMPLES.json`. 구체적인 요청 모델은 `openapi.json` 참조. 모든 성공 재생 응답은 Cache-Control:no-store. 상태 변경은 단일 트랜잭션. API 400(입력 오류), 404(기존 대기 항목 없음 등), 409(상태 충돌, 재생 불가능, 오래된 요청), 422(모델 검증), 500(DB/저장 상태 오류). 409 발생 시 재조회 후 사용자 동작을 다시 확인하고 오래된 재생 이벤트를 무조건 재전송하지 않는다.

| 메서드 | 경로 | 요청 |
|---|---|---|
| GET | /api/music/search | q/title/artist, limit 1~25 |
| POST | /api/music/metadata | source_url |
| POST | /api/playlist/restore-all | 본문 없음 |
| GET | /api/playback/settings | 없음 |
| PATCH | /api/playback/settings | expected_revision, 선택 selected_mode/shuffle_enabled/repeat_mode |
| POST | /api/playback/select | 공통 제어 필드 + song_id, 대기곡이면 target_playback_id/target_created_at |
| POST | /api/playback/previous | 공통 제어 필드 |
| POST | /api/playback/next | 공통 제어 필드 + 선택 natural/status/next_playback_id/next_created_at |
| POST | /api/playback/restart | 공통 제어 필드, 현재곡 null 상태에서만 |

### 설정

최초 활성화 요청 예: `{"expected_revision":0,"selected_mode":"A"}`. 기존 선택 모드를 보존하려면 expected_revision만 보낸다. 이미 활성화된 경우 GET settings 또는 snapshot.queue의 state_revision을 사용한다. 모드 변경/셔플/반복의 일부 필드만 PATCH 가능. 같은 값으로 다시 PATCH하면 주기 재생성 또는 재셔플을 하지 않는다. `repeat_mode`는 문자열 `none`, `all`, `one`; 기존 UI의 0/1/2를 매핑한다. A/B에서는 C 설정을 저장하지만 재생 정책에 적용하지 않는다. 현재곡의 playback_mode/identity는 변경하지 않는다. GET settings는 아래 제어 정보만 반환, PATCH는 대기열과 제어 정보를 모두 반환한다.

### 공통 제어 필드

신규 4개 이벤트 API 요청에 `expected_revision`, `playback_id`, `created_at`을 반드시 포함한다. revision은 최신 대기열 응답에서 가져온다. 현재 재생곡이 없으면 `playback_id:null, created_at:null`을 명시한다. `created_at`은 서버 응답 문자열을 변환하지 않고 그대로 보낸다. 숫자 ID만 비교하지 않는다. select의 대기곡은 `target_playback_id`, `target_created_at`도 함께 보낸다. 완료곡은 대기 항목이 없으므로 song_id와 revision, 현재곡 identity만으로 선택한다. 현재곡을 다시 선택하면 DB 상태는 그대로 유지하며 필요 시 프론트에서 현재 모드 시작점으로 seek한다. 현재 재생 상태와 파일 가용성/수록 여부를 재검증한다.

### 탐색 및 자연 종료

- `previous`: 실제 현재 재생 경과가 3초 초과이면 프론트에서 현재 모드의 첫 구간으로 이동하고 API 호출하지 않는다. 3초 이하이면 previous 호출; 이전곡 부재 시 서버 상태 그대로, 프론트는 시작점 이동. 제거되거나 파일이 없는 곡은 탐색에서 건너뛴다. 실제 이력과 별도 경로/커서 사용. 이전곡 후 수동 다음곡은 기존 앞으로의 경로 우선; 새 곡 직접 선택 시 이후 경로만 교체하고 기존 실제 이력 보존. 자연 종료도 한 곡 반복이 아닌 경우 기존 앞으로의 경로를 우선한다. 같은 곡 반복은 새 재생 항목/이력을 생성하고 탐색 경로에 연속 중복을 생성하지 않는다.
- `next`: 수동 `natural:false` 기본 종료 SKIPPED. 자연 `natural:true` 기본 PLAYED. 오류 시 `status:"ERROR"` 지정 가능. 파일 디코딩에 실패하여 정지하고 싶으면 기존 finish를 ERROR로 호출해 재생을 종료한다. C repeat one은 정상 자연 종료에만 적용되며 현재곡의 실제 모드도 C여야 한다. 선택된 C 설정이 이전 A/B곡의 종료에 소급되지 않는다. 다음 예정곡을 미리 결정하고 버퍼링했다면 `next_playback_id`/`next_created_at` 쌍도 보낸다. 앞으로 탐색할 곡이 완료곡이면 대기 ID가 없으므로 현재 identity와 revision으로 요청한다. stale 예정곡이면 409/전체 롤백.
- `restart`: 현재곡 null이며 C 주기가 종료된 경우 새 주기 생성 후 첫 곡 시작. C에 기존 대기곡이 남으면 409(기존 start 또는 수동 next 사용). 현재곡 존재 시 409. A/B는 대기열 첫 곡 시작. 정지 상태에서 수동 next도 새 주기를 시작할 수 있다.
- 기존 `start`: 대기열 첫 곡 identity 검증 후 시작. 기존 `finish`: 현재곡 종료 기록 및 대기열 갱신만, 자동 다음곡을 시작하지 않는다. 관리 모드에서도 그대로 유지한다. 따라서 C에서 자연 종료/한 곡 반복/전체 반복을 완전히 실행하려면 신규 next를 사용한다. 기존 `advance`: 현재 및 예정 대기곡 identity로 원자적 전환; 신규 정책과 예정곡이 충돌하면 409. 새 주기/완료곡/한 곡 반복 등 대기 ID가 없는 전환에는 next 사용. 기존 move/lock의 expected_revision은 선택 필드이나 신규 UI에서는 제공 권장. 수록 순서 변경 API와 실제 대기 순서 변경 API는 기존과 같이 구분한다.

### 관리 대기열 추가 필드

기존 current, waiting, playlist_id, unavailable_song_ids 및 각 곡의 playlist_item_id/audio_url/cover_url 유지. 관리 모드 활성화 후 다음 필드 추가:

```json
{"managed":true,"settings":{"selected_mode":"C","shuffle_enabled":false,"repeat_mode":"none"},"state_revision":7,"cycle":{"id":1,"status":"active","total":3,"consumed":2,"remaining":1},"completed_song_ids":["song_0001"],"navigation":{"can_previous":true,"can_forward":false,"previous_song_id":"song_0001","forward_song_id":null}}
```

cycle.total은 현재 주기 수록 후보 수(일시 파일 누락 포함), consumed는 주기에서 시작한 곡 수(현재곡 포함), remaining은 재생 가능한 대기곡 수. completed_song_ids는 현재곡 제외, 이미 소비된 재생 가능 수록곡의 ID. 실제 PLAYED/SKIPPED/ERROR 구분은 history를 사용한다. 일시 파일 누락은 unavailable_song_ids로 별도 표시하고 다시 사용할 수 있으면 동기화 시 복귀한다. 완료곡 표시를 위해 snapshot.playlist.items 또는 snapshot.songs와 매핑하고, 제거 시 playlist_item_id 사용. 재생 이력이 있는 곡의 영구 삭제 제한은 기존 DB 정책 유지. 현재곡을 수록에서 제거하더라도 현재 재생은 계속하고 자동 수록 복원은 금지한다. 새 snapshot은 기존 1번 규격으로 유지하되 queue에 위 필드 추가.

## 5. 모드별 확정 정책 및 구현 결정

- A/B: 기존 `playback_order.py` 알고리즘·기본 임계값 그대로, 종료곡은 수록 상태일 때 대기 후보로 재편입, 수동 고정 슬롯 보존, 반복/셔플 무시.
- C: 셔플 OFF 수록 순서(사용자 수동 대기 이동/고정 우선), ON은 SystemRandom으로 비고정곡만 섞고 기존 고정 슬롯 유지. 명시적인 ON 전환 및 새 주기에만 셔플, 일상 sync 때 재셔플하지 않음. 셔플 OFF 전환은 남은 비고정곡을 수록 순서로 되돌린다. 새 주기 시작 시 직전 곡이 첫 곡이면 비고정 슬롯 사이에서 교환하여 연속 중복을 가능한 한 방지한다. 고정곡은 실제 재생 시작 시 해제되고, 앞선 곡 소비나 수록 제거에 따른 상대 위치 압축은 기존 규칙과 같다.
- C 반복 없음: 마지막 곡 자연 종료 후 current=null, waiting=[], cycle.status=ended, 수록 목록 유지. 전체 반복: 한 주기 완료 후 다음 주기 생성. 한 곡 반복: 정상 자연 종료 시 현재곡 새 재생 발생, 수동 next는 무조건 다음 곡/새 주기로. 한 곡만 수록되어 있으면 수동 next도 그 곡 재생 가능. 마지막 곡 수동 next, 종료 이후 restart/수동 next는 새 주기 생성.
- A/B→C 및 재진입: 현재 재생곡과 기존 재생 위치(브라우저 책임), 수록 관계 유지. 새 C 주기 생성, 현재 재생 중인 수록곡은 새 주기에서 이미 소비된 것으로 취급해 중복 대기 방지. 셔플 OFF이면 현재 수록 위치 다음부터 순환 순서 구성. A/B 전환 시 재생 완료되었지만 수록 상태인 곡만 복원해 AI 후보로 구성. 어느 모드 전환에서도 보관곡 자동 수록 금지. 같은 모드를 다시 선택한 것은 재진입이 아님.
- 추가/복원곡은 현재 주기에 포함하여 기존 대기열 끝에 붙인다(셔플 ON 중에도 진행 중인 주기의 기존 대기 순서를 흔들지 않음). 명시 셔플 전환/새 주기에서 섞인다. 수록 제거 시 해당 곡을 주기에서 제외하고 재수록 시 현재 주기에 새로 포함. 이미 소비된 완료곡을 직접 선택해도 주기는 초기화하지 않는다. 수록 순서 변경은 다음 주기/셔플 해제에서 반영하며, 현재 대기 순서 직접 변경은 기존 queue position API 사용.
- 모의 공급자와 차이: mock의 전체 반복은 곡마다 재편입하나 서버는 전체 주기 이후에만 재편입. mock의 restart는 대기 행/고정을 재생성하나 서버는 남아 있는 고정 슬롯/기존 대기 행을 유지. mock의 backHistory는 pop과 대기열 삽입을 쓰지만 서버는 독립 탐색 커서. mock은 C 진입 시 별도 주기 리셋이 없으나 서버는 확정대로 새 주기 생성. mock은 마지막 자연 종료 때 마지막 current 표시를 유지하나 서버는 current=null로 정확히 종료 처리. 마지막 곡의 화면 표시는 프론트가 마지막 이력을 이용해 별도로 유지할 수 있음. 이 차이는 UI 디자인 변경이 아니라 STEP10-3-2 공급자 연동 시 처리해야 할 동작 차이이다.

## 6. 검색, 메타데이터, 일괄 복원 및 정적 파일

`STEP10_3_1_PARTIAL.md`의 검색/메타데이터/복원/정적 파일 API 계약은 유지된다(해당 문서의 과거 Version 4 및 미구현 상태 설명은 이 문서로 대체).
- YouTube Data API, 서버 환경변수 `YOUTUBE_API_KEY`; 키가 없으면 503. 공식 음원 여부를 검증하는 필드는 없고 Topic/공식 제목 표기 단서와 음악 카테고리를 제공하며 결과 관련도 순서를 유지한다. 조회만 실행, 다운로드/분석/DB 등록 없음. API 호출 및 저장된 음원 사용은 YouTube 이용 정책과 권리 확인 필요. API 키를 UI나 GitHub에 저장하지 않는다.
- POST restore-all은 개별 복원과 같은 재생 가능/중복 검사, 단일 DB 트랜잭션, 재다운로드/재분석 없음. 관리 C에서도 현재 주기 동기화. 응답은 restored_count, restored_song_ids, playlist. UI에서 보관곡 창 전체 복원 버튼을 구현하고 성공 후 snapshot/available 재조회, 0곡이면 비활성화. API 응답의 playlist와 queue는 별도이므로 새 상태 조회 필요.
- `/player/`는 실제 `frontend/ui_preview/index.html` 제공. css/style.css, js/mock_provider.js, js/player.js와 원본 일치 검증. CSS의 `../../../fonts/...`는 `/fonts/...`로 해석된다. 글꼴 파일 자체는 미제공으로 실제 폰트 렌더링 미검증. 지정된 파일 확장자만 제공. 프로젝트 루트, 운영 DB 및 환경파일 공개 금지. 신뢰 가능한 LAN에서만 `--host 0.0.0.0` 및 Windows 방화벽 개인 네트워크 허용. 인증 없는 서버를 인터넷에 공개하지 않는다. PC 종료 후 독립 재생/배포는 STEP 11.

## 7. 프론트엔드 연동 및 실제 재생의 경계

`STEP10_3_2_FRONTEND_START.md` 참조. API의 DB 전환은 물리적 재생·크로스페이드 성공 보장이 아니다. 재생 시작 준비/버퍼 디코딩 성공 확인, 409 시 예정 오디오 취소 및 상태 재조회, 동시 전환 차단, 브라우저 오디오 재생 위치 및 일시정지, 앨범 커버 상호작용은 다음 프론트엔드 단계에서 구현한다. A/B 크로스페이드 항상 ON, C 항상 OFF. C가 포함되는 경계는 중첩하지 않는 방안으로 프론트엔드에서 실제 전환 규칙을 검증한다. 자동 상한은 실제 청취 후 확정. 음원에 A/B/비트 데이터가 없으면 프론트에서 안전한 대체 재생 규칙 적용. 실제 서버 재시작은 브라우저 중단을 뜻하지 않으므로 현재곡 상태를 자동 종료하지 않는다. 중단 사실 확인 후 finish ERROR를 사용한다. 새로고침 후 정확한 오디오 경과 시각은 서버에 저장하지 않는다.

## 8. 검증 및 한계

STEP09-EX 142 + 독립 기능 17 + 신규 제어/마이그레이션/백업 34 = 총 193개 통과. 기존 테스트는 Version 5 및 8테이블 기대값만 변경, 나머지 기존 테스트 조건 유지. 테스트 실제 로그 및 업로드 UI 정적 경로 확인 로그: `STEP10_3_1_FINAL_TEST_RESULTS.txt`. Python 3.13.5, FastAPI 0.128.2, Starlette 0.50.0, Pydantic 2.13.5, requests 2.32.5. 사용자 requirements 환경과 버전이 다를 수 있으므로 PC 재검증 필요. 임시 DB와 파일, 모의 외부 응답으로 테스트. 실제 사용자 DB 마이그레이션, 실제 YouTube API 키/검색, 실제 음원 디코딩·청취, Safari LAN/글꼴 렌더링, 브라우저 API 연동, 독립 재생은 미검증. 신규 API는 실제 실행 예제와 OpenAPI를 포함한다. 운영 파일/폰트/프론트 파일은 패치와 전체 백엔드에 포함하지 않았다.
