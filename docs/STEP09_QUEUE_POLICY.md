# STEP 09 — 재생 대기열 및 이력 관리 (2차)

## 적용 범위

- `backend/database_manager.py`: SQLite 3 → 4 자동 갱신. 기존 `playback_items`에 `is_locked INTEGER NOT NULL DEFAULT 0 CHECK(is_locked IN (0, 1))` 추가. 기존 7개 테이블, 기존 행, 기존 ID 카운터 유지. 구버전 1/2도 순차적으로 갱신함.
- `backend/playback_manager.py`: SQLite 재생 상태 관리 및 1차 `recommend_order()` 연동.
- 기존 테스트의 스키마 버전 기대값 갱신, 신규 마이그레이션·재생 모듈 테스트 추가.
- `main.py`, 기존 플레이리스트 API, 분석·다운로드·커버 모듈, 프론트엔드는 변경하지 않음. 운영 DB에는 아직 실제 대기열을 생성하지 않음.

## 대기열 규칙

- 목록에 수록되고 분석된 곡만 대상으로 함. 현재 재생곡을 제외한 수록곡을 각각 한 번씩 대기열에 유지함. 실제 MP3 파일 존재 여부는 API 연동 시 검증함.
- 동기화 시 제거된 미재생 대기 행은 삭제하고 남은 위치를 1부터 연속적으로 조정함. 새 수록곡을 추가함. 재생 중인 곡이 목록에서 제거되어도 현재 재생은 유지하고 완료 후 다시 추가하지 않음.
- 수동 이동 시 실제로 옮긴 곡만 잠금. 자동 정렬은 고정 슬롯을 유지함. 직접 이동, 앞 곡 소비 또는 곡 제거로 인해 다른 곡의 상대 위치 번호가 바뀌는 것은 허용함. 수동 잠금 해제 가능.
- 고정곡이 재생을 시작하면 대기열에서 소비되므로 해당 잠금을 해제함. 종료된 곡은 목록에 남아 있다면 잠금 없이 새 대기 항목으로 다시 등록. 자동 정렬 시 직전 곡은 마지막 우선순위. 이는 반복 가능한 대기열 정책이며 자동 재생 시작 자체는 호출자가 제어함.
- 실제 재생을 시작한 이력(PLAYED/SKIPPED/ERROR, started_at 존재)을 최근성 기준으로 사용함. 시작이 기록되지 않은 이력은 순서 판단에서 제외함. 시간 순서 및 ID로 정렬하며 해당 플레이리스트 기준으로 조회함.
- 논리적으로 현재 재생 중 항목은 하나. 크로스페이드에서 실제 오디오 두 개가 겹치는 동안의 상태 전환 이벤트는 프론트엔드 연동 시 확정함.
- 모드를 변경하면 WAITING만 변경하고 PLAYING 및 종료 이력의 모드는 유지함. 명시하지 않은 경우 기존 대기곡의 모드, 현재곡, 최근 종료 이력, A 순으로 사용함. 완전히 빈 대기열 상태의 사용자 모드 설정 및 자동 정렬 활성 상태의 별도 영속화는 아직 구현하지 않음.

## 함수

- `get_queue(playlist_id)`: 변경 없는 현재곡·대기열 조회.
- `get_history(playlist_id)`: 종료 이력 조회.
- `sync_queue(playlist_id, playback_mode=None, *, policy=DEFAULT_POLICY, auto_order=True)`: 수록곡 동기화 및 선택적 자동 정렬.
- `sync_queue_in_transaction(db, playlist_id, playback_mode=None, *, policy=DEFAULT_POLICY, auto_order=True)`: 향후 수록 변경과 동일 트랜잭션에서 호출하기 위한 함수.
- `move_waiting(playlist_id, playback_id, position, *, expected_created_at=None)`: 사용자 이동 및 잠금.
- `set_locked(playlist_id, playback_id, is_locked, *, expected_created_at=None)`: 잠금 설정/해제. 자동 정렬은 별도 호출.
- `start_next(playlist_id, playback_mode=None, *, expected_playback_id=None, expected_created_at=None, policy=DEFAULT_POLICY, auto_order=True)`: 재생 시작 기록. 이미 재생 중이라면 충돌.
- `finish_playback(playlist_id, playback_id, status='PLAYED', *, next_mode=None, expected_created_at=None, policy=DEFAULT_POLICY, auto_order=True)`: 현재곡 종료 기록 및 대기열 재구성.
- `advance_playback(playlist_id, playback_id, next_playback_id, *, status='PLAYED', next_mode=None, expected_created_at=None, next_created_at=None, policy=DEFAULT_POLICY, auto_order=True)`: 종료/예정곡 시작을 원자적으로 처리. 예정곡 변경 시 전체 롤백.
- `recover_interrupted(playlist_id, *, next_mode=None, policy=DEFAULT_POLICY, auto_order=True)`: 실제 재생 중단이 확인된 경우에만 ERROR로 기록하는 복구 함수. 서버 재시작만으로 실제 브라우저 재생 중단을 단정하지 않음.
- 독립 함수의 `db_path` 키워드로 임시 DB 테스트 가능.

`playback_id`는 기존 SQLite INTEGER PRIMARY KEY를 유지하므로 삭제된 대기 행의 ID가 재사용될 수 있음. 생성 시각은 마이크로초 단위로 기록하며, API 연동에서는 `playback_id`와 `created_at`을 함께 검증하는 방식으로 오래된 요청을 차단할 예정. 다중 사용자 요청의 권한, 실제 브라우저 이벤트, 재생 예약과의 경합은 API 및 프론트 연동 단계에서 검증해야 함.

기존 영구 삭제 정책은 `playback_items` 참조가 존재하면 삭제 제한. 제거된 미재생 대기 행은 동기화 시 삭제하므로 실제 재생 이력이 없는 곡은 이후 영구 삭제 가능함. 기존 수록 변경 API와 같은 트랜잭션에서 동기화하는 연결은 다음 단계에서 수행해야 함.

## 검증

`python -m unittest discover -s tests -p "test_*.py" -v`

기존 100개 테스트 및 신규 27개 테스트(재생 관리 26개 + v3 데이터 보존 마이그레이션 1개). 운영 PC의 DB는 사용자 적용 후 검증 필요. 실제 음원과 브라우저 재생은 이번 작업 범위가 아님.
