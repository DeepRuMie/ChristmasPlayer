# [개발 03] 프론트엔드 — STEP 10-3-2 시작 지침

STEP 10-3-1 백엔드 보완 구현 완료. 최신 백엔드 인수인계 ZIP과 사용자 PC의 최신 `frontend/ui_preview`를 기준으로 진행한다. 반드시 `docs/STEP10_3_1_FINAL.md`, `openapi.json`, `docs/examples/STEP10_API_EXAMPLES.json`을 먼저 읽는다. 이전 STEP09 명세와 부분 완료 문서는 과거 기준이므로 신규 제어 정책은 최종 명세가 우선한다. 사용자 PC의 마이그레이션 및 테스트 결과가 확인되면 실제 API 공급자 개발을 시작한다.

## 구현 순서

1. 최신 UI의 레이아웃, CSS, 글꼴, 앨범 커버 터치 파동 효과 등 사용자 확정 디자인 유지. mock_provider와 기존 player.js의 공급자 호출 지점을 확인한다. 모의 데이터 공급자의 동작 차이는 최종 명세의 5절을 우선한다. API 호출은 비동기이므로 중복 클릭/전환 및 오류 처리 추가. 실제 주소는 `/player/`, API는 상대경로 `/api/...` 사용.
2. GET `/api/playback/settings`. `managed:false`이면 PATCH `/api/playback/settings`에 `expected_revision:0`만 전달하거나 사용자가 선택한 초기 모드를 지정하여 활성화. 기존 관리 상태이면 현재 selected_mode와 설정을 그대로 사용. GET snapshot에서 playlist, songs, queue, history, pending_requests를 로딩. 보관곡은 GET `/api/playlist/available`. 현재 오디오 세션이 실제로 존재하지 않는데 current가 남아 있으면 중단을 확인한 후 finish ERROR로 복구(임의로 가짜 재생 이력을 만들지 않는다).
3. queue.current / waiting을 실제 UI로 렌더링. C 완료곡은 queue.completed_song_ids와 playlist.items를 연결하여 표시. song_id, playlist_item_id, playback_id, created_at을 혼용하지 않는다. 대기열 드래그는 PATCH queue/{playback_id}/position + created_at + position + expected_revision. 보관곡 단건 복원/전체 복원/수록 제거 후 snapshot+available 재조회. 전체 복원 버튼은 보관곡 모달 헤더에 사용자가 확정한 디자인을 유지하며 추가하고 비어 있으면 비활성화. 실제 현재곡 제거 UI는 기존 모의 UI 제약(현재곡 제외)을 유지해도 됨.
4. 검색/URL 조회는 `/api/music/search`, `/api/music/metadata`. 조회 결과의 title/artist는 추정값일 수 있으므로 수정 가능. 기존 POST /api/requests는 이용 권한을 확보한 음원의 신청에 사용. API 키 프론트에 작성 금지. 검색 503/429 등 오류 표시. 검색 클릭에만 요청하고 타이핑마다 조회하지 않음. 외부 API 이용 정책 및 권리 확인은 필수.
5. 모드/반복/셔플 변경은 PATCH settings. selected_mode와 현재곡 playback_mode를 분리한다. C 모드 재진입 시 새 주기, 수록 목록 및 현재 재생 유지, 보관곡 자동 복원 금지. 셔플/반복 UI 값 0/1/2 ↔ none/all/one. A/B에서는 해당 설정이 재생에 적용되지 않음. 이전곡 >3초는 현재 구간 seek(서버 호출 없음); <=3초는 previous. 임의곡은 select. next(natural false/true), restart 사용. 각 요청에는 최신 revision과 current identity(없으면 둘 다 null), 대기곡 선택 또는 예약은 대상 identity 포함. 409면 최신 snapshot으로 동기화하고 예약 오디오 취소. 현재곡을 재선택하는 경우 DB 이력이 바뀌지 않으므로 UI 필요에 따라 seek. 전체 종료 시 current=null이고 cycle.status=ended; 기존 마지막 커버 표시는 선택적으로 UI에서 마지막 이력 참조.
6. 오디오 재생 엔진: 실제 분석 구간 A/B/C 적용, 음원 `/api/songs/{id}/audio`, 커버 `/api/songs/{id}/cover`; 비트/다운비트 배열 및 구간 정보는 snapshot.songs에서 조회. 현재곡 모드 변경 금지. A/B 항상 크로스페이드 ON, C OFF. 사용자 확정 수동 0.5~5초 및 Auto 정박 정책 유지, 자동 최대값은 청취 시험 후 결정. 미분석 비트/구간 대체 처리와 네트워크/오디오 오류 복구 필요. 실제 버퍼·DB 전환 시점은 함께 검증.
7. PC와 iPad 실제 연결 검증. 백엔드 추가 변경이 필요하면 `[개발 02] 플레이리스트 관리` 채팅으로 이동 안내 및 변경 요구/관련 API/재현 정보를 전달한다. PC 종료 후 독립 재생과 배포는 STEP 11.

## 현재 검증

개발 환경 193/193 통과, 38개 API, DB Version 5. 정적 파일의 응답이 제공된 최신 UI 원본과 일치함을 확인했다. UI 파일은 수정하지 않았다. 실제 운영 DB 마이그레이션, 실제 키/음원/브라우저/iPad 재생은 아직 확인하지 않았다. 운영 PC에는 적용용 통합 패치 하나만 사용하며, 전체 ZIP은 전달/참조용이다.
