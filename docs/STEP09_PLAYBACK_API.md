# STEP 09 — 재생 관리 API 연동 (3차)

## 범위 및 기존 코드 유지

DB 스키마 Version 4, 7개 테이블을 유지한다. 음원 분석, 다운로드, 커버, 프론트엔드 및 1차 순서 알고리즘은 변경하지 않는다. 기본 플레이리스트는 기존 API와 동일하다. 실제 오디오 재생을 수행하는 API는 아니며, 브라우저 재생 이벤트에 따른 논리적 상태를 관리한다.

- 신규 자동 등록, 보관곡 재수록, 기존 URL 재활용, 수록 제거는 재생 대기열 동기화와 같은 트랜잭션에서 처리한다. 분석 및 MP3 파일 존재 여부가 모두 확인된 수록곡만 신규 대기 항목에 포함한다.
- 영구 삭제 시 자동 생성된 미재생 WAITING 행은 수록 관계와 함께 정리한다. PLAYING 또는 실제 종료 이력, 시작 기록이 있는 대기 항목, 소속 목록 없는 참조는 기존처럼 삭제를 제한한다. 파일 삭제 실패 시 기존 파일/DB 복구 정책을 유지한다.
- 기존 `/api/playlist`의 수록 순서는 저장 목록 순서이다. 실제 재생 순서는 `/api/playback/queue`가 제공한다. 기존 PATCH/PUT 수록 순서 변경 API는 호환성을 위해 유지하며, 실제 대기열의 수동 이동 및 고정에는 반드시 새로운 대기열 API를 사용한다. 기존 수록 항목 ID와 재생 항목 ID는 서로 다르다.
- 자동 순서 결정 기본 정책은 1차 모듈과 동일하며 항상 적용한다. 자동 정렬 자체의 사용자 ON/OFF 설정은 아직 추가하지 않았다(크로스페이드 Auto와 별개).

## API 목록 (9개 신규, 기존 20개 유지)

| 메서드 | 경로 | 입력 | 반환 |
|---|---|---|---|
| GET | /api/playback/queue | 없음 | 현재곡 및 대기곡 |
| POST | /api/playback/sync | `{"playback_mode":"A"}` 또는 `{}` | 동기화/자동 정렬 결과 |
| PATCH | /api/playback/queue/{playback_id}/position | `{"position":1,"created_at":"조회값"}` | 이동/고정 후 상태 |
| PATCH | /api/playback/queue/{playback_id}/lock | `{"is_locked":false,"created_at":"조회값"}` | 고정 변경 후 상태 |
| POST | /api/playback/start | `{"playback_id":1,"created_at":"조회값"}` | 재생 시작 후 상태 |
| POST | /api/playback/finish | `{"playback_id":1,"created_at":"조회값","status":"PLAYED"}` | 종료/재정렬 후 상태 |
| POST | /api/playback/advance | `{"playback_id":1,"created_at":"조회값","next_playback_id":2,"next_created_at":"조회값","status":"PLAYED"}` | 종료/다음 시작 원자적 처리 |
| GET | /api/playback/history | 없음 | 종료 이력, total |
| GET | /api/playback/snapshot | 없음 | 독립 재생 데이터 규격의 기반 |

모든 성공 응답은 HTTP 200, Cache-Control: no-store. 유효성 오류 422(요청 모델), 400(범위 등 도메인 입력), 404(대기 항목 없음), 409(현재/예정 항목 변경, 이미 재생 중 등 충돌), 500(DB 또는 저장 상태 오류). 실패 시 재조회하여 실제 상태를 확인한다. 재생 시작/종료/이동/잠금 요청에는 조회한 `created_at`을 문자열 그대로 전달해야 한다. `advance`는 두 항목의 식별자와 생성 시각이 필요하다. 재생 이벤트 API에서 자동 재다운로드나 음원 분석은 발생하지 않는다.

### 상태 응답

`playlist_id`, `current`(null 또는 PLAYING 항목), `waiting`(순서 배열), `unavailable_song_ids`(현재 수록 목록 중 분석 또는 파일 누락)로 구성된다. 각 항목에 `playback_id`, `song_id`, `playlist_id`, `request_id`(현재 미연결이면 null), `position`, `status`, `playback_mode`, `created_at`, `started_at`, `ended_at`, `is_locked`, `title`, `artist`, `energy`, `bpm`, `playlist_item_id`(목록에서 제거되었으면 null), `audio_url`, `cover_url`을 제공한다. `position`은 WAITING에 대해서만 1부터 연속적으로 관리한다. 종료 이력의 위치는 변경하지 않는다.

기존 수록곡이 있더라도 아직 대기열이 생성되지 않은 Version 4 DB는 `POST /api/playback/sync`로 처음 동기화해야 한다. GET은 기존 대기열을 변경하지 않는다(기본 플레이리스트가 없으면 기존 규칙대로 생성). 파일이 서버 외부에서 삭제되었으면 다음 GET의 `unavailable_song_ids`로 알 수 있고, 명시적 sync 또는 상태 변경 때 대기 후보에서 제외한다. 파일 확인과 실제 디코딩은 다르므로 재생 오류는 프론트엔드가 보고해야 한다.

### 재생 흐름

1. 처음 시작할 때 sync로 최신 수록곡과 모드를 반영한 후 첫 WAITING 항목과 생성 시각을 확인한다. 빈 목록이면 start를 호출하지 않는다.
2. 재생을 개시하는 호출자가 start를 사용한다. 서버 자체는 실제 오디오를 재생하지 않는다. 예정 항목이 바뀌면 HTTP 409를 반환한다.
3. 현재곡을 완료, 건너뛰기 또는 오류로 기록할 때 finish를 사용한다. status는 PLAYED/SKIPPED/ERROR 중 하나이다. 다음 곡을 동시에 시작하는 논리적 이벤트에는 advance를 사용한다. stale next이면 이전 곡 종료까지 전체 롤백한다.
4. A/B/C 모드 변경은 sync의 playback_mode 또는 start/finish/advance의 선택적 playback_mode 필드로 전달한다. 현재 PLAYING 모드는 변경하지 않는다. 모드 미지정 시 대기곡 → 현재곡 → 최근 이력 → A 순으로 사용한다. 완전히 빈 대기열에 대한 사용자 모드 선호는 현재 별도 영속화하지 않으므로 프론트엔드가 새 동기화 시 선택 모드를 전달한다.
5. 현재곡을 목록에서 제거해도 현재 재생은 유지하며 완료 후 재편입하지 않는다. 재생 시작 시 해당 곡 잠금은 해제한다. 서버 재시작만으로 PLAYING을 ERROR로 변경하지 않는다. 실제 중단 확인 후 해당 항목에 finish(status=ERROR)를 보내 복구한다.
6. 크로스페이드 동안 물리적으로 오디오 두 개가 동시에 재생되더라도 DB의 논리적 현재곡은 하나이다. 다음곡 사전 로딩과 재생 예약 중 수록 변경/수동 이동으로 예정곡이 바뀔 수 있다. 프론트엔드에서 재조회 및 409 처리, 물리적 전환과 논리 이벤트 시점(실패 시 취소/재동기화)을 구현·검증해야 한다. API에는 전환 전용 예약/취소 토큰이 아직 없다. 실제 재생 결과와 서버 상태를 동시에 보장하는 기능으로 해석하면 안 된다.

## 독립 재생 규격 기반

`GET /api/playback/snapshot`은 `schema_version:1`, `playlist`, `queue`, `history`(오래된 시작 순), `songs`(보관 음원 포함), `pending_requests`, `order_policy`(recent_group_size=3, energy_threshold=0.03, bpm_threshold=15.0)를 반환한다. 각 songs 항목에는 기존 전체 분석 구조와 재생 구간 및 시간, audio_available, audio_url, cover_url이 포함된다. `analysis.structure.beats/downbeats/beat_positions`는 해당 분석 결과에 존재할 때 그대로 제공하며 과거 음원에 필드가 없을 수 있다. 재생 구간은 기존 `playback_modes`의 초 단위 start/end 배열을 사용한다. 실제 독립 배포에서는 API URL을 접근 가능한 파일 경로로 매핑하고 브라우저 저장 상태 및 JavaScript 순서 알고리즘을 연동해야 한다. 이 스냅샷은 운영 중인 서버에서 읽는 데이터로, 자체적으로 오프라인 재생이나 파일 배포를 구현하지 않는다. 데이터와 파일 내보내기, 배포 및 실제 Safari 재생은 후속 단계 범위이다.

## STEP 10 이관 크로스페이드 정책

- A/B 상시 ON, C 상시 OFF. A/B의 Auto ON/OFF만 제공. 수동 0.5~5초, 중앙 비트 자동 정렬. Auto ON은 경계에 가까운 적합한 다운비트를 중심으로 앞뒤 한 마디씩 전환을 시도한다. 중앙 대칭과 마디 길이 보존이 충돌하거나 구간이 부족하면 대체 정책을 청취 검증 후 확정한다.
- 자동 모드 최대 전환 시간은 수동 범위와 별도 설정으로 두고 5초를 초기 제안값으로 실제 청취 후 확정한다. 재생 속도 및 음정은 변경하지 않는다. 아직 시작하지 않은 전환에 설정 변경을 반영한다. 진행 중인 전환은 유지한다는 기존 제안 정책을 적용 검토한다.
- 모드 변경은 현재 곡 유지/다음 곡부터 적용. A/B와 C가 전환되는 경계의 겹침 여부와 B 모드 내부 전환 처리, 비트 데이터 부족 시 대체 동작은 프론트엔드 연동 시 명시적으로 검증한다. 이번 단계는 음원 분석 및 크로스페이드 알고리즘을 수정하지 않는다.

## 검증

`python -m unittest discover -s tests -p "test_*.py" -v`

기존 127개, 신규 API 통합 테스트 15개. 임시 DB, 모의 음원 및 네트워크를 사용하며 운영 DB에는 접근하지 않는다. 실제 사용자 환경에서 재검증 후 Swagger로 sync 및 조회를 확인하면 된다. start/advance/finish는 실제 재생 이력을 생성하므로 운영 DB에서 단순 시연용으로 반복 호출하지 않아도 된다. 실제 오디오 및 아이패드 테스트는 후속 단계이다.
