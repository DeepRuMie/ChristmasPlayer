# Christmas Player 백엔드 업데이트

## 포함 파일
- backend/main.py: 기존 등록/조회 API 유지 및 음원 분석 API 추가
- analyzer/audio_analyzer.py: Librosa 음원 분석 모듈
- analyzer/__init__.py: analyzer 패키지 초기화

## 적용 방법
1. 기존 `backend/main.py`를 백업합니다.
2. 제공된 `backend/main.py`로 교체합니다.
3. 프로젝트 루트에 `analyzer` 폴더를 만들고 제공된 파일을 넣습니다.
4. `data/songs.json`은 현재 구조 `{ "version": 1, "songs": [] }`를 유지합니다.
5. `audio/original` 및 `audio/analyzed` 폴더가 있는지 확인합니다.
6. 서버를 재시작합니다.

## 분석 API
POST `/api/requests/{request_id}/analyze`

예: POST `/api/requests/request_0001/analyze`

요청 ID에 해당하는 원본 MP3를 다음 위치에서 찾습니다.
`audio/original/request_0001.mp3`

분석 성공 시:
- 분석된 음원을 `audio/analyzed`에 복사합니다.
- 최종 파일명은 `song_0001_곡 제목 - 가수명.mp3` 형식입니다.
- 가수명이 비어 있으면 가수명 부분을 생략합니다.
- `songs.json`에 분석 결과를 추가합니다.
- `requests.json`의 상태를 `registered`로 변경합니다.

## 주의
- 이 API는 음원을 다운로드하지 않습니다. 원본 MP3를 직접 `audio/original`에 준비해야 합니다.
- 하이라이트 후보는 평균 RMS 에너지가 높은 구간을 기준으로 추출하는 초기 알고리즘입니다. 실제 음악적 하이라이트를 보장하지 않으므로 검수가 필요합니다.
- 현재 `review_status`는 `pending`으로 저장합니다.
- 이 코드는 사용자가 업로드한 최신 `main.py`, `requests.json`, `songs.json`을 기준으로 구성했으며, `playlists.json`은 읽거나 수정하지 않습니다.
