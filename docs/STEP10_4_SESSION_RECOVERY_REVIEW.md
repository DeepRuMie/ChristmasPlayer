# 재생 세션 복구 검토 (구현하지 않음)

## 실제 소스 근거
- backend/main.py GET /api/playback/snapshot은 queue.current, current_playback_song(현재 분석 고정값 포함), songs, history 등을 제공. queue.current의 playback_id+created_at, playback_mode는 기존 세션 식별자/적용 모드를 제공한다.
- current_analysis_pin 및 _pin_current_analysis는 재분석 시 현재 세션 분석 필드를 고정한다. playback_state._save는 현재 identity 변경 시 고정 정보를 해제한다.
- frontend/ui_preview/js/api_provider.js는 snapshot current_playback_song으로 현재 트랙을 변환하며, context는 expected_revision과 identity를 제공한다. finishInterrupted는 POST /api/playback/finish status ERROR를 전송한다.
- frontend/ui_preview/js/player.js toggleAudio에서 브라우저 session이 없고 서버 current가 존재하면 confirm 팝업을 표시한 뒤 startAudio(..., recover=true) 호출. startAudio는 먼저 finishInterrupted, select/restart 순으로 기존 identity를 종료하고 새로 만든다. 일반 새로고침을 ERROR로 기록하는 직접 원인이다. 현재 실제 적용 모드가 아니라 selected_mode로 사전 음원 준비하는 부분도 복원 전용 흐름과 분리해야 한다.
- DB Version 5 playback_state/settings_json, playback_items에 브라우저 소유자, lease, 재생 위치, 실제 미디어 일시정지 상태가 없다. identity 및 revision은 오래된 변경 충돌을 검출하지만 동일 current의 두 브라우저에서 audio.play()하는 것을 막지 못한다. 서버 PLAYING은 논리적 현재곡이지 물리적 오디오 재생 보장이 아니다.

## 프론트엔드만 가능한 범위
동일 브라우저/탭에서 identity와 적용 mode가 일치하는 경우 current_playback_song으로 오디오를 준비하고, attachAudio만 호출하여 paused 상태로 복원. 기존 select/restart/finish를 호출하지 않는다. 로컬 체크포인트는 playlist_id, playback_id, created_at, mode, 논리 재생 위치(구간 누적 경과초), 갱신 시각으로 저장. 새로고침을 위한 sessionStorage, 브라우저 재시작 지원이 필요하면 localStorage(같은 origin). 현재 구간 배열을 기준으로 범위 검증 및 실제 오디오 위치 환산. 재생 버튼 명시 클릭 전 audio.play() 금지. identity나 mode가 다르면 체크포인트 폐기, 위치 누락은 0초. timeupdate 1~3초 간격/일시정지/seek/pagehide 시점 저장, 네트워크 단절에도 로컬 저장. 저장 누락·갑작스러운 종료 시 마지막 체크포인트만 복원 가능. 기존 이전곡 기준/재분석 pin/순환 상태에 영향 없음. 단 로컬 저장만으로 다른 기기나 다른 탭이 실제 재생 중인지 확인하지 못함. 현재 다중 기기 안전장치를 무조건 제거해서는 안 된다.

## 권장 백엔드 지원 (별도 정책 승인 후)
- 단일 서버 프로세스/단일 플레이리스트 기준, 기존 settings_json에 별도 내부 키를 두어 DB Version 5 유지 가능. 현재 view는 일부 내부 키만 제외하므로 소유권 비밀값을 절대 응답 settings로 노출하지 않도록 별도 필터 필요.
- 서버 발급 소유권 토큰 + 단기 lease/heartbeat, identity에 바인딩. 동일 탭 새로고침 시 기존 토큰으로 재접속하고 새 generation을 받아 이전 연결을 fencing. 다른 기기는 활성 lease가 있으면 재생권 거부(409) 및 안내. lease 만료 시 기존 logical current/이력은 유지, 자동 ERROR 금지. 명시적인 인수 또는 만료 후 claim을 구분. 브라우저 탭 복제/토큰 복제 및 응답 순서 역전 테스트 필요.
- 제안 API(확정 아님): POST /api/playback/session/claim, POST /api/playback/session/heartbeat, PATCH /api/playback/session/checkpoint, POST /api/playback/session/release. claim 시 current identity 확인, 현재 소유자 여부와 만료 상태 검증. 기존 모든 재생 상태 변경 경로(start/advance/finish/select/previous/next/restart 등)에서 활성 소유권 검증을 강제해야 한다. 기존 API의 선택적 필드/명시적 활성화에 관한 호환성 정책 먼저 합의. 토큰은 로그·스냅샷·URL에 넣지 않음.
- 위치 공유가 필요한 경우 서버에 identity+mode+elapsed+updated_at 체크포인트를 저장한다. 예: 5초 주기 heartbeat, 15~30초 임시 lease(정책 예시, Safari 백그라운드 타이머 실측 후 결정). heartbeat/체크포인트는 순서 상태 revision과 독립 관리해 불필요한 대기열 충돌 방지, identity 검증은 반드시 수행. 현재 세션의 다음 곡 전환 시 이전 checkpoint를 무효화. 서버 재시작 시 lease를 갱신 또는 만료 처리하되 current/position은 보존.
- 브라우저가 네트워크 단절 또는 lease 상실 시 재생을 중지하도록 구현 필요. 서버만으로 이미 버퍼링된 오디오를 강제로 정지할 수 없고, 완전한 다중기기 충돌 방지는 클라이언트 협력 및 인증이 필요하다. iPad 화면 잠금/백그라운드 시간 제한, 탭 복제, Wi-Fi 단절, 다중 기기 takeover를 검증.
- 별도 영구 세션 이력이나 다중 사용자가 필요하면 테이블 확장이 유리할 수 있으나 현재 단일 플레이리스트에 신규 테이블은 필수 아님.

## 추천 순서
검색 실험/연동 후 프론트엔드와 별도 확정. 우선 동일 탭의 identity 기반 일시정지 복원과 체크포인트를 설계하되 소유권 없는 재생 허용은 보류. 단일 기기 운영 정책을 명시할지 또는 서버 lease까지 구현할지 결정한다. 파티 전에는 안정성 우선. 이번 패치는 세션 복구 코드, API, DB, 프론트엔드를 변경하지 않았다.
