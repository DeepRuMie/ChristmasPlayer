# ChristmasPlayer

크리스마스 파티를 위한 AI 기반 음악 재생 및 플레이리스트 관리 시스템입니다.

## 현재 버전

- 버전: v1.7.0-prototype
- 개발 단계: 프로토타입
- 기준일: 2026-12-12
- 주요 운영 환경: Windows 서버 PC 및 iPad Safari

## 주요 기능

- 음원 등록, 다운로드 및 AI 분석
- 음원 메타데이터 및 앨범 커버 관리
- 플레이리스트 및 보관곡 관리
- 신청 현황 및 재생 이력 관리
- 리믹스, 하이라이트, 원곡 재생 모드
- 자동 및 수동 크로스페이드
- 반복 및 셔플 재생
- 재생 세션 복구
- Cloudflare Named Tunnel 기반 외부 접속
- HTTPS 및 비밀번호 인증

## 기술 구성

| 구분 | 기술 |
|---|---|
| 백엔드 | Python, FastAPI |
| 데이터베이스 | SQLite |
| 프론트엔드 | HTML, CSS, JavaScript |
| 음원 처리 | FFmpeg, FFprobe, yt-dlp |
| AI 분석 | Librosa, all-in-one |
| 외부 접속 | Cloudflare Named Tunnel |
| 주요 클라이언트 | iPad Safari |

## 프로젝트 구조

```text
ChristmasPlayer/
├── analyzer/             음원 분석 및 재생 모드
├── backend/              백엔드 및 API
├── data/                 로컬 운영 데이터
├── docs/                 개발 명세 및 개발 이력
├── fonts/                사용자 인터페이스 글꼴
├── frontend/
│   └── ui_preview/       플레이어 프론트엔드
├── tools/                운영 및 검증 도구
├── openapi.json          API 명세
├── requirements.txt      Python 의존성
├── start_server.bat
├── end_server.bat
├── restart_server.bat
├── start_prototype_tunnel.bat
└── end_prototype_tunnel.bat
```

## 운영 방법

### 서버 시작

1. start_server.bat 실행
2. start_prototype_tunnel.bat 실행
3. 클립보드에 복사된 외부 접속 주소를 브라우저에서 열기
4. 비밀번호 인증 후 플레이어 사용

Cloudflare Named Tunnel은 사전에 구성된 Windows 서비스를 사용한다.

### 서버 종료

1. end_prototype_tunnel.bat 실행
2. end_server.bat 실행

### 서버 재시작

restart_server.bat을 사용한다.

## 접속 구조

```text
외부 사용자
    |
    v
Cloudflare Named Tunnel / HTTPS
    |
    v
비밀번호 인증 프록시 (127.0.0.1:4714)
    |
    v
FastAPI (127.0.0.1:8000)
    |
    v
SQLite / 로컬 음원 / AI 분석
```

- 로컬 플레이어: http://127.0.0.1:8000/player/
- Swagger: http://127.0.0.1:8000/docs
- 외부 접속 주소: 터널 시작 시 안내되는 고정 도메인

FastAPI 및 인증 프록시는 로컬 인터페이스에 바인딩한다.
외부 사용자는 인증 프록시를 통해 접근한다.

## 검증 현황

- Windows 환경 서버 실행 및 종료
- 서버 중복 실행 방지
- FastAPI 독립 재시작
- Cloudflare 고정 도메인 및 HTTPS 접속
- 비인증 API 접근 차단
- 모바일 네트워크 외부 접속
- Windows 재부팅 이후 서비스 복구
- iPad Safari 실기기 동작
- 음원 재생 및 플레이어 기능

실기기 검증은 실제 운영 환경에서 수행하였다.
장시간 연속 재생의 정량적 검증 결과는 별도로 기록하지 않았다.

## 운영 데이터 및 보안

다음 항목은 Git 저장소에 포함하지 않는다.

- 실제 SQLite 데이터베이스
- 기존 JSON 운영 데이터
- 음원 및 앨범 커버
- 로컬 접속 비밀번호
- Cloudflare 인증 정보 및 실행 상태
- 가상환경, 로그 및 임시 파일
- 로컬 백업 파일

기존 운영 데이터를 임의로 초기화하거나 삭제하지 않는다.
JSON 데이터의 SQLite 이전은 별도의 명시적 마이그레이션 절차를 사용한다.

GitHub 저장소는 소스코드 버전 관리용이다.
실제 운영 데이터와 서버 인증 정보는 별도로 백업해야 한다.

## 개발 환경

기존 Windows 개발 환경의 Python 가상환경과 AI 분석 환경을 사용한다.

새로운 PC에 설치하는 경우 Python 패키지, FFmpeg, GPU 분석 환경,
Cloudflare 서비스 및 인증 설정을 별도로 구성해야 한다.

현재 버전은 기존 운영 PC에서 검증되었으며,
신규 PC에서의 완전한 설치 및 재현성은 별도로 검증하지 않았다.

## 개발 문서

- docs/PROJECT_SPEC.md
- docs/API_SPEC.md
- docs/DATABASE_SPEC.md
- docs/PLAYBACK_SPEC.md
- docs/STEP10_4.md
- docs/STEP10_4_API.md
- docs/README_DEVELOPMENT_HISTORY.md
- openapi.json

과거 STEP 문서 및 개발 이력은 작성 당시의 상태를 기록한 자료이다.
현재 소스코드 및 최신 운영 설명과 구분하여 참고한다.

## 사용 글꼴

- CookieRun: 데브시스터즈
- MapleStory: 넥슨
- S-Core Dream: 에스코어

각 글꼴은 해당 제작사의 저작권 및 라이선스 조건을 따른다.
글꼴 자체에 대한 권리는 각 권리자에게 있다.

## 개발 단계

- Prototype: 핵심 기능 구현 및 통합 안정화 완료
- Alpha: 사용성 개선 및 재생 시스템 고도화 예정
- Beta: 추가 기능 통합 및 안정화 예정
- Release: 행사 운영 버전
