# 데이터베이스 명세

- SQLite `data/christmas.db`, 스키마 Version 4(PRAGMA user_version). WAL, foreign_keys ON, busy_timeout 5000ms, 명시 트랜잭션. 실제 생성한 SQL 전체는 DATABASE_SCHEMA.sql 참조용(운영 DB에 직접 실행 금지).
- songs: song_id PK, title, artist, source_url, audio_filename UNIQUE, duration, audio_format, review_status.
- audio_analysis: song_id PK/FK(songs CASCADE), analyzed, analyzed_at, bpm, energy, analysis_json, highlight_json, playback_modes_json, playback_durations_json. JSON 검증 제약.
- requests: request_id PK, title, artist, source_url, status(received/waiting_audio/importing/analyzing/registered), requested_at, completed_at, song_id FK CASCADE, reserved_song_id UNIQUE(파일 저장 전 예약, FK 아님), audio_filename, auto_process, processing_error.
- playlists: playlist_id PK, name, description, created_at, updated_at. 사용자에게는 기본 목록 하나.
- playlist_songs: item_id PK, playlist_id FK CASCADE, song_id FK CASCADE, position, added_at. (playlist_id,position) 및 (playlist_id,song_id) 고유. 수록 순서.
- playback_items: playback_id PK, song_id FK RESTRICT, playlist_id FK SET NULL, request_id FK SET NULL, position, status(WAITING/PLAYING/PLAYED/SKIPPED/ERROR), playback_mode(A/B/C), created_at, started_at, ended_at, is_locked. 대기열 및 이력. 4 버전에서 is_locked 추가.
- id_counters: entity_type PK(request/song/playlist), last_id. request_0001/song_0001/playlist_0001 형식. 발급 후 재사용 금지. generate_id는 독립 쓰기 트랜잭션이므로 다른 쓰기 트랜잭션 전에 호출. item_id/playback_id는 별도 INTEGER PK, 삭제 후 재사용 가능.
- 실제 MP3: audio/{song_id}_곡 제목 - 가수명.mp3(가수 생략 가능), covers/{song_id}.jpg. 커버 실패 시 SVG 응답. 수록 제거 시 파일과 분석 보존. 영구 삭제는 파일/DB 보호 정책과 FK 제한 확인. SQLite/파일 변경은 완전한 장애 원자성을 보장하지 않음.
- Version 3→4 자동 갱신은 행과 카운터 보존. 초기화 명령은 데이터 초기화(삭제)가 아님. 운영 초기화는 STEP 11의 별도 작업. 기존 JSON은 DB 미존재 시 자동 이전하지 않으며 tools/migrate_json_to_sqlite.py는 빈 DB에 대한 명시적 이전 전용.

## 실제 DB 읽기 전용 최종 확인(선택, 기존 데이터 변경 없음)
운영 PC 프로젝트 루트에서 서버를 종료할 필요 없이 다음 명령 실행 가능. 쓰기 연결/자동 초기화 없음. 파일 누락 시 오류가 나며 새 DB를 만들지 않는다.
```powershell
python -c "import sqlite3; from pathlib import Path; p=Path('data/christmas.db').resolve(); c=sqlite3.connect(p.as_uri()+'?mode=ro', uri=True); print('Version:', c.execute('PRAGMA user_version').fetchone()[0]); print('Integrity:', c.execute('PRAGMA integrity_check').fetchone()[0]); print('FK:', c.execute('PRAGMA foreign_key_check').fetchall()); print('Counters:', c.execute('SELECT * FROM id_counters').fetchall()); print('Counts:', [(t,c.execute('SELECT COUNT(*) FROM '+t).fetchone()[0]) for t in ('songs','audio_analysis','requests','playlists','playlist_songs','playback_items')]); c.close()"
```
정상 기대값: Version 4, Integrity ok, FK []. 실제 전체 테이블 개수와 카운터는 실행 결과로 확인한다(현재 Swagger로 확인한 것은 전체 songs 6개, 기본 목록 2곡, 대기 2곡, 종료 이력 0개이며 전체 DB 모든 테이블의 행 수를 보증하지 않음).
