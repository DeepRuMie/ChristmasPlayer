# ============================================================
# 파일명    : main.py
# 기능      : 크리스마스 플레이어 백엔드 서버 및 음원 등록·분석·조회·재생·삭제 관리
# 수정일시  : 2026-12-06
# ============================================================

import json
import re
import threading
import tempfile

from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.audio_importer import AudioImportError, MAX_AUDIO_BYTES, publish_mp3
from backend.audio_downloader import (
    AudioDownloadError, AudioDownloadTimeout, UnsupportedAudioSource,
    download_mp3, validate_download_source, download_method
)

from analyzer.analysis_pipeline import analyze_integrated


# ============================================================
# 경로 및 기본 설정
# ============================================================

# 프로젝트 루트 경로
PROJECT_DIR = Path(__file__).resolve().parent.parent

# JSON 데이터 파일 경로
REQUESTS_JSON_PATH = PROJECT_DIR / "data" / "requests.json"
SONGS_JSON_PATH = PROJECT_DIR / "data" / "songs.json"
PLAYLISTS_JSON_PATH = PROJECT_DIR / "data" / "playlists.json"
ID_COUNTERS_JSON_PATH = PROJECT_DIR / "data" / "id_counters.json"

# 음원 저장 경로
AUDIO_DIR = PROJECT_DIR / "audio"

# JSON 및 음원 처리 동시 접근 방지용 잠금
data_lock = threading.Lock()

# 여러 음원이 동시에 GPU 분석을 실행하지 않도록 분석 전용 잠금 사용
analysis_lock = threading.Lock()


# ============================================================
# FastAPI 애플리케이션 생성
# ============================================================

app = FastAPI(
    title="Christmas Player API",
    description="크리스마스 플레이어 서버",
    version="1.6.0"
)


# ============================================================
# 요청 데이터 모델
# ============================================================

class MusicRequest(BaseModel):
    # 곡 제목: 필수 입력
    title: str = Field(min_length=1, max_length=200)

    # 가수명: 선택 입력
    artist: str = Field(default="", max_length=200)

    # 음원 원본 주소: 필수 입력
    source_url: str = Field(min_length=1, max_length=2048)


# ============================================================
# 공통 JSON 파일 관리 함수
# ============================================================

def load_json(path: Path, key: str):
    # JSON 파일 존재 여부 확인
    if not path.exists():
        raise HTTPException(
            status_code=500,
            detail=f"{path.name} 파일을 찾을 수 없습니다."
        )

    try:
        # UTF-8 인코딩으로 JSON 읽기
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)

        # JSON 최상위 구조 확인
        if (
            not isinstance(data, dict)
            or data.get("version") != 1
            or not isinstance(data.get(key), list)
        ):
            raise ValueError("JSON 최상위 구조가 올바르지 않습니다.")

        return data

    except (json.JSONDecodeError, ValueError) as error:
        raise HTTPException(
            status_code=500,
            detail=f"{path.name} 형식 오류: {error}"
        )


def save_json(path: Path, data):
    # 임시 파일에 먼저 저장한 후 원본 파일 교체
    temp_path = path.with_suffix(path.suffix + ".tmp")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        with open(temp_path, "w", encoding="utf-8") as file:
            json.dump(
                data,
                file,
                ensure_ascii=False,
                indent=2
            )

        # 저장이 완료된 임시 파일을 원본 파일로 교체
        temp_path.replace(path)

    except OSError as error:
        # 임시 파일 정리
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass

        raise HTTPException(
            status_code=500,
            detail=f"{path.name} 저장 실패: {error}"
        )


# ============================================================
# ID 생성 함수
# ============================================================

def load_id_counters():
    # 카운터 파일 누락이나 손상 시 자동 초기화하지 않음
    try:
        with open(ID_COUNTERS_JSON_PATH, "r", encoding="utf-8-sig") as file:
            counters = json.load(file)

        if (
            not isinstance(counters, dict)
            or type(counters.get("version")) is not int
            or counters["version"] != 1
        ):
            raise ValueError("ID 카운터 최상위 구조가 올바르지 않습니다.")

        for key in ("last_request_id", "last_song_id", "last_playlist_id"):
            value = counters.get(key)
            if type(value) is not int or value < 0:
                raise ValueError(f"{key}는 0 이상의 정수여야 합니다.")

        return counters

    except (OSError, ValueError) as error:
        raise HTTPException(
            status_code=500,
            detail=f"id_counters.json 읽기 실패 또는 형식 오류: {error}"
        ) from error


def generate_id(items, key_name: str, prefix: str) -> str:
    # 호출부에서 data_lock을 획득한 상태로 실행해야 함
    counter_keys = {
        "request_": "last_request_id",
        "song_": "last_song_id",
        "playlist_": "last_playlist_id"
    }

    counter_key = counter_keys.get(prefix)
    if counter_key is None:
        raise HTTPException(
            status_code=500,
            detail=f"지원하지 않는 ID 접두사입니다: {prefix}"
        )

    counters = load_id_counters()
    last_number = counters[counter_key]

    # 기존 데이터는 발급 기준이 아닌 카운터 정합성 검사에만 사용
    for item in items:
        item_id = item.get(key_name, "")

        if isinstance(item_id, str) and item_id.startswith(prefix):
            try:
                number = int(item_id[len(prefix):])
            except ValueError:
                continue

            if number > last_number:
                raise HTTPException(
                    status_code=500,
                    detail=(
                        f"{counter_key} 값이 기존 ID({item_id})보다 작습니다. "
                        "ID 카운터 파일을 확인하세요."
                    )
                )

    # 기존 형식을 유지하며 마지막 발급 번호에 1을 더함
    next_number = last_number + 1
    new_id = f"{prefix}{next_number:04d}"

    # 실제 데이터 등록 전에 발급 번호를 먼저 저장하여 재사용 방지
    # 이후 등록에 실패하더라도 발급한 번호는 되돌리지 않음
    counters[counter_key] = next_number
    save_json(ID_COUNTERS_JSON_PATH, counters)

    return new_id


# ============================================================
# 파일명 생성 함수
# ============================================================

def sanitize_filename_part(value: str) -> str:
    # Windows 파일명에서 사용할 수 없는 문자 제거
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)

    # 연속 공백 및 밑줄 정리
    value = re.sub(r"\s+", " ", value).strip()
    value = value.strip(". ")

    # Windows 예약 장치명 회피
    reserved_names = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10))
    }

    if value.upper() in reserved_names:
        value = f"_{value}"

    return value


def create_audio_filename(song_id: str, title: str, artist: str) -> str:
    # 기존 파일명 규칙을 유지하며 Windows 파일명 길이 제한을 적용
    safe_title = sanitize_filename_part(title) or "제목 없음"
    safe_artist = sanitize_filename_part(artist)
    prefix = f"{song_id}_"
    extension = ".mp3"
    budget = 180 - len(prefix) - len(extension)
    if safe_artist:
        # 가수명이 길어도 제목을 최소 1자 이상 보존
        safe_artist = safe_artist[:max(0, budget - 4)].rstrip(". ")
    suffix = f" - {safe_artist}" if safe_artist else ""
    safe_title = safe_title[:budget - len(suffix)].rstrip(". ") or "_"
    return f"{prefix}{safe_title}{suffix}{extension}"


# ============================================================
# 기본 API
# ============================================================

@app.get("/")
async def root():
    # 서버 상태 확인
    return {
        "message": "Christmas Player Server",
        "status": "running"
    }


@app.get("/health")
async def health_check():
    # 서버 정상 작동 여부 확인
    return {
        "status": "healthy"
    }


# ============================================================
# 음원 등록 요청 API
# ============================================================

@app.post("/api/requests", status_code=201)
async def create_music_request(request: MusicRequest):
    # 입력값 앞뒤 공백 제거
    title = request.title.strip()
    artist = request.artist.strip()
    source_url = request.source_url.strip()

    # 곡 제목 필수 입력 확인
    if not title:
        raise HTTPException(
            status_code=400,
            detail="곡 제목을 입력해야 합니다."
        )

    # 가수명은 선택 입력
    if not artist:
        artist = ""

    # HTTP 또는 HTTPS 주소인지 확인
    parsed_url = urlparse(source_url)

    if (
        parsed_url.scheme not in ("http", "https")
        or not parsed_url.netloc
    ):
        raise HTTPException(
            status_code=400,
            detail="올바른 HTTP 또는 HTTPS 음원 URL을 입력해야 합니다."
        )

    # 요청 JSON 읽기 및 요청 데이터 추가
    with data_lock:
        data = load_json(REQUESTS_JSON_PATH, "requests")

        new_request = {
            "request_id": generate_id(
                data["requests"],
                "request_id",
                "request_"
            ),
            "title": title,
            "artist": artist,
            "source_url": source_url,
            "status": "received",
            "requested_at": datetime.now().isoformat(timespec="seconds"),
            "completed_at": None,
            "song_id": None,
            "reserved_song_id": None,
            "audio_filename": None
        }

        data["requests"].append(new_request)
        save_json(REQUESTS_JSON_PATH, data)

    # 등록 결과 반환
    return {
        "message": "음원 등록 요청이 접수되었습니다.",
        "request": new_request
    }


# ============================================================
# 음원 등록 요청 목록 조회 API
# ============================================================

@app.get("/api/requests")
async def get_music_requests():
    # 저장된 요청 목록 반환
    with data_lock:
        data = load_json(REQUESTS_JSON_PATH, "requests")

    return {
        "version": data["version"],
        "total": len(data["requests"]),
        "requests": data["requests"]
    }


# ============================================================
# 음원 저장 준비 및 예약 정보 검증
# ============================================================

def get_target_request(requests_data, request_id: str):
    validate_delete_id(request_id, "request_")
    targets = [item for item in requests_data["requests"]
               if item.get("request_id") == request_id]
    if not targets:
        raise HTTPException(status_code=404, detail="해당 음원 등록 요청을 찾을 수 없습니다.")
    if len(targets) != 1:
        raise HTTPException(status_code=500, detail="중복 요청 ID가 존재합니다.")
    return targets[0]


def get_reserved_audio(target, requests_data, songs_data, required=True):
    # 미등록 요청의 예약 ID 및 파일명이 다른 요청·등록곡과 겹치지 않도록 검증
    song_id = target.get("reserved_song_id")
    filename = target.get("audio_filename")
    if song_id is None and filename is None:
        if required:
            raise HTTPException(status_code=409, detail="먼저 음원 저장 준비 API를 실행하세요.")
        return None
    validate_delete_id(song_id, "song_", stored=True)
    path = get_delete_audio_path(AUDIO_DIR, filename)
    if not filename.startswith(f"{song_id}_"):
        raise HTTPException(status_code=500, detail="예약 곡 ID와 파일명이 일치하지 않습니다.")
    validate_delete_counters([target["request_id"]], [song_id])
    for item in songs_data["songs"]:
        info = item.get("audio")
        other_filename = info.get("filename") if isinstance(info, dict) else None
        if item.get("id") == song_id or (
            isinstance(other_filename, str) and other_filename.casefold() == filename.casefold()
        ):
            raise HTTPException(status_code=409, detail="이미 등록된 곡과 예약 정보가 충돌합니다.")
    for item in requests_data["requests"]:
        if item is target:
            continue
        other_filename = item.get("audio_filename")
        if item.get("reserved_song_id") == song_id or (
            isinstance(other_filename, str) and other_filename.casefold() == filename.casefold()
        ):
            raise HTTPException(status_code=409, detail="다른 요청의 음원 예약 정보와 충돌합니다.")
    return song_id, filename, path


@app.post("/api/requests/{request_id}/prepare")
async def prepare_music_request(request_id: str):
    # 실제 음원을 저장하기 전에 곡 ID와 최종 파일명을 발급
    with data_lock:
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        songs_data = load_json(SONGS_JSON_PATH, "songs")
        target = get_target_request(requests_data, request_id)
        if target.get("status") not in ("received", "waiting_audio") or target.get("song_id") is not None:
            raise HTTPException(status_code=409, detail="현재 상태에서는 음원 저장 준비를 할 수 없습니다.")
        reserved = get_reserved_audio(target, requests_data, songs_data, required=False)
        if reserved is None:
            # 이미 예약된 ID도 카운터 정합성 검사에 포함
            reserved_ids = [item["reserved_song_id"] for item in requests_data["requests"]
                            if item.get("reserved_song_id") is not None]
            validate_delete_counters([], reserved_ids)
            song_id = generate_id(songs_data["songs"] + [{"id": value} for value in reserved_ids], "id", "song_")
            filename = create_audio_filename(song_id, target["title"], target.get("artist", ""))
            path = get_delete_audio_path(AUDIO_DIR, filename)
            AUDIO_DIR.mkdir(parents=True, exist_ok=True)
            if any(item.name.casefold().startswith(f"{song_id}_".casefold()) for item in AUDIO_DIR.iterdir()):
                raise HTTPException(status_code=409, detail="발급된 곡 ID의 파일이 이미 존재합니다. 확인이 필요합니다.")
            target["reserved_song_id"] = song_id
            target["audio_filename"] = filename
            target["status"] = "waiting_audio"
            save_json(REQUESTS_JSON_PATH, requests_data)
        else:
            # 동일 요청의 재호출은 새 ID를 발급하지 않음
            song_id, filename, path = reserved
        return {
            "message": "음원 저장 준비가 완료되었습니다.",
            "request_id": request_id,
            "song_id": song_id,
            "audio_filename": filename,
            "audio_path": path.relative_to(PROJECT_DIR).as_posix(),
            "audio_exists": path.is_file(),
            "request": target
        }


# ============================================================
# MP3 수신 및 자동 분석 API
# ============================================================

@app.post(
    "/api/requests/{request_id}/import",
    openapi_extra={"requestBody": {"required": True, "content": {
        "audio/mpeg": {"schema": {"type": "string", "format": "binary"}},
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
    }}}
)
async def import_music_request(request_id: str, request: Request):
    # 이미 확보한 MP3를 수신하며 URL 다운로드 또는 변환은 수행하지 않음
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in ("audio/mpeg", "application/octet-stream"):
        raise HTTPException(status_code=415, detail="MP3 바이너리 데이터를 전달하세요.")
    length = request.headers.get("content-length")
    if length is not None:
        try:
            declared_bytes = int(length)
        except ValueError:
            raise HTTPException(status_code=400, detail="Content-Length가 올바르지 않습니다.")
        if declared_bytes <= 0:
            raise HTTPException(status_code=400, detail="음원 파일이 비어 있습니다.")
        if declared_bytes > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="음원 파일은 최대 100 MiB까지 허용합니다.")

    # 기존 준비 기능으로 ID 예약 및 최종 파일명 생성
    await prepare_music_request(request_id)
    partial = None
    with data_lock:
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        songs_data = load_json(SONGS_JSON_PATH, "songs")
        target = get_target_request(requests_data, request_id)
        if target.get("status") != "waiting_audio":
            raise HTTPException(status_code=409, detail="현재 상태에서는 음원을 수신할 수 없습니다.")
        _, _, destination = get_reserved_audio(target, requests_data, songs_data)
        if destination.exists():
            raise HTTPException(status_code=409, detail="예약 음원이 이미 있습니다. 기존 분석 API를 이용하세요.")
        # 수신 및 검증 중에 다른 API에서 분석하거나 삭제하지 못하도록 상태 변경
        target["status"] = "importing"
        save_json(REQUESTS_JSON_PATH, requests_data)

    try:
        # 최종 파일과 동일한 폴더에 임시 파일을 만들고 수신 크기를 제한
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{request_id}_", suffix=".part",
                                         dir=AUDIO_DIR, delete=False) as file:
            partial = Path(file.name)
            received_bytes = 0
            async for chunk in request.stream():
                received_bytes += len(chunk)
                if received_bytes > MAX_AUDIO_BYTES:
                    raise HTTPException(status_code=413, detail="음원 파일은 최대 100 MiB까지 허용합니다.")
                file.write(chunk)
        if received_bytes == 0:
            raise HTTPException(status_code=400, detail="음원 파일이 비어 있습니다.")
        if length is not None and received_bytes != declared_bytes:
            raise HTTPException(status_code=400, detail="수신한 음원 용량이 일치하지 않습니다.")

        # 전체 디코딩 검사 후 기존 파일을 덮어쓰지 않고 최종 저장
        metadata = await run_in_threadpool(publish_mp3, partial, destination)
        partial.unlink()
        partial = None

        # 수신과 저장이 완료되면 동일한 요청으로 기존 AI 분석 및 등록 실행
        result = await run_in_threadpool(analyze_reserved_music, request_id, True)
        result["import"] = metadata
        return result

    except AudioImportError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except FileExistsError as error:
        raise HTTPException(status_code=409, detail="예약 음원이 이미 존재합니다. 덮어쓰지 않았습니다.") from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"음원 수신 또는 저장 실패: {error}") from error
    finally:
        # 실패 시 임시 파일을 제거하며 이미 검증된 최종 MP3와 예약 ID는 유지
        try:
            if partial is not None:
                partial.unlink(missing_ok=True)
        finally:
            with data_lock:
                requests_data = load_json(REQUESTS_JSON_PATH, "requests")
                target = next((item for item in requests_data["requests"]
                               if item.get("request_id") == request_id), None)
                if target is not None and target.get("status") == "importing":
                    target["status"] = "waiting_audio"
                    save_json(REQUESTS_JSON_PATH, requests_data)


# ============================================================
# 외부 및 로컬 음원 다운로드 및 자동 분석 API
# ============================================================

@app.post("/api/requests/{request_id}/download")
async def download_music_request(request_id: str):
    # 요청에 저장된 주소가 지원되는 음원 주소인지 먼저 확인
    with data_lock:
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        target = get_target_request(requests_data, request_id)
        source_url = target.get("source_url")
        if target.get("status") not in ("received", "waiting_audio") or target.get("song_id") is not None:
            raise HTTPException(status_code=409, detail="현재 상태에서는 음원을 다운로드할 수 없습니다.")
    try:
        validate_download_source(source_url)
    except UnsupportedAudioSource as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    # 기존 준비 기능으로 곡 ID 및 최종 파일명 예약
    await prepare_music_request(request_id)
    partial = None
    with data_lock:
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        songs_data = load_json(SONGS_JSON_PATH, "songs")
        target = get_target_request(requests_data, request_id)
        if target.get("status") != "waiting_audio" or target.get("source_url") != source_url:
            raise HTTPException(status_code=409, detail="현재 상태에서는 음원을 다운로드할 수 없습니다.")
        _, _, destination = get_reserved_audio(target, requests_data, songs_data)
        if destination.exists():
            raise HTTPException(status_code=409, detail="예약 음원이 이미 있습니다. 기존 분석 API를 이용하세요.")
        # 기존 수신 중 상태를 사용하여 다른 처리와의 충돌 방지
        target["status"] = "importing"
        save_json(REQUESTS_JSON_PATH, requests_data)

    try:
        # 다운로드와 기존 검증 및 저장 기능을 같은 임시 경로로 연결
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{request_id}_", suffix=".part",
                                         dir=AUDIO_DIR, delete=False) as file:
            partial = Path(file.name)
        await run_in_threadpool(download_mp3, source_url, partial)
        metadata = await run_in_threadpool(publish_mp3, partial, destination)
        partial.unlink()
        partial = None

        # 기존 수신 API와 동일한 AI 분석 및 등록 함수 사용
        result = await run_in_threadpool(analyze_reserved_music, request_id, True)
        result["download"] = {"method": download_method(source_url), "source_url": source_url}
        result["import"] = metadata
        return result

    except AudioDownloadTimeout as error:
        raise HTTPException(status_code=504, detail=str(error)) from error
    except AudioDownloadError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except AudioImportError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except FileExistsError as error:
        raise HTTPException(status_code=409, detail="예약 음원이 이미 존재합니다. 덮어쓰지 않았습니다.") from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"음원 다운로드 또는 저장 실패: {error}") from error
    finally:
        # 실패해도 예약 ID를 유지하고 임시 파일만 정리
        try:
            if partial is not None:
                partial.unlink(missing_ok=True)
        finally:
            with data_lock:
                requests_data = load_json(REQUESTS_JSON_PATH, "requests")
                target = next((item for item in requests_data["requests"]
                               if item.get("request_id") == request_id), None)
                if target is not None and target.get("status") == "importing":
                    target["status"] = "waiting_audio"
                    save_json(REQUESTS_JSON_PATH, requests_data)


# ============================================================
# 음원 분석 및 등록 API
# ============================================================

@app.post("/api/requests/{request_id}/analyze")
def analyze_music_request(request_id: str):
    # 기존 수동 분석 API는 동일한 분석 및 등록 함수를 호출
    return analyze_reserved_music(request_id)


def analyze_reserved_music(request_id: str, from_import: bool = False):
    # 동기 분석은 FastAPI의 작업 스레드에서 실행하여 다른 API의 응답을 유지
    # 요청 데이터와 음원 데이터 읽기
    with data_lock:
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        songs_data = load_json(SONGS_JSON_PATH, "songs")

        target_request = get_target_request(requests_data, request_id)

        # 이미 등록된 요청인지 확인
        if target_request.get("status") == "registered":
            raise HTTPException(
                status_code=409,
                detail="이미 등록 완료된 요청입니다."
            )

        # 처리 중인 요청인지 확인
        if target_request.get("status") == "analyzing":
            raise HTTPException(
                status_code=409,
                detail="이미 분석 처리 중인 요청입니다."
            )

        # 허용된 요청 상태인지 확인
        allowed_statuses = ("importing",) if from_import else ("received", "waiting_audio")
        if target_request.get("status") not in allowed_statuses:
            raise HTTPException(
                status_code=409,
                detail="현재 상태에서는 음원 분석을 시작할 수 없습니다."
            )

        # 사전 발급한 곡 ID와 파일명으로 저장된 단일 음원을 사용
        song_id, audio_filename, original_path = get_reserved_audio(
            target_request, requests_data, songs_data
        )
        if not original_path.is_file():
            raise HTTPException(status_code=404, detail=f"음원 파일을 찾을 수 없습니다. audio/{audio_filename} 경로를 확인하세요.")

        # 요청 상태를 분석 중으로 변경
        target_request["status"] = "analyzing"
        save_json(REQUESTS_JSON_PATH, requests_data)

    # 잠금 밖에서 실제 음원 분석 수행
    try:
        # GPU 분석을 순차 실행하고 기존 데이터 잠금은 점유하지 않음
        with analysis_lock:
            integrated_result = analyze_integrated(original_path)

        # 기존 Librosa 정보는 그대로 유지하고 AI 분석 정보를 별도로 저장
        analysis_result = integrated_result["librosa"]
        playback_result = integrated_result["playback"]
        ai_structure = {
            key: value for key, value in integrated_result["ai_structure"].items()
            if key != "path"
        }

    except Exception as error:
        # 분석 실패 시 요청 상태를 대기 상태로 복구
        with data_lock:
            requests_data = load_json(REQUESTS_JSON_PATH, "requests")

            failed_request = next(
                (
                    item for item in requests_data["requests"]
                    if item.get("request_id") == request_id
                ),
                None
            )

            if failed_request is not None:
                failed_request["status"] = "waiting_audio"
                save_json(REQUESTS_JSON_PATH, requests_data)

        raise HTTPException(
            status_code=500,
            detail=f"음원 분석 실패: {error}"
        )

    # 분석 결과 저장 및 요청 완료 처리
    with data_lock:
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        songs_data = load_json(SONGS_JSON_PATH, "songs")

        target_request = next(
            (
                item for item in requests_data["requests"]
                if item.get("request_id") == request_id
            ),
            None
        )

        if target_request is None:
            raise HTTPException(
                status_code=404,
                detail="분석 완료 후 요청 데이터를 찾을 수 없습니다."
            )

        # 분석 중 예약 정보가 변경되지 않았는지 확인하고 같은 파일을 재사용
        if target_request.get("status") != "analyzing":
            raise HTTPException(status_code=409, detail="분석 요청 상태가 변경되었습니다.")
        current_id, current_filename, current_path = get_reserved_audio(
            target_request, requests_data, songs_data
        )
        if (current_id, current_filename, current_path) != (song_id, audio_filename, original_path) or not current_path.is_file():
            target_request["status"] = "waiting_audio"
            save_json(REQUESTS_JSON_PATH, requests_data)
            raise HTTPException(status_code=409, detail="분석 중 음원 예약 정보 또는 파일이 변경되었습니다.")

        # 하이라이트 후보 중 첫 번째 구간을 기본 선택값으로 설정
        highlight_candidates = analysis_result["highlight_candidates"]

        if highlight_candidates:
            default_highlight = highlight_candidates[0]
        else:
            default_highlight = {
                "start": 0,
                "end": min(30, analysis_result["duration"])
            }

        # songs.json에 신규 음원 정보 추가
        new_song = {
            "id": song_id,
            "title": target_request["title"],
            "artist": target_request.get("artist", ""),
            "source_url": target_request["source_url"],
            "audio": {
                "filename": audio_filename,
                "duration": analysis_result["duration"],
                "format": "mp3"
            },
            "analysis": {
                "analyzed": True,
                "analyzed_at": datetime.now().isoformat(timespec="seconds"),
                "bpm": analysis_result["bpm"],
                "energy": analysis_result["energy"],
                "highlight_candidates": highlight_candidates,
                "method": integrated_result["analysis_method"],
                "structure_model": integrated_result["ai_model"],
                "structure": ai_structure,
                "merged_segments": playback_result["merged_segments"],
                "anchors": playback_result["anchors"],
                "duration_difference": integrated_result["duration_difference"],
                "review_required": integrated_result["review_required"],
                "warnings": integrated_result["warnings"],
                "elapsed_seconds": integrated_result["elapsed_seconds"]
            },
            "highlight": default_highlight,
            # 자동 산출 후보이며 검수 전 승인된 구간으로 간주하지 않음
            "playback_modes": playback_result["playback_modes"],
            "playback_durations": playback_result["playback_durations"],
            "review_status": "pending"
        }

        songs_data["songs"].append(new_song)

        # 등록 완료 후 예약 정보를 정리하고 실제 연결 ID만 유지
        target_request["status"] = "registered"
        target_request["completed_at"] = datetime.now().isoformat(timespec="seconds")
        target_request["song_id"] = song_id
        target_request["reserved_song_id"] = None
        target_request["audio_filename"] = None

        # 두 JSON 저장 중 오류가 발생하면 기존 곡 목록을 복구하고 예약을 유지
        songs_backup = SONGS_JSON_PATH.read_bytes()
        songs_saved = False
        try:
            save_json(SONGS_JSON_PATH, songs_data)
            songs_saved = True
            save_json(REQUESTS_JSON_PATH, requests_data)
        except Exception as error:
            if songs_saved:
                restore_deleted_json(SONGS_JSON_PATH, songs_backup)
            retry_data = load_json(REQUESTS_JSON_PATH, "requests")
            retry_target = get_target_request(retry_data, request_id)
            retry_target["status"] = "waiting_audio"
            save_json(REQUESTS_JSON_PATH, retry_data)
            raise HTTPException(status_code=500, detail="등록 정보 저장 실패: 음원 예약을 유지합니다.") from error

    # 분석 및 등록 결과 반환
    return {
        "message": "음원 분석 및 등록이 완료되었습니다.",
        "request_id": request_id,
        "song": new_song
    }

# ============================================================
# 삭제 공통 함수
# ============================================================

def validate_delete_id(value: str, prefix: str, stored: bool = False):
    # 경로 조작 및 잘못된 ID 형식 차단
    if not isinstance(value, str) or not re.fullmatch(
        re.escape(prefix) + r"[0-9]{4,}", value
    ):
        raise HTTPException(
            status_code=500 if stored else 400,
            detail=f"올바르지 않은 {prefix} ID 형식입니다."
        )


def validate_delete_counters(request_ids, song_ids):
    # 최고 ID 삭제로 카운터 불일치가 은폐되지 않도록 사전 검사
    counters = load_id_counters()
    for ids, prefix, key in (
        (request_ids, "request_", "last_request_id"),
        (song_ids, "song_", "last_song_id")
    ):
        for item_id in ids:
            validate_delete_id(item_id, prefix, stored=True)
            if int(item_id[len(prefix):]) > counters[key]:
                raise HTTPException(
                    status_code=500,
                    detail=f"{key} 값이 기존 ID({item_id})보다 작습니다. 삭제를 중단합니다."
                )


def get_delete_audio_path(directory: Path, filename: str) -> Path:
    # 지정된 음원 폴더 안의 단일 MP3 파일만 삭제 대상으로 허용
    if (
        not isinstance(filename, str)
        or not filename.lower().endswith(".mp3")
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)
    ):
        raise HTTPException(status_code=500, detail="삭제 대상 음원 파일명이 올바르지 않습니다.")

    path = directory / filename
    if directory.is_symlink() or path.is_symlink() or path.resolve().parent != directory.resolve():
        raise HTTPException(status_code=500, detail="삭제 대상 음원 경로가 올바르지 않습니다.")
    return path


def restore_deleted_json(path: Path, content: bytes):
    # 기존 JSON의 원본 바이트를 임시 파일을 거쳐 복구
    temp_path = path.with_suffix(path.suffix + ".delete-rollback.tmp")
    try:
        temp_path.write_bytes(content)
        temp_path.replace(path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def commit_deletion(json_updates, audio_paths):
    # 호출부에서 data_lock을 획득한 상태로 실행해야 함
    # 삭제 실패에 대비한 일시적 메모리 백업이며, 별도 보관 파일은 만들지 않음
    json_backups = {}
    audio_backups = {}
    missing_files = []
    saved_paths = []
    deleted_paths = []

    try:
        # 모든 삭제 대상의 읽기 가능 여부를 변경 전에 확인
        for path, _ in json_updates:
            json_backups[path] = path.read_bytes()

        for path in dict.fromkeys(audio_paths):
            try:
                audio_backups[path] = path.read_bytes()
            except FileNotFoundError:
                missing_files.append(str(path.relative_to(PROJECT_DIR).as_posix()))

        # JSON을 먼저 갱신하고 실제 음원을 삭제
        for path, data in json_updates:
            save_json(path, data)
            saved_paths.append(path)

        for path in audio_backups:
            path.unlink()
            deleted_paths.append(path)

    except Exception as error:
        # 일부 작업 실패 시 이미 변경된 데이터와 삭제된 음원을 복구 시도
        rollback_errors = []
        for path in reversed(deleted_paths):
            try:
                # 외부에서 새로 생성한 파일은 덮어쓰지 않음
                with path.open("xb") as file:
                    file.write(audio_backups[path])
            except Exception as rollback_error:
                rollback_errors.append(f"{path.name}: {rollback_error}")

        for path in reversed(saved_paths):
            try:
                restore_deleted_json(path, json_backups[path])
            except Exception as rollback_error:
                rollback_errors.append(f"{path.name}: {rollback_error}")

        reason = error.detail if isinstance(error, HTTPException) else str(error)
        if rollback_errors:
            detail = (
                f"삭제 실패 및 일부 복구 실패: {reason}. "
                f"수동 정합성 확인 필요: {'; '.join(rollback_errors)}"
            )
        else:
            detail = f"삭제 실패: {reason}. 완료된 변경 사항을 복구했습니다."
        raise HTTPException(status_code=500, detail=detail) from error

    return {
        "deleted_audio_files": [
            path.relative_to(PROJECT_DIR).as_posix() for path in deleted_paths
        ],
        "missing_audio_files": missing_files
    }


# ============================================================
# 미등록 음원 요청 영구 삭제 API
# ============================================================

@app.delete("/api/requests/{request_id}")
async def delete_music_request(request_id: str):
    validate_delete_id(request_id, "request_")

    with data_lock:
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        targets = [
            item for item in requests_data["requests"]
            if item.get("request_id") == request_id
        ]
        if not targets:
            raise HTTPException(status_code=404, detail="해당 음원 등록 요청을 찾을 수 없습니다.")
        if len(targets) != 1:
            raise HTTPException(status_code=500, detail="중복 요청 ID가 존재합니다. 삭제를 중단합니다.")

        target = targets[0]
        if target.get("status") == "analyzing":
            raise HTTPException(status_code=409, detail="분석 중인 요청은 삭제할 수 없습니다.")
        if target.get("status") == "registered" or target.get("song_id") is not None:
            raise HTTPException(status_code=409, detail="등록된 요청은 곡 삭제 API를 이용하세요.")
        if target.get("status") not in ("received", "waiting_audio"):
            raise HTTPException(status_code=409, detail="현재 상태에서는 요청을 삭제할 수 없습니다.")

        validate_delete_counters([request_id], [])
        songs_data = load_json(SONGS_JSON_PATH, "songs")
        reserved = get_reserved_audio(target, requests_data, songs_data, required=False)
        audio_paths = [reserved[2]] if reserved is not None else []

        # 다른 요청 데이터와 카운터는 그대로 유지
        requests_data["requests"] = [
            item for item in requests_data["requests"]
            if item.get("request_id") != request_id
        ]
        result = commit_deletion(
            [(REQUESTS_JSON_PATH, requests_data)], audio_paths
        )

    return {
        "message": "음원 등록 요청이 영구 삭제되었습니다.",
        "request_id": request_id,
        **result
    }


# ============================================================
# 등록 음원 영구 삭제 API
# ============================================================

@app.delete("/api/songs/{song_id}")
async def delete_song(song_id: str):
    validate_delete_id(song_id, "song_")

    with data_lock:
        songs_data = load_json(SONGS_JSON_PATH, "songs")
        requests_data = load_json(REQUESTS_JSON_PATH, "requests")
        playlists_data = load_json(PLAYLISTS_JSON_PATH, "playlists")

        targets = [item for item in songs_data["songs"] if item.get("id") == song_id]
        if not targets:
            raise HTTPException(status_code=404, detail="해당 등록 음원을 찾을 수 없습니다.")
        if len(targets) != 1:
            raise HTTPException(status_code=500, detail="중복 곡 ID가 존재합니다. 삭제를 중단합니다.")

        target = targets[0]
        linked_requests = [
            item for item in requests_data["requests"] if item.get("song_id") == song_id
        ]
        if any(item.get("status") == "analyzing" for item in linked_requests):
            raise HTTPException(status_code=409, detail="분석 중인 요청과 연결된 곡은 삭제할 수 없습니다.")
        if any(item.get("status") != "registered" for item in linked_requests):
            raise HTTPException(status_code=500, detail="연결된 요청의 상태가 올바르지 않습니다.")

        request_ids = [item.get("request_id") for item in linked_requests]
        validate_delete_counters(request_ids, [song_id])
        for request_id in request_ids:
            if sum(item.get("request_id") == request_id for item in requests_data["requests"]) != 1:
                raise HTTPException(status_code=500, detail="중복 요청 ID가 존재합니다. 삭제를 중단합니다.")

        # 곡에 기록된 실제 파일명만 삭제하며 다른 곡의 파일은 보호
        audio_info = target.get("audio")
        filename = audio_info.get("filename") if isinstance(audio_info, dict) else None
        audio_path = get_delete_audio_path(AUDIO_DIR, filename)
        if not filename.startswith(f"{song_id}_"):
            raise HTTPException(status_code=500, detail="곡 ID와 음원 파일명이 일치하지 않습니다.")
        for item in songs_data["songs"]:
            if item is target:
                continue
            other_audio = item.get("audio")
            other_filename = other_audio.get("filename") if isinstance(other_audio, dict) else None
            if isinstance(other_filename, str) and other_filename.casefold() == filename.casefold():
                raise HTTPException(status_code=409, detail="다른 곡과 공유하는 음원 파일은 삭제할 수 없습니다.")

        # 등록곡과 충돌하는 미등록 예약이 있으면 삭제를 중단
        if any(item.get("reserved_song_id") == song_id or (
            isinstance(item.get("audio_filename"), str)
            and item["audio_filename"].casefold() == filename.casefold()
        ) for item in requests_data["requests"]):
            raise HTTPException(status_code=409, detail="다른 요청의 예약 정보와 충돌하는 음원은 삭제할 수 없습니다.")
        audio_paths = [audio_path]

        # 모든 플레이리스트에서 해당 곡 참조만 제거하고 기존 순서는 유지
        updated_playlists = []
        for playlist in playlists_data["playlists"]:
            if not isinstance(playlist, dict) or not isinstance(playlist.get("song_ids"), list):
                raise HTTPException(status_code=500, detail="플레이리스트의 song_ids 형식이 올바르지 않습니다.")
            old_ids = playlist["song_ids"]
            new_ids = [item for item in old_ids if item != song_id]
            if len(old_ids) != len(new_ids):
                playlist["song_ids"] = new_ids
                updated_playlists.append({
                    "playlist_id": playlist.get("id"),
                    "removed_count": len(old_ids) - len(new_ids)
                })

        songs_data["songs"] = [item for item in songs_data["songs"] if item.get("id") != song_id]
        requests_data["requests"] = [
            item for item in requests_data["requests"] if item.get("song_id") != song_id
        ]

        # 변경된 JSON만 저장하며 ID 카운터는 수정하지 않음
        json_updates = [(SONGS_JSON_PATH, songs_data)]
        if linked_requests:
            json_updates.append((REQUESTS_JSON_PATH, requests_data))
        if updated_playlists:
            json_updates.append((PLAYLISTS_JSON_PATH, playlists_data))

        result = commit_deletion(json_updates, audio_paths)

    return {
        "message": "등록 음원 및 관련 데이터가 영구 삭제되었습니다.",
        "song_id": song_id,
        "deleted_request_ids": request_ids,
        "updated_playlists": updated_playlists,
        **result
    }


# ============================================================
# 등록 음원 조회 공통 함수
# ============================================================

def find_registered_song(song_id: str):
    # 호출부에서 data_lock을 획득한 상태로 실행해야 함
    validate_delete_id(song_id, "song_")
    songs_data = load_json(SONGS_JSON_PATH, "songs")
    targets = [item for item in songs_data["songs"] if item.get("id") == song_id]

    if not targets:
        raise HTTPException(status_code=404, detail="해당 등록 음원을 찾을 수 없습니다.")
    if len(targets) != 1:
        raise HTTPException(status_code=500, detail="중복 곡 ID가 존재합니다.")

    return targets[0]


def get_playable_audio_path(song: dict) -> Path:
    # 등록된 곡에 기록된 파일명으로만 실제 재생 경로를 결정
    audio_info = song.get("audio")
    filename = audio_info.get("filename") if isinstance(audio_info, dict) else None

    if (
        not isinstance(filename, str)
        or not filename.lower().endswith(".mp3")
        or not filename.startswith(f'{song["id"]}_')
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)
    ):
        raise HTTPException(status_code=500, detail="등록 음원 파일명이 올바르지 않습니다.")

    path = AUDIO_DIR / filename

    # 다른 폴더나 심볼릭 링크를 통한 파일 접근 차단
    try:
        if AUDIO_DIR.is_symlink() or path.is_symlink() or path.resolve().parent != AUDIO_DIR.resolve():
            raise HTTPException(status_code=500, detail="등록 음원 경로가 올바르지 않습니다.")
        if not path.is_file():
            raise HTTPException(status_code=404, detail="등록 음원 MP3 파일을 찾을 수 없습니다.")
    except (OSError, RuntimeError) as error:
        raise HTTPException(status_code=500, detail="등록 음원 경로를 확인할 수 없습니다.") from error

    return path


# ============================================================
# 등록 음원 목록 및 상세 조회 API
# ============================================================

@app.get("/api/songs")
async def get_songs(response: Response):
    # 검수 대기 및 승인 음원을 모두 조회하며 저장 순서를 유지
    with data_lock:
        data = load_json(SONGS_JSON_PATH, "songs")

    # 삭제 또는 등록 이후 항상 최신 목록을 조회하도록 캐시 방지
    response.headers["Cache-Control"] = "no-store"
    return {
        "version": data["version"],
        "total": len(data["songs"]),
        "songs": data["songs"]
    }


@app.get("/api/songs/{song_id}")
async def get_song(song_id: str, response: Response):
    # 자동 분석 결과와 현재 검수 상태를 포함한 기존 곡 정보 반환
    with data_lock:
        song = find_registered_song(song_id)

    response.headers["Cache-Control"] = "no-store"
    return {"song": song}


# ============================================================
# 등록 음원 재생 API
# ============================================================

@app.head("/api/songs/{song_id}/audio", include_in_schema=False)
@app.get(
    "/api/songs/{song_id}/audio",
    response_class=FileResponse,
    responses={
        200: {"content": {"audio/mpeg": {}}, "description": "전체 MP3 음원"},
        206: {"content": {"audio/mpeg": {}}, "description": "MP3 일부 바이트"},
        404: {"description": "곡 또는 음원 파일 없음"},
        416: {"description": "요청한 바이트 범위가 올바르지 않음"}
    }
)
async def get_song_audio(song_id: str):
    # 검수 대기 음원도 확인 및 미리 듣기를 위해 재생 허용
    with data_lock:
        song = find_registered_song(song_id)
        audio_path = get_playable_audio_path(song)

    # 파일 전체를 메모리에 올리지 않고 전송하며 바이트 범위 요청을 지원
    # 파일명 헤더를 지정하지 않아 브라우저에서 직접 재생할 수 있도록 구성
    return FileResponse(
        path=audio_path,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"}
    )
