# STEP 10-3-2 — 실제 API 데이터 공급자 인수인계

## 1. 기준 및 범위

- 백엔드 STEP 10-3-1 FINAL, API 1.7.0, SQLite Version 5, snapshot schema_version 1.
- `docs/STEP10_3_1_FINAL.md`, `openapi.json`, `docs/examples/STEP10_API_EXAMPLES.json`, `backend/main.py` 및 기존 `mock_provider.js`/`player.js`를 대조했다.
- 신규 `frontend/ui_preview/js/api_provider.js` 전체 파일만 실제 공급자 모듈로 추가한다. 기존 HTML, CSS, JS, 모의 공급자, 글꼴, 앨범 파동 효과, DB, 백엔드는 변경하지 않는다. 사용자 PC에서 마지막으로 조정한 CSS도 덮어쓰지 않는다.
- 현재 `player.js`는 모의 타이머 및 동기 공급자 호출을 포함한다. 새 공급자로 단순 교체하면 가짜 자연 종료 및 재생 이력, 비동기 처리 오류가 발생할 수 있다. 따라서 이번에는 기존 UI의 실행 공급자를 교체하지 않았다. 다음 단계에서 실제 데이터 표시와 비동기 UI 호출부를 연결하고, 재생 이력을 만드는 제어는 실제 오디오 엔진과 결합한다. UI에는 아직 신규 전체 복원 버튼을 추가하지 않았다.

## 2. 적용 및 읽기 전용 확인

1. ZIP을 프로젝트 루트 `E:\BHProjects\ChristmasPlayer`에 풀어 경로를 유지한다. 기존 파일은 덮어쓸 필요가 없다.
2. 기존 가상환경에서 FastAPI 서버 실행(이미 실행 중이면 동일 서버 사용):

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

3. `http://127.0.0.1:8000/player/`에 접속한다. 이 화면은 기존 모의 UI 그대로다.
4. 브라우저 개발자 도구(F12)의 콘솔에서 아래 전체 코드로 신규 모듈의 실제 DB 조회를 검증한다. 모듈은 동일 출처 `/player/js/api_provider.js`에서 제공된다. 읽기 전용 확인이므로 관리 활성화, select, next, finish, 복원, 신청을 호출하지 않는다. 기존 플레이리스트가 없는 신규 DB라면 백엔드의 기본 플레이리스트 생성 로직이 실행될 수 있다.

```javascript
const { ApiMusicProvider } = await import('/player/js/api_provider.js');
const api = new ApiMusicProvider();
const state = await api.initialize({ activate: false });
console.log('관리 상태:', state.managed, '변경 번호:', state.state_revision);
console.log('재생 설정:', state.settings, '현재 재생:', state.current);
console.table(state.members.map(({ song_id, playlist_item_id, title, artist, duration }) => ({ song_id, playlist_item_id, title, artist, duration })));
console.table(state.waiting.map(({ playback_id, created_at, song_id, position, playback_mode, title }) => ({ playback_id, created_at, song_id, position, playback_mode, title })));
console.table(state.archive.map(({ song_id, title, artist }) => ({ song_id, title, artist })));
console.log('완료곡:', state.completed.length, '이력:', state.history.length, '미완료 신청:', state.requests.length, '음원 누락:', state.unavailable_song_ids);
```

`managed:false, state_revision:0`은 아직 신규 관리 정책을 활성화하지 않은 정상 상태다. `managed:true`도 기존 관리 상태라면 정상이다. 이 확인 작업은 기존 모의 화면에서 보이는 곡과 별개이다. 브라우저의 실제 데이터 조회 결과를 기준으로 확인한다. 기존 UI 파일이나 DB를 재설치/초기화하지 않는다. 콘솔에서 같은 `const`를 다시 선언할 때 브라우저에 따라 오류가 날 수 있으므로 새로고침 후 재실행한다.

## 3. 공급자 계약

| 메서드 | 서버 경로/동작 |
|---|---|
| `initialize({activate:true, selectedMode})` | GET settings, 미관리 시 PATCH settings(expected_revision:0), snapshot + available. 기존 관리 설정 보존. 활성화는 영속 변경. 현재곡 존재 시 자동 종료하지 않음. |
| `refresh()` | GET snapshot + available; 미관리 시 settings 조회도 수행. |
| `state()`, `snapshot()`, `member(songId)` | 동기 캐시 조회, 복사본 반환. API 호출 없음. |
| `context()` | 현재 revision + playback_id + created_at(없으면 null)을 캡처. 실제 조작 시작 시 저장. |
| `settings(patch, context)` | PATCH settings. mode/shuffle/repeat 중 전달값만 변경. repeat 0/1/2 또는 none/all/one 지원. |
| `select(track, context)` | POST select. 대기곡은 화면이 가진 정확한 playback_id/created_at 쌍을 포함. 완료곡은 song_id만 사용. 현재곡 재선택의 seekToStart 결과 지원. |
| `previous(context,{elapsedSeconds})` | 3초 초과 시 seekToStart 반환 및 서버 호출 없음; 그 외 POST previous. |
| `next(context,{natural,status,reservation})` | POST next. 자연 종료/수동 이동 구분, 예약 대상 검증. |
| `restart(context)` | POST restart. 현재곡 null 상태 전용. |
| `finishInterrupted(context,{confirmed:true})` | 실제 세션 중단이 확인된 경우만 POST finish ERROR. 자동 실행하지 않음. |
| `move(track,target,context)` | PATCH queue/{playback_id}/position. 실제 대상 position은 1부터 시작. |
| `lock(track,enabled,context)` | PATCH queue/{playback_id}/lock. |
| `remove(playlistItemId)` | DELETE playlist/songs/{item_id}. 현재곡 제외, 영구 삭제하지 않음. |
| `restore(songId)`, `restoreAll()` | POST playlist/songs 또는 restore-all. 빈 보관곡의 일괄 복원 차단. |
| `search(query,{limit:10})` | GET music/search; q 또는 {title,artist,q} 조합. 1~25. 결과 배열 반환. |
| `metadata(sourceUrl)` | POST music/metadata. 추정값/공식 확인 여부 보존. |
| `submit(payload,{rightsConfirmed:true})` | POST requests?auto_process=true. 이용 권한 명시적 확인 필요. |
| `retry(requestId,{rightsConfirmed:true})` | 실패 신청의 동일 URL 재신청. 서버가 기존 예약과 ID 재사용. |
| `reserve(track)`, `reservationValid(reservation)` | 실제 버퍼 예약 전 대상 identity/revision/세대 번호 보존 및 무효화 검사. 오디오 로딩은 구현하지 않음. |
| `subscribe(listener)` | `queue-changed`, `conflict`, `write-error`, `stale`, `refreshed` 상태 알림. 반환 함수로 구독 해제. |

`initialize`, `refresh`는 화면용 상태 반환. 대부분의 변경 메서드는 `{response,state}`를 반환하며, previous/select에는 `seekToStart`가 추가될 수 있다. 검색/메타데이터는 조회 결과 반환. 생성자만 호출하면 네트워크나 DB 변경 없음.

`state()`의 주요 키: current, waiting, completed, history, archive, requests, members, settings, managed, state_revision, cycle, navigation, unavailable_song_ids, stale. snapshot.songs의 id를 song_id로 정규화하고 음원 길이 `audio.duration`, 모드별 길이, 분석 구간, 비트 및 다운비트, 커버와 음원 URL을 보존한다. B 구간 길이 0은 유효한 서버 값으로 보존하고 임의로 원곡 길이로 대체하지 않는다. 미분석/빈 구간의 오디오 대체 정책은 STEP 10-4에서 다룬다. 요청 목록은 snapshot의 pending_requests(미완료 자동 신청) 기준이며 완료 신청의 전체 과거 내역을 추가 표시하지 않는다.

## 4. 오류 및 경합 처리

- 상태 변경/갱신 중 중복 동작은 BUSY로 차단한다. 검색/메타데이터 조회도 별도 단일 요청 잠금으로 중복 호출을 차단한다.
- revision, current identity, target identity는 재생 ID와 원본 created_at을 구분해 전달한다. 오래된 context/예약/대상은 전송하지 않는다. history에서 곡을 선택할 때는 history의 오래된 playback_id가 아닌 현재 waiting/completed 행을 선택 대상으로 다시 찾아야 한다.
- HTTP 409 발생 시 snapshot과 available을 새로 읽고 이전 예약을 무효화한다. 이전 이벤트 자동 재전송 없음.
- 변경 성공 응답 후 조회 실패는 COMMITTED_REFRESH_FAILED와 committed=true로 구분한다. 변경 결과 불명확(통신 단절/시간 초과/비정상 성공 응답/5xx)은 outcomeUnknown=true로 전달한다. 사용자 재조회 및 확인 필요.
- 정상 캐시는 읽기 가능하되 stale=true인 동안 변경 차단. `refresh()` 성공 시 해제. 요청 제한 시간은 20초(조정 가능). 자동 재전송 없음.
- 요청에 API 키는 포함하지 않는다. 외부 검색 503/429 등의 오류는 상태 코드와 서버 메시지로 제공한다.
- 서버가 대기열을 결정한다. 모의 refillMissing, 모의 자체 셔플, backHistory, 모의 advanceRequest를 실제 공급자에서 사용하지 않는다.
- snapshot과 available은 서로 다른 API 요청이므로 단일 원자적 조회가 아니다. 두 결과의 시간차가 생길 수 있으며 수록 ID 중복은 캐시에서 제거한다. 수록 변경 API에는 서버 규격상 revision이 없으므로 별도 탭/클라이언트 동시 수록 변경에 대해 원자적 최신 상태 보장은 할 수 없다. 실제 플레이어는 단일 제어 세션을 전제로 하고 추가 다중 클라이언트 제어는 후속 검증 대상이다.

## 5. 재현 가능한 검증

Node.js 22 이상이 설치된 경우에만 신규 JS 테스트를 실행한다. 실제 플레이어 실행에는 Node.js 설치가 필요하지 않다.

```powershell
node --test tests/frontend/api_provider_unit.mjs
python tests/frontend/verify_api_provider.py
```

첫 명령은 응답 주입 방식 테스트 9개. 두 번째는 실제 FastAPI 서버를 임시 포트로 실행하고 Version 5 임시 DB로 11개 세부 시나리오를 검증한다(Node TAP 출력에는 상위 테스트까지 포함되어 12개로 집계). 테스트용 음원 파일은 재생용이 아닌 더미 파일이며 외부 조회 및 음원 다운로드 백그라운드 작업은 모의 처리한다. 운영 DB, 실제 외부 API 키, 실제 음원에 접근하지 않는다. 검증 스크립트는 기존 백엔드 소스와 기존 가상환경을 사용한다. 테스트 중 사용자의 서버를 종료할 필요는 없다. 검증 결과: 단위 9/9, 실제 서버 세부 11/11(실패 0). 사용자 PC의 192 성공/1 생략 백엔드 테스트와는 별도 집계다.

## 6. 다음 작업 및 제한

- STEP 10-3-3: 실제 곡/커버를 화면에 렌더링. 이후 10-3-4~7 비동기 조작·검색·신청·보관곡·이력·대기열 연동. 전체 복원 버튼은 보관곡 모달에 기존 디자인 언어로 추가 예정.
- 기존 player.js의 동기 호출, 가짜 시간 진행, 모의 요청 완료 타이머를 제거/분리한 뒤 실제 공급자에 연결. 사용자의 기존 상호작용과 CSS는 보존.
- STEP 10-4/5: 실제 오디오 시작/정지/seek/버퍼/오류 복구와 DB 제어 시점 일치, A/B 항상 크로스페이드 ON, C OFF, 수동 0.5~5초 및 자동 비트 정렬. 실제 음원 없는 상태에서 운영 DB 재생 이벤트를 테스트하지 않는다.
- 현재 결과는 공급자 계층 구현·검증 완료를 의미하며 기존 플레이어 화면 전체가 실제 DB와 연동됐다는 뜻은 아니다. 실제 운영 PC, 브라우저 및 iPad Safari, 오디오 디코딩, 외부 음악 검색 서비스는 이 단계에서 실측하지 않았다.
