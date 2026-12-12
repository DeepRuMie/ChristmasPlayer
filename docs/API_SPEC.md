# API 계약 — 백엔드 1.6.0 / STEP 09

기준 소스 backend/main.py, 실제 생성된 openapi.json. OpenAPI의 일부 응답 schema가 string으로 표현되나 실제 반환은 아래 JSON 객체다. 경로를 재설계하지 않는다. 로컬 주소 http://127.0.0.1:8000. 실제 iPad에서 localhost는 iPad 자체이므로 접근 가능한 호스트를 별도 설정해야 한다.

## 전체 공개 API 29개
| 메서드/경로 | 입력 | 정상 결과 |
|---|---|---|
| GET / | 없음 | 200 message,status |
| GET /health | 없음 | 200 status |
| POST /api/requests | JSON title, artist(선택), source_url; query auto_process=true 기본 | 201 message,request; 자동 흐름 reused,processing |
| GET /api/requests | 없음 | 200 version,total,requests |
| POST /api/requests/{request_id}/prepare | 경로 ID | 200 예약 ID/파일 경로 및 request |
| POST /api/requests/{request_id}/import | raw MP3, Content-Type audio/mpeg 또는 application/octet-stream | 200 기존 등록·분석 결과 |
| POST /api/requests/{request_id}/download | 경로 ID | 200 다운로드·분석 결과 |
| POST /api/requests/{request_id}/analyze | 경로 ID | 200 분석·등록 결과 |
| DELETE /api/requests/{request_id} | 경로 ID | 200 삭제 결과 |
| DELETE /api/songs/{song_id} | 경로 ID | 200 영구 삭제 결과; 재생 참조 제한 |
| GET /api/songs/{song_id} | 경로 ID | 200 {song} |
| GET /api/playlist | 없음 | 200 playlist,pending_requests |
| GET /api/playlist/available | 없음 | 200 version,total,songs |
| POST /api/playlist/songs | {song_id} | 201 {playlist} |
| DELETE /api/playlist/songs/{item_id} | 수록 ID | 200 {playlist} |
| PATCH /api/playlist/songs/{item_id}/position | {position} | 200 {playlist}; 수록 순서만 |
| PUT /api/playlist/order | {item_ids:[정수,...]} | 200 {playlist}; 수록 순서만 |
| GET /api/playback/queue | 없음 | 200 큐 상태 |
| POST /api/playback/sync | {playback_mode:"A"} 또는 {} | 200 큐 상태 |
| PATCH /api/playback/queue/{playback_id}/position | {position,created_at} | 200 큐 상태; 이동한 곡 잠금 |
| PATCH /api/playback/queue/{playback_id}/lock | {is_locked,created_at} | 200 큐 상태 |
| POST /api/playback/start | {playback_id,created_at,playback_mode?} | 200 큐 상태 |
| POST /api/playback/finish | {playback_id,created_at,status?,playback_mode?} | 200 큐 상태 |
| POST /api/playback/advance | {playback_id,created_at,next_playback_id,next_created_at,status?,playback_mode?} | 200 큐 상태; 원자적 종료/시작 |
| GET /api/playback/history | 없음 | 200 playlist_id,total,history |
| GET /api/playback/snapshot | 없음 | 200 전체 재생 데이터 |
| GET /api/songs | 없음 | 200 version,total,songs |
| GET /api/songs/{song_id}/audio | 경로 ID, 선택 Range 헤더 | 200/206 audio/mpeg |
| GET /api/songs/{song_id}/cover | 경로 ID | 200 image/jpeg 또는 기본 image/svg+xml |

HEAD /api/songs/{song_id}/audio는 구현되어 있으나 Swagger에서는 제외되어 29개 계산에 포함하지 않음. 상세 오류/입력 제약은 openapi.json 및 실제 소스 참조.

## 신청 UI
일반 사용자는 POST /api/requests만 사용. title 1~200, artist 최대 200, source_url 1~2048 문자, 공백 제거. 정상 신청 201은 접수 완료이지 분석 완료가 아니다. pending_requests의 processing_state(queued/downloading/analyzing/failed), processing_error, request_id로 진행 표시. 다운로드 백분율은 미제공. 재시도는 동일 URL 재신청. 기존 URL 재활용 시 reused=true, processing=false. 자동 신청은 다운로드 허용 URL만 받는다. 중복은 409, 허용되지 않는 소스는 422. 수동 API prepare/import/download/analyze는 관리/유지보수 용도, 일반 사용자 UI의 필수 단계가 아니다.

## 큐/목록 및 오류
- playlist.items는 수록 목록. queue.waiting은 실제 예정 순서. 현재곡 queue.current(null 가능). 둘의 순서 동일하다고 가정 금지. waiting.position 1부터 연속. 실제 재생 이력은 별도 history.
- 큐 항목: playback_id, song_id, playlist_id, request_id, position, status, playback_mode, created_at, started_at, ended_at, is_locked, title, artist, energy, bpm, playlist_item_id, audio_url, cover_url. created_at 원문 문자열 보존. SQLite rowid 재사용 가능.
- 현재·다음 ID 검증 실패 409, 입력 오류 400/422, 항목 없음 404, DB 오류 500. 오류 detail은 문자열 또는 검증 오류 배열. 영구 삭제는 현재/이력 참조가 있으면 제한; 미재생 대기 행은 정리 가능. 일반 목록 삭제와 다름.
- queue GET은 큐를 재정렬하지 않음(기본 목록 없으면 생성될 수 있음). 최초 동기화 POST sync. 외부 MP3 삭제 후 unavailable_song_ids로 발견 가능, 명시 sync로 반영. audio_available은 분석완료 및 파일 검사 기준이며 브라우저 디코딩 성공 보장은 아님.
- 종료 status 기본 PLAYED, SKIPPED/ERROR 허용. playback_mode는 A/B/C 혹은 생략. 이미 현재곡이 존재하거나 다음곡이 바뀌면 충돌. 실제 start/advance/finish는 사용자 재생 시 호출.
- 보관 목록 조회는 available 전용 API로 중복 영상 ID 및 처리 중 신청, 파일 누락, 분석 미완료를 제외. snapshot.songs 전체를 무조건 보관 리스트로 사용하면 중복 정책 위반 가능.

## snapshot Version 1
최상위 schema_version, playlist, queue, history, songs, pending_requests, order_policy. 실제 응답 전체 샘플 docs/examples/playback_snapshot.example.json. sample은 2026-12-07 사용자 Swagger 결과의 기록, 현재 운영 DB가 아니다.
- playlist: id,name,description,created_at,updated_at,song_count,playback_durations,known_playback_durations,missing_duration_counts,song_ids,items.
- songs: id,title,artist,source_url,audio{filename,duration,format},analysis,highlight,review_status,playback_modes,playback_durations,cover_url,audio_url,audio_available. 일부 분석 및 모드 필드는 누락/null 가능.
- analysis.structure: bpm, beats, downbeats, beat_positions, segments, activation_fps. analysis.bpm,energy는 순서 결정에 사용. 구간 기준 단위 초.
- API URL은 상대 경로. 서버 연결 시 API base로 resolve, 정적 배포 시 실제 음원/이미지 주소로 별도 매핑. snapshot만 있으면 재생된다고 가정하지 않음. 독립 모드는 로컬 상태·JS 알고리즘 및 저장소 연결을 별도로 구현.

추가: 현재 CORS 미들웨어, 사용자 인증/권한, 정적 프론트 제공 라우트, 공유 재생 세션, 실시간 푸시, 진행률 백분율, 오디오 예약 토큰은 없다. 개발용 same-origin 프록시/서버 구성 또는 필요한 경우 담당 백엔드 채팅에서 최소 변경을 협의한다. 인증 없는 서버를 외부 공개하지 않는다.
