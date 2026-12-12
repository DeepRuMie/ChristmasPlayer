# 검증 기록

## 사용자 PC 검증 (2026-12-07)
- 자동화 테스트: 142/142 통과, 7.742초. 기존 127개 + 신규 API 15개. 테스트 중 커버 확보 실패 출력은 의도적인 실패 테스트이며 전체 OK.
- POST /api/playback/sync A, GET /api/playback/queue, GET /api/playback/history, GET /api/playback/snapshot: 모두 HTTP 200.
- 기본 playlist_0002, 수록 및 대기 2곡(song_0005, song_0014), current=null, is_locked=false, history=[], pending_requests=[], unavailable_song_ids=[]. A/B/C 합계 338.81/215.34/353.37초. 동일 대기열 응답 유지.
- snapshot version 1, order_policy 3/0.03/15. 음원 6개, 실제 파일 사용 가능 표시 6개. 초기 2곡 song_0001/song_0002는 비트 및 A/B 정보 없음. 같은 영상 ID로 등록된 테스트 곡 song_0002도 파일 사용 가능 표시됨; 보관곡 중복 필터 적용 및 운영 전 정리 필요.
- Merry & Happy 489/123, Dear Santa 407/101, happy together 549/138, Winter wonderland 315/78 (beats/downbeats 개수). 각 beats와 beat_positions 개수 일치. Dear Santa 종료 경계 부근 비트 부족. 일부 C 재생 길이와 실제 duration 0.01초 차이. 실제 전환 시 대응 필요.

## 복원 기준본 자체 검증
- 실제 파일을 원본 ZIP 및 순차 패치에서 복원 후 테스트 실행: 142/142, 3.759초, OK (Python 3.13.5, FastAPI 0.128.2). 작업 환경과 운영 PC의 패키지 버전은 동일하다고 가정하지 않음.
- OpenAPI 직접 생성: 공개 연산 29개, 버전 1.6.0.
- 별도 임시 SQLite 생성: Version 4, 테이블 7개, integrity_check ok, foreign_key_check 빈 배열. 운영 DB 파일 직접 검사한 것은 아님.
- 테스트 원문은 examples/backend_tests_restored.log.txt. 실제 운영 PC DB 버전/카운터/전체 테이블 행 수는 DATABASE_SPEC.md의 읽기 전용 명령으로 선택 확인 가능.

## 한계
- 운영 PC의 최신 전체 소스를 직접 복사한 것은 아니며 원본+이전에 제공한 패치 복원본이다. 사용자의 별도 로컬 수정, 실제 DB, 실제 음원/커버 파일은 확보하지 않았다.
- 실제 GPU 분석·외부 음원 다운로드·브라우저 청취·iPad·PC 종료 독립 재생은 이번 재검증에서 실행하지 않았다. 자동화 테스트는 외부 호출을 모의 처리한다. 일부 테스트는 FFmpeg 실변환을 사용.
- 실제 크로스페이드 정책, 기본 Auto 설정, A/B↔C 전환 경계, 정확한 마디 대칭/허용오차, 초기 분석 누락 시 재생 대체, 배포/인증·CORS·실시간 공유는 후속 검증/협의 대상. API는 논리 상태를 관리할 뿐 실제 재생 보장 아님.
- 코드 변경 없음. README 및 인수인계 문서 추가·갱신, 원본에 없던 DB/커버 제외 규칙을 기준본 .gitignore에 반영. 운영 PC의 파일은 변경하지 않았다.
