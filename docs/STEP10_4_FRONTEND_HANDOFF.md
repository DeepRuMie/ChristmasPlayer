# STEP 10-4 프론트엔드 인수인계

## 기준 및 검증 상태
- 기준: ChristmasPlayer_STEP10_3_4_BACKEND.zip. STEP 10-3-4 사용자 PC의 실제 신규 곡 등록 파이프라인 통과 기록은 유지. 이번 추가 기능의 실제 GPU 재분석 및 브라우저/iPad 검증은 별도 진행 필요.
- DB Version 5 유지, 38개 기존 공개 API 유지, 7개 신규 추가(총 45개). 추가 패키지, API 키, 마이그레이션 없음.
- 기존 테스트 201개 무수정 + 신규 16개 = 개발 환경 217개 통과. 신규 재분석 테스트 및 GPU 잠금 검증은 모의 분석 결과 사용. 실제 GPU는 사용자 PC의 격리 검증 도구로 확인한다.
- 실제 프론트엔드 최신 소스와 사용자 PC에서 별도로 만든 `tools/inspect_registered_song.py`는 이번 기준 백엔드 ZIP에 포함되지 않았다. UI는 변경하지 않았고 해당 진단 도구도 덮어쓰지 않는다. 로컬에서 별도 수정한 백엔드가 있다면 base manifest와 비교 후 병합.

## 연동 순서
1. 서버 시작 시 기존 설정 API로 관리형 재생 활성화. 초기 POST sync 및 snapshot을 읽는다. 파일 변경이 감지되어 queue.sync_required=true라면 POST /api/playback/sync 후 최신 응답을 사용. 현재 곡은 identity 유지, 오디오 재시작 금지.
2. A/B 모드는 기존 queue.waiting 사용. C 모드는 queue.rotation만 화면의 다음 트랙 목록으로 사용(현재곡 제외, 모든 수록곡을 일반 항목으로 표시). completed_song_ids로 완료 목록 또는 배지를 만들지 않는다. queue.waiting은 실제 다음 자동재생 후보로만 사용. 반복 없음의 끝은 current=null 및 cycle.status=ended로 판단. 단순히 rotation에 곡이 있다는 이유로 자동 시작하지 않는다. 재시작은 기존 restart API. 수동 다음/이전/반복/셔플 기존 이벤트 계약 유지.
3. C 모드 이동/고정은 `/api/playback/rotation/{song_id}/position`, `/lock`에 expected_revision 전달. C 완료곡 선택은 기존 select에 song_id와 현재 identity/revision, 대상의 대기 행 identity가 null이면 target 필드를 null로 전달. 실제 대기 행이 있으면 정확한 두 필드를 함께 전달. 409 시 최신 상태 재조회. 수록 제거는 기존 playlist_item_id 사용. 이전 버튼의 3초 기준은 프론트에서 유지(3초 초과는 현 세션 첫 재생 구간으로 seek, 그 외 실제 이전곡 API).
4. 누락곡을 목록에서 삭제하지 않는다. A/B는 queue.unavailable_songs를 waiting과 song_id 기준 중복 제거해 표시, C는 rotation.audio_available=false로 표시. 복구된 곡은 자동 수록하거나 재등록하지 말고 기존 sync 또는 recover. 보관곡 모달은 available.songs와 unavailable_songs를 구분하여 후자는 선택 불가로 표시. 파일 진단 GET은 후보 이름만 보여주며 사용자 확인 없이 이름이나 연결을 바꾸지 않는다. 복구 후 동기화 및 snapshot 갱신.
5. 곡명·가수명 수정은 PATCH /api/songs/{song_id}, 성공 후 snapshot 갱신. URL과 파일명 및 세션 identity는 유지한다. 동일 세션의 오디오 소스 재생성 금지. 수정 UI는 기존 스타일에 맞게 구현.
6. 재분석은 POST /api/songs/{song_id}/reanalyze, 202 응답 후 GET 같은 경로를 폴링하여 queued/running/succeeded/failed 표시. 중복 신청 방지, 실패 시 기존 데이터 사용, 성공 시 snapshot 갱신. 현재 identity가 같으면 기존 오디오 엔진 구간 고정 유지. 현재 분석 데이터는 snapshot.current_playback_song, 다른 곡 및 다음 재생은 snapshot.songs/신규 세션 current_playback_song 사용. 기존 analysis_json 구조 및 모드별 구간 유지. 작업 상태는 서버 재시작 시 idle 가능.
7. 재생 이력 메뉴만 제거. `/api/playback/history` 및 snapshot.history를 포함한 내부 기록 보존. 기존 A/B 자동 정렬, 이전 탐색, 곡 추가/삭제, 중복 방지 정책 변경 금지. 크로스페이드 개발은 실제 UI 통합 검증 후 진행.

## 전달 파일
- `ChristmasPlayer_STEP10_4_BACKEND.zip`: 참조 전용, 프로젝트에 덮어쓰지 않음.
- `ChristmasPlayer_STEP10_4_FRONTEND_HANDOFF.md`: 이 문서.
- API 명세 `docs/STEP10_4_API.md` 및 `openapi.json`은 ZIP에 포함.
- 사용자의 실제 격리 재분석 report.json 및 회귀 테스트 로그는 검증 후 함께 전달할 것.

## 사용자 PC 적용 및 확인
서버 종료. STEP10_4_PATCH.zip을 프로젝트 루트에 압축 해제 및 덮어쓰기(로컬 백엔드 변경 여부 먼저 확인). DB 초기화/마이그레이션 및 음원 재등록 금지. 기존 환경에서 다음 명령을 실행한다.

```powershell
cd "E:\BHProjects\ChristmasPlayer"
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\.venv\Scripts\Activate.ps1
python -m tools.run_step10_3_4_tests
```
기대: 217 tests / OK (Windows 심볼릭 링크 생성 권한에 따라 1개 생략 가능). 실제 로컬 음원 재분석 검증:

```powershell
cd "E:\BHProjects\ChristmasPlayer"
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\.venv\Scripts\Activate.ps1
python -m tools.verify_step10_4_reanalysis --song-id song_0011
```
실제 운영 DB는 읽기 전용, 원본 MP3와 커버를 tests/temp 아래로 복사해 새 격리 DB에서 분석 API를 실제 실행한다. 별도 입력/확인 메시지 없음. 기대 결과 `reanalysis_passed`, report.json 생성. 이 명령은 운영 DB의 재분석을 수행하지 않으며 새 다운로드도 없다. 기존 GPU 전용 가상환경 및 모델 사용. 서버 중단 상태에서 검증하는 것이 안전하다. 실제 GPU 검증이 성공해야 재분석 연동을 완료로 판단한다.
