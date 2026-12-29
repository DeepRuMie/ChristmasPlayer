# ============================================================
# 파일명    : main.py
# 기능      : 크리스마스 플레이어 백엔드 서버 및 음원 등록·분석·조회·재생·삭제 관리
# 수정일시  : 2026-12-06
# ============================================================

import sqlite3
import sys
import re
import threading
import tempfile
import os
import json
import hashlib
import uuid
import logging
import stat

from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse, parse_qs

from fastapi import FastAPI, HTTPException, Request, Response, BackgroundTasks, Query
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, StrictInt, StrictBool, StrictStr
from starlette.concurrency import run_in_threadpool

from backend import duplicate_review, saved_playlists, my_playlists
from backend import database_manager, data_repository, playlist_manager, cover_manager, playback_manager
from backend.playback_order import DEFAULT_POLICY
from backend import music_metadata, frontend_files, playback_state, playlist_preview
from backend.audio_importer import AudioImportError, MAX_AUDIO_BYTES, publish_mp3
from backend.audio_downloader import (
    AudioDownloadError, AudioDownloadTimeout, UnsupportedAudioSource,
    download_mp3, validate_download_source, download_method, normalize_youtube_url, TEST_AUDIO_URL
)

from analyzer.analysis_pipeline import analyze_integrated


# ============================================================
# 경로 및 기본 설정
# ============================================================

# 프로젝트 루트 경로
PROJECT_DIR = Path(__file__).resolve().parent.parent

# SQLite 데이터베이스 경로
DB_PATH = database_manager.DB_PATH

# 음원 저장 경로
AUDIO_DIR = PROJECT_DIR / "audio"

# 단일 서버 프로세스 내 DB 및 음원 처리 동시 접근 방지용 잠금
data_lock = threading.Lock()

# 여러 음원이 동시에 GPU 분석을 실행하지 않도록 분석 전용 잠금 사용
analysis_lock = threading.Lock()

# 자동 처리 예약 및 실행 중에는 동일 요청의 다른 수동 처리를 차단함
active_auto_requests = set()
auto_worker_request = ContextVar("auto_worker_request", default=None)

# 단일 서버 프로세스의 재분석 작업 상태. 실제 분석 결과는 SQLite에 보존한다.
reanalysis_jobs = {}
legacy_analysis_pins = {}


# ============================================================
# FastAPI 애플리케이션 생성
# ============================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 기존 JSON은 자동 이전하지 않으며 DB 누락 시 조용히 빈 DB를 생성하지 않음
    if not DB_PATH.is_file() and any((PROJECT_DIR / "data" / name).exists()
                                    for name in ("songs.json", "requests.json", "playlists.json", "id_counters.json")):
        raise RuntimeError("SQLite DB가 없습니다. 기존 DB를 복원하거나 명시적으로 초기화하세요.")
    database_manager.initialize_database(DB_PATH)
    # 이전 서버에서 중단된 자동 요청은 임의 재다운로드하지 않고 재시도 가능 상태로 복구함
    with data_lock, database_manager.transaction(DB_PATH) as db:
        # 지문 계산 도중 중단되면 다음 시작 시 검토할 수 있게 한다.
        if duplicate_review.enabled(db):
            db.execute("UPDATE requests SET status='awaiting_confirmation' WHERE status='fingerprinting'")
        db.execute("""UPDATE requests SET status = 'waiting_audio'
                      WHERE auto_process = 1 AND status IN ('importing', 'analyzing')""")
        db.execute("""UPDATE requests SET processing_error = COALESCE(processing_error, ?)
                      WHERE auto_process = 1 AND status NOT IN ('registered','awaiting_confirmation','cancelled')""",
                   ('서버 재시작으로 처리 중단: 동일 URL로 다시 신청하여 재시도할 수 있습니다.',))
        saved_playlists.recover(db)
    with data_lock:
        reconcile_missing_audio_locked()
    yield


app = FastAPI(
    title="Christmas Player API",
    description="크리스마스 플레이어 서버",
    version="1.7.0",
    lifespan=lifespan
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
# 공통 SQLite 데이터 관리 함수
# ============================================================

@app.exception_handler(sqlite3.Error)
async def database_error_handler(request: Request, error: sqlite3.Error):
    # 내부 SQL 및 경로 정보를 응답에 노출하지 않음
    return JSONResponse(status_code=500, content={"detail": "데이터베이스 처리 실패"})


def load_requests(connection=None):
    return data_repository.load_requests(DB_PATH, connection)


def load_songs(connection=None):
    try:
        return data_repository.load_songs(DB_PATH, connection)
    except ValueError as error:
        raise HTTPException(status_code=500, detail="등록 음원 데이터 형식 오류") from error


def load_playlists(connection=None):
    return data_repository.load_playlists(DB_PATH, connection)


def load_id_counters(connection=None):
    try:
        return data_repository.load_id_counters(DB_PATH, connection)
    except RuntimeError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


def generate_id(items, key_name: str, prefix: str) -> str:
    # 기존 호출 형식 유지. 실제 ID 및 예약 ID 정합성은 DB 관리 모듈에서 검사함
    counter_types = {"request_": "request", "song_": "song", "playlist_": "playlist"}
    if prefix not in counter_types:
        raise HTTPException(status_code=500, detail=f"지원하지 않는 ID 접두사입니다: {prefix}")
    try:
        return database_manager.generate_id(counter_types[prefix], DB_PATH)
    except RuntimeError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


def save_request(target, expected, connection=None):
    # 다른 처리에서 요청이 변경된 경우 기존 상태를 덮어쓰지 않음
    if connection is None:
        with database_manager.transaction(DB_PATH) as db:
            save_request(target, expected, db)
    elif not data_repository.update_request(connection, target, expected):
        raise HTTPException(status_code=409, detail="요청 상태가 변경되었습니다.")
    else:
        saved_playlists.request_changed(connection, target, expected)


def reset_request_status(request_id, expected_status):
    # 예약 정보 및 이미 저장한 파일을 유지하고 해당 상태에서만 재시도 가능하게 복구
    with database_manager.transaction(DB_PATH) as db:
        db.execute("UPDATE requests SET status = 'waiting_audio' WHERE request_id = ? AND status = ?",
                   (request_id, expected_status))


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
async def create_music_request(request: MusicRequest, background_tasks: BackgroundTasks, auto_process: bool = True):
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

    # 일반 신청은 자동 처리하며 기존 수동 등록 흐름도 명시적으로 선택할 수 있음
    if auto_process:
        return submit_auto_request(title, artist, source_url, background_tasks)

    # SQLite에 요청 데이터 추가
    with data_lock:
        data = load_requests()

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

        with database_manager.transaction(DB_PATH) as db:
            data_repository.insert_request(db, new_request)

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
        reconcile_missing_audio_locked()
        data = load_requests()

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
        guard_auto_request(request_id, check_source=True)
        requests_data = load_requests()
        songs_data = load_songs()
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
            expected = target.copy()
            target["reserved_song_id"] = song_id
            target["audio_filename"] = filename
            target["status"] = "waiting_audio"
            save_request(target, expected)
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
        guard_auto_request(request_id, check_source=True)
        requests_data = load_requests()
        songs_data = load_songs()
        target = get_target_request(requests_data, request_id)
        if target.get("status") != "waiting_audio":
            raise HTTPException(status_code=409, detail="현재 상태에서는 음원을 수신할 수 없습니다.")
        _, _, destination = get_reserved_audio(target, requests_data, songs_data)
        if destination.exists():
            raise HTTPException(status_code=409, detail="예약 음원이 이미 있습니다. 기존 분석 API를 이용하세요.")
        # 수신 및 검증 중에 다른 API에서 분석하거나 삭제하지 못하도록 상태 변경
        expected = target.copy()
        target["status"] = "importing"
        save_request(target, expected)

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
                reset_request_status(request_id, "importing")


# ============================================================
# 외부 및 로컬 음원 다운로드 및 자동 분석 API
# ============================================================

@app.post("/api/requests/{request_id}/download")
async def download_music_request(request_id: str):
    # 요청에 저장된 주소가 지원되는 음원 주소인지 먼저 확인
    with data_lock:
        guard_auto_request(request_id, check_source=True)
        requests_data = load_requests()
        target = get_target_request(requests_data, request_id)
        source_url = target.get("source_url")
        if target.get("status") not in ("received", "waiting_audio") or target.get("song_id") is not None:
            raise HTTPException(status_code=409, detail="현재 상태에서는 음원을 다운로드할 수 없습니다.")
    try:
        validate_download_source(source_url)
    except UnsupportedAudioSource as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    # 명시적 수동 다운로드도 출처가 확인된 경우 불필요한 다운로드를 생략한다.
    with data_lock, database_manager.transaction(DB_PATH) as db:
        current = get_target_request(load_requests(db), request_id)
        if current != target:
            raise HTTPException(409, "신청 상태가 바뀌었습니다.")
        if duplicate_review.enabled(db) and current.get('reserved_song_id') is None:
            ids = source_song_ids(db,source_key(source_url))
            if ids:
                automatic = db.execute("SELECT auto_process FROM requests WHERE request_id=?", (request_id,)).fetchone()[0]
                if len(ids)!=1 or automatic:
                    raise HTTPException(409, "신청 중 같은 영상이 등록되었습니다. 보관곡을 확인해 주세요.")
                sid = next(iter(ids))
                song = next((s for s in load_songs(db)['songs'] if s['id']==sid),None)
                if not song or not playable(song):
                    raise HTTPException(409, "기존 음원 파일과 분석 정보를 확인하세요.")
                done = dict(current,status='registered',song_id=sid,completed_at=datetime.now().isoformat(timespec='seconds'))
                save_request(done,current,db)
                return dict(request_id=request_id,reused=True,song=song_with_cover(song))

    # 기존 준비 기능으로 곡 ID 및 최종 파일명 예약
    await prepare_music_request(request_id)
    partial = None
    with data_lock:
        requests_data = load_requests()
        songs_data = load_songs()
        target = get_target_request(requests_data, request_id)
        if target.get("status") != "waiting_audio" or target.get("source_url") != source_url:
            raise HTTPException(status_code=409, detail="현재 상태에서는 음원을 다운로드할 수 없습니다.")
        _, _, destination = get_reserved_audio(target, requests_data, songs_data)
        if destination.exists():
            raise HTTPException(status_code=409, detail="예약 음원이 이미 있습니다. 기존 분석 API를 이용하세요.")
        # 기존 수신 중 상태를 사용하여 다른 처리와의 충돌 방지
        expected = target.copy()
        target["status"] = "importing"
        save_request(target, expected)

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
                reset_request_status(request_id, "importing")


# ============================================================
# 음원 분석 및 등록 API
# ============================================================

@app.post("/api/requests/{request_id}/analyze")
def analyze_music_request(request_id: str):
    # 기존 수동 분석 API는 동일한 분석 및 등록 함수를 호출
    return analyze_reserved_music(request_id)


def analysis_fields(integrated_result):
    # 기존 등록과 재분석에서 동일한 분석 결과 구성 및 기본 하이라이트를 사용한다.
    analysis_result = integrated_result['librosa']
    playback_result = integrated_result['playback']
    ai_structure = {key: value for key, value in integrated_result['ai_structure'].items() if key != 'path'}
    highlight_candidates = analysis_result['highlight_candidates']
    default_highlight = highlight_candidates[0] if highlight_candidates else {
        'start': 0, 'end': min(30, analysis_result['duration'])}
    return {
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
    }


# 등록만 직렬화한다. 확인 대기나 사용자의 미리듣기 동안에는 잠금을 유지하지 않는다.
registration_lock = threading.Lock()


def review_target(rid, statuses):
    validate_delete_id(rid, "request_")
    requests = load_requests()
    target = get_target_request(requests,rid)
    if target['status'] not in statuses or target['song_id'] is not None:
        raise HTTPException(409, "이미 처리했거나 상태가 변경된 신청입니다.")
    path = get_reserved_audio(target,requests,load_songs())[2]
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise HTTPException(409, "예약 파일의 연결 상태를 확인하세요.")
    return target,path


def review_existing(target, path, review, selected, method):
    # 호출자는 데이터 잠금을 보유한다. 재사용 또는 취소에만 예약 파일 정리를 허용한다.
    rid = target['request_id']
    current,verified = review_target(rid,('fingerprinting','awaiting_confirmation'))
    if current != target or verified != path:
        raise HTTPException(409, "예약 정보가 바뀌었습니다.")
    review.check_file(path)
    with database_manager.transaction(DB_PATH,immediate=False) as db:
        automatic = db.execute("SELECT auto_process FROM requests WHERE request_id=?", (rid,)).fetchone()[0]
    playlist_id = default_playlist_id() if selected and automatic else None
    sid = selected['song_id'] if selected else None
    if selected:
        song = find_registered_song(sid)
        existing = get_playable_audio_path(song)
        if (not song['analysis']['analyzed'] or existing.samefile(path)
                or duplicate_review.audio.file_sha256(existing) != selected['sha']):
            raise HTTPException(409, "기존 음원이 변경되었습니다. 다시 비교하세요.")
    done = dict(target,status='registered' if selected else 'cancelled',song_id=sid,
                completed_at=datetime.now().isoformat(timespec='seconds'),reserved_song_id=None,audio_filename=None)
    added = False

    def finish(db):
        nonlocal added
        if selected:
            duplicate_review.link(db,target['source_url'],sid,method)
            if playlist_id and not db.execute("SELECT 1 FROM playlist_songs WHERE playlist_id=? AND song_id=?",
                                               (playlist_id,sid)).fetchone():
                playlist_manager.add_song_in_transaction(db,playlist_id,sid)
                sync_playback_membership(db,playlist_id)
                added = True
        if method != 'exact_file':
            review.log(db,rid,'same' if selected else 'cancel',sid)
        save_request(done,target,db)
        db.execute("UPDATE requests SET processing_error=NULL WHERE request_id=?", (rid,))
    commit_deletion(finish,[path] if review.signature else [])
    return dict(request_id=rid,status=done['status'],song_id=sid,reused=bool(selected),added=added)


def analyze_reserved_music(request_id: str, from_import: bool = False, *, revision=None):
    with database_manager.transaction(DB_PATH,immediate=False) as db:
        enabled = duplicate_review.enabled(db)
    if not enabled:
        return analyze_verified_music(request_id,from_import)
    with registration_lock:
        with data_lock:
            guard_auto_request(request_id,check_source=True)
            allowed = ('awaiting_confirmation',) if revision else (('importing',) if from_import else ('received','waiting_audio'))
            target,path = review_target(request_id,allowed)
            if not path.is_file():
                raise HTTPException(404, "예약 음원을 찾지 못했습니다.")
            checking = dict(target,status='fingerprinting')
            save_request(checking,target)
        try:
            review = duplicate_review.inspect(DB_PATH,AUDIO_DIR,path)
            exact = [c for c in review.choices if c['kind']=='identical_file']
            if revision is not None and revision != review.revision:
                raise HTTPException(409, "비교 결과가 변경되었습니다. 다시 확인하세요.")
            with data_lock:
                if not revision and len(exact)==1:
                    return review_existing(checking,path,review,exact[0],'exact_file')
                if not revision and (review.issues or review.choices):
                    waiting = dict(checking,status='awaiting_confirmation')
                    with database_manager.transaction(DB_PATH) as db:
                        save_request(waiting,checking,db)
                        db.execute("UPDATE requests SET processing_error=NULL WHERE request_id=?", (request_id,))
                    return dict(request_id=request_id,status='awaiting_confirmation',processing=False)
            return analyze_verified_music(request_id,from_import,review=review,separate=bool(revision))
        except Exception:
            # 재검사 중 실패해도 사용자가 다시 판단할 수 있도록 예약 음원을 보존한다.
            with data_lock,database_manager.transaction(DB_PATH) as db:
                db.execute("""UPDATE requests SET status=? WHERE request_id=? AND status IN
                           ('fingerprinting','analyzing','waiting_audio')""",
                           ('awaiting_confirmation' if revision else 'waiting_audio',request_id))
            raise


class ReviewChoice(BaseModel):
    decision: Literal['same','different','cancel']
    candidate_song_id: str | None = Field(default=None,max_length=80)
    revision: str = Field(pattern=r'^[0-9a-f]{64}$')


def inspect_pending(rid):
    with data_lock:
        guard_auto_request(rid)
        target,path = review_target(rid,('awaiting_confirmation',))
    result = duplicate_review.inspect(DB_PATH,AUDIO_DIR,path)
    with data_lock:
        if review_target(rid,('awaiting_confirmation',)) != (target,path):
            raise HTTPException(409, "다른 기기에서 처리한 신청입니다.")
    return target,path,result


@app.get('/api/requests/{request_id}/review')
def get_review(request_id: str, response: Response):
    response.headers['Cache-Control']='no-store'
    target,_,review = inspect_pending(request_id)
    return review.detail(target)


@app.get('/api/requests/{request_id}/preview')
def preview_request(request_id: str):
    with data_lock:
        _,path = review_target(request_id,('awaiting_confirmation',))
        if not path.is_file():
            raise HTTPException(404,"예약 음원이 없습니다.")
        return FileResponse(path=path,media_type="audio/mpeg",headers={"Cache-Control":"no-store"})


def register_separately(rid,revision):
    token=auto_worker_request.set(rid)
    try:
        analyze_reserved_music(rid,revision=revision)
    except Exception:
        with data_lock,database_manager.transaction(DB_PATH) as db:
            db.execute("""UPDATE requests SET status='awaiting_confirmation',processing_error=?
                          WHERE request_id=? AND status IN ('fingerprinting','analyzing','waiting_audio','awaiting_confirmation')""",
                       ('비교 결과가 변경되었거나 등록에 실패했습니다. 다시 확인하세요.',rid))
    finally:
        with data_lock:
            active_auto_requests.discard(rid)
        auto_worker_request.reset(token)


@app.post('/api/requests/{request_id}/review')
def resolve_review(request_id: str, choice: ReviewChoice, background_tasks: BackgroundTasks):
    target,path,review = inspect_pending(request_id)
    if choice.revision != review.revision:
        raise HTTPException(409,"비교 대상이 변경되었습니다. 다시 열어 주세요.")
    with data_lock:
        guard_auto_request(request_id)
        if review_target(request_id,('awaiting_confirmation',)) != (target,path):
            raise HTTPException(409,"신청 정보가 변경되었습니다.")
        if choice.decision == 'cancel':
            return review_existing(target,path,review,None,'cancel')
        if not review.signature:
            raise HTTPException(409,"예약 음원이 없습니다. 취소 후 다시 신청하세요.")
        if choice.decision == 'same':
            selected = next((c for c in review.choices if c['song_id']==choice.candidate_song_id),None)
            if not selected:
                raise HTTPException(409,"표시된 후보 중에서 선택하세요.")
            return review_existing(target,path,review,selected,'confirmed')
        # 긴 AI 분석을 기다리지 않고 화면과 다른 신청을 계속 사용할 수 있다.
        active_auto_requests.add(request_id)
        background_tasks.add_task(register_separately,request_id,choice.revision)
        return dict(request_id=request_id,status='queued',processing=True)


def analyze_verified_music(request_id, from_import, *, review=None, separate=False):
    # 동기 분석은 FastAPI의 작업 스레드에서 실행하여 다른 API의 응답을 유지
    # 요청 데이터와 음원 데이터 읽기
    with data_lock:
        guard_auto_request(request_id, check_source=True)
        requests_data = load_requests()
        songs_data = load_songs()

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
        allowed_statuses = ("fingerprinting",) if review else (("importing",) if from_import else ("received", "waiting_audio"))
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
        expected = target_request.copy()
        target_request["status"] = "analyzing"
        save_request(target_request, expected)

    # 잠금 밖에서 실제 음원 분석 수행
    try:
        # GPU 분석을 순차 실행하고 기존 데이터 잠금은 점유하지 않음
        with analysis_lock:
            integrated_result = analyze_integrated(original_path)

        analysis_result = integrated_result["librosa"]
        fields = analysis_fields(integrated_result)
        if review:
            review.check_file(original_path)

    except Exception as error:
        # 분석 실패 시 요청 상태를 대기 상태로 복구
        with data_lock:
            reset_request_status(request_id, "analyzing")

        raise HTTPException(
            status_code=500,
            detail=f"음원 분석 실패: {error}"
        )

    # 분석 결과 저장 및 요청 완료 처리
    with data_lock:
        requests_data = load_requests()
        songs_data = load_songs()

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
            reset_request_status(request_id, "analyzing")
            raise HTTPException(status_code=409, detail="분석 중 음원 예약 정보 또는 파일이 변경되었습니다.")

        # 신규 등록과 재분석에서 같은 분석 필드 형식을 사용한다.
        new_song = {
            "id": song_id, "title": target_request["title"],
            "artist": target_request.get("artist", ""), "source_url": target_request["source_url"],
            "audio": {"filename": audio_filename, "duration": analysis_result["duration"], "format": "mp3"},
            **fields, "review_status": "pending"
        }

        # 등록 완료 후 예약 정보를 정리하고 실제 연결 ID만 유지
        expected = target_request.copy()
        target_request["status"] = "registered"
        target_request["completed_at"] = datetime.now().isoformat(timespec="seconds")
        target_request["song_id"] = song_id
        target_request["reserved_song_id"] = None
        target_request["audio_filename"] = None

        # 음원, 분석 결과 및 요청 완료를 동일 트랜잭션에서 확정
        try:
            # 자동 신청만 기본 목록에 연결하고 수동 등록은 기존 동작을 유지함
            with database_manager.transaction(DB_PATH, immediate=False) as db:
                automatic = db.execute("SELECT auto_process FROM requests WHERE request_id = ?", (request_id,)).fetchone()[0]
            playlist_id = default_playlist_id() if automatic else None
            with database_manager.transaction(DB_PATH) as db:
                if automatic:
                    # 등록 완료 시점에도 기존 영상의 중복 수록 여부를 재확인함
                    ensure_not_on_playlist(playlist_id, source_key(new_song['source_url']), db)
                data_repository.insert_song(db, new_song)
                if review:
                    review.register(db,new_song,request_id,separate)
                save_request(target_request, expected, db)
                if automatic:
                    playlist_manager.add_song_in_transaction(db, playlist_id, song_id)
                    sync_playback_membership(db, playlist_id)
                    db.execute("UPDATE requests SET processing_error = NULL WHERE request_id = ?", (request_id,))
        except Exception as error:
            reset_request_status(request_id, "analyzing")
            raise HTTPException(status_code=500, detail="등록 정보 저장 실패: 음원 예약을 유지합니다.") from error

    # 등록 이후 커버만 별도로 확보하며 실패해도 등록 결과는 유지함
    ensure_registered_cover(new_song)
    # 분석 및 등록 결과 반환
    return {
        "message": "음원 분석 및 등록이 완료되었습니다.",
        "request_id": request_id,
        "song": song_with_cover(new_song)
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


def commit_deletion(delete_records, audio_paths, cover_paths=()):
    # DB 트랜잭션 실패 시 삭제한 음원을 복원함 (단일 프로세스, 정상 예외 처리 범위)
    audio_backups = {}
    missing_files = []
    deleted_paths = []
    try:
        for path in dict.fromkeys([*audio_paths, *cover_paths]):
            try:
                audio_backups[path] = path.read_bytes()
            except FileNotFoundError:
                missing_files.append(path)

        with database_manager.transaction(DB_PATH) as db:
            delete_records(db)
            for path in audio_backups:
                path.unlink()
                deleted_paths.append(path)
    except Exception as error:
        rollback_errors = []
        for path in reversed(deleted_paths):
            try:
                with path.open("xb") as file:
                    file.write(audio_backups[path])
            except Exception as rollback_error:
                rollback_errors.append(f"{path.name}: {rollback_error}")
        reason = error.detail if isinstance(error, HTTPException) else str(error)
        if rollback_errors:
            detail = (f"삭제 실패 및 일부 복구 실패: {reason}. "
                      f"수동 정합성 확인 필요: {'; '.join(rollback_errors)}")
        else:
            detail = f"삭제 실패: {reason}. 완료된 변경 사항을 복구했습니다."
        if isinstance(error, HTTPException) and not rollback_errors:
            raise error
        raise HTTPException(status_code=500, detail=detail) from error

    return {
        "deleted_audio_files": [path.relative_to(PROJECT_DIR).as_posix() for path in deleted_paths if path in audio_paths],
        "missing_audio_files": [path.relative_to(PROJECT_DIR).as_posix() for path in missing_files if path in audio_paths],
        **({"deleted_cover_files": [path.relative_to(PROJECT_DIR).as_posix() for path in deleted_paths if path in cover_paths],
            "missing_cover_files": [path.relative_to(PROJECT_DIR).as_posix() for path in missing_files if path in cover_paths]} if cover_paths else {})
    }


# ============================================================
# 미등록 음원 요청 영구 삭제 API
# ============================================================

@app.delete("/api/requests/{request_id}")
async def delete_music_request(request_id: str):
    validate_delete_id(request_id, "request_")

    with data_lock:
        guard_auto_request(request_id)
        requests_data = load_requests()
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
        if target.get("status") not in ("received", "waiting_audio", "cancelled"):
            raise HTTPException(status_code=409, detail="확인 대기 중인 요청은 중복 확인 창에서 취소하세요.")

        validate_delete_counters([request_id], [])
        songs_data = load_songs()
        reserved = get_reserved_audio(target, requests_data, songs_data, required=False)
        audio_paths = [reserved[2]] if reserved is not None else []

        # 검증 당시 요청 상태가 유지된 경우만 해당 행을 삭제함
        def delete_records(db):
            current = get_target_request(load_requests(db), request_id)
            if current != target:
                raise HTTPException(status_code=409, detail="요청 상태가 변경되었습니다.")
            db.execute("DELETE FROM requests WHERE request_id = ?", (request_id,))

        result = commit_deletion(delete_records, audio_paths)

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
        return delete_song_locked(song_id)


def delete_song_locked(song_id: str, *, missing_only=False):
    # 호출자는 data_lock을 보유해야 한다.
    if reanalysis_active(song_id):
        raise HTTPException(status_code=409, detail="재분석 중인 음원은 삭제할 수 없습니다.")
    songs_data = load_songs()
    requests_data = load_requests()
    playlists_data = load_playlists()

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
    if missing_only and any(rid in active_auto_requests for rid in request_ids):
        raise HTTPException(status_code=409, detail="자동 처리 중인 요청은 정리할 수 없습니다.")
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
    try:
        image_path = cover_manager.cover_path(PROJECT_DIR, song_id)
    except (cover_manager.CoverError, OSError, RuntimeError) as error:
        raise HTTPException(status_code=500, detail="커버 이미지 경로 오류") from error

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

    # 화면에서 직접 삭제하는 기존 정책은 유지하고, 실제 파일이 사라진 경우만 이력까지 정리한다.
    def delete_records(db):
        if not missing_only and db.execute("""SELECT 1 FROM playback_items WHERE song_id = ? AND
                      (status != 'WAITING' OR started_at IS NOT NULL OR playlist_id IS NULL) LIMIT 1""", (song_id,)).fetchone():
            raise HTTPException(status_code=409, detail="현재 재생 중이거나 재생 이력이 있는 곡은 삭제할 수 없습니다.")
        queue_playlists = {row[0] for row in db.execute('SELECT playlist_id FROM playback_items WHERE song_id=?', (song_id,)) if row[0] is not None}
        queue_playlists.update(playlist['playlist_id'] for playlist in updated_playlists)
        before = {}
        modes = {}
        if missing_only:
            # 트랜잭션 안에서 다시 확인하여 복원된 음원은 정리하지 않는다.
            if not confirmed_missing_audio(target):
                raise HTTPException(status_code=409, detail="음원 누락 상태가 변경되었습니다.")
            # 이전 재생 탐색 경로에만 남은 참조까지 제거한다.
            for row in db.execute('SELECT playlist_id FROM playback_state'):
                state = playback_state.load(db, row[0])
                if any(song_id in state[k] for k in ('navigation', 'cycle_song_ids', 'cycle_consumed')) or song_id in state['settings'].get('_rotation_locks', []):
                    queue_playlists.add(row[0])
            for pid in queue_playlists:
                before[pid] = playback_manager._snapshot(db, pid)
                modes[pid] = playback_state._legacy_mode(db, pid)
            # 대기곡은 기존 동기화에서 순번을 유지하며 제거하고, 현재곡 및 종료 이력은 먼저 삭제한다.
            db.execute("DELETE FROM playback_items WHERE song_id=? AND (status!='WAITING' OR playlist_id IS NULL)", (song_id,))
        db.execute('DELETE FROM playlist_songs WHERE song_id=?', (song_id,))
        for playlist in updated_playlists:
            data_repository.compact_playlist(db, playlist["playlist_id"], datetime.now().isoformat(timespec="seconds"))
        for pid in queue_playlists:
            if missing_only and playback_state.load(db, pid) is not None:
                eligible, _ = playback_eligibility(db, pid)
                playback_state.sync_after_missing_song(db, pid, song_id, eligible, before[pid])
            else:
                sync_playback_membership(db, pid, modes.get(pid))
        data_repository.delete_song(db, song_id)

    if missing_only:
        # 외부에서 복원된 음원을 자동 정리 과정에서 삭제하지 않는다.
        if not confirmed_missing_audio(target):
            raise HTTPException(status_code=409, detail="음원 누락 상태가 변경되었습니다.")
        result = commit_deletion(delete_records, [], [image_path])
    else:
        result = commit_deletion(delete_records, audio_paths, [image_path])

    return {
        "message": "등록 음원 및 관련 데이터가 영구 삭제되었습니다.",
        "song_id": song_id,
        "deleted_request_ids": request_ids,
        "updated_playlists": updated_playlists,
        **result
    }


def confirmed_missing_audio(song):
    # 폴더 접근 실패, 파일명 변경 후보, 링크 및 비정상 파일은 삭제로 판단하지 않는다.
    filename = song.get('audio', {}).get('filename')
    try:
        path = get_delete_audio_path(AUDIO_DIR, filename)
        if not filename.startswith(song['id'] + '_'):
            return False
        if AUDIO_DIR.is_symlink() or not stat.S_ISDIR(AUDIO_DIR.stat().st_mode):
            return False
        names = [entry.name.casefold() for entry in AUDIO_DIR.iterdir()]
        if filename.casefold() in names or any(name.startswith(song['id'].casefold() + '_') for name in names):
            return False
        try:
            path.stat()
            return False
        except FileNotFoundError:
            # 검사 도중 폴더가 사라진 경우도 보호한다.
            return stat.S_ISDIR(AUDIO_DIR.stat().st_mode)
    except (OSError, RuntimeError):
        return False


def reconcile_missing_audio_locked():
    # 실제 파일 누락이 확인되면 기존 삭제 함수로 등록 및 재생 참조를 정리한다.
    logger = logging.getLogger(__name__)
    for song in load_songs()['songs']:
        sid = song['id']
        try:
            if reanalysis_active(sid) or not confirmed_missing_audio(song):
                continue
            delete_song_locked(sid, missing_only=True)
            logger.info('누락 음원 자동 정리: %s', sid)
        except HTTPException as error:
            logger.warning('누락 음원 자동 정리 보류: %s (%s)', sid, error.detail)



# ============================================================
# 단일 플레이리스트 및 자동 음원 신청
# ============================================================

class PlaylistSongRequest(BaseModel):
    song_id: str = Field(min_length=1, max_length=100)


class PlaylistPositionRequest(BaseModel):
    position: StrictInt = Field(ge=1, le=9223372036854775807)


class PlaylistOrderRequest(BaseModel):
    item_ids: list[StrictInt]


@app.exception_handler(playlist_manager.PlaylistError)
async def playlist_error_handler(request: Request, error: playlist_manager.PlaylistError):
    if isinstance(error, playlist_manager.PlaylistNotFoundError):
        status = 404
    elif isinstance(error, playlist_manager.PlaylistDuplicateError):
        status = 409
    else:
        status = 400
    return JSONResponse(status_code=status, content={"detail": str(error)})


@app.exception_handler(playlist_manager.PlaylistDataError)
async def playlist_data_error_handler(request: Request, error: playlist_manager.PlaylistDataError):
    return JSONResponse(status_code=500, content={"detail": str(error)})


def source_key(url):
    # 호스트와 추적 파라미터가 달라도 유튜브 동영상 ID가 같으면 동일 음원으로 판단함
    if url == TEST_AUDIO_URL:
        return ('local', url)
    try:
        normalized = normalize_youtube_url(url)
        return ('youtube', parse_qs(urlparse(normalized).query)['v'][0])
    except UnsupportedAudioSource:
        # 기존 수동 등록 주소는 문자열이 같을 때만 동일하게 취급함
        return ('legacy', url) if url else None


def default_playlist_id():
    return playlist_manager.get_or_create_default_playlist(db_path=DB_PATH)['id']


def source_song_ids(db, key):
    if key is None:
        return set()
    matches = {row[0] for row in db.execute("SELECT song_id,source_url FROM songs") if source_key(row[1])==key}
    if key[0]=='youtube' and duplicate_review.enabled(db):
        matches.update(row[0] for row in db.execute("SELECT song_id FROM song_sources WHERE video_id=?",(key[1],)))
    return matches


def ensure_not_on_playlist(playlist_id, key, db):
    if key is None:
        return
    ids = source_song_ids(db,key)
    for row in db.execute("SELECT song_id FROM playlist_songs WHERE playlist_id=?", (playlist_id,)):
        if row[0] in ids:
            raise HTTPException(status_code=409, detail="이미 플레이리스트에 수록된 음원입니다.")


def guard_auto_request(request_id, *, check_source=False):
    # 호출부는 data_lock을 확보해야 함. 자동 작업 자신만 예약된 요청을 처리할 수 있음
    if auto_worker_request.get() == request_id:
        return
    if request_id in active_auto_requests:
        raise HTTPException(status_code=409, detail="자동 처리 중인 요청입니다.")
    if check_source:
        # 기존 수동 API도 같은 영상의 자동 작업과 동시에 등록하지 못하도록 차단함
        with database_manager.transaction(DB_PATH, immediate=False) as db:
            target = db.execute('SELECT source_url FROM requests WHERE request_id = ?', (request_id,)).fetchone()
            if target is None:
                return
            key = source_key(target['source_url'])
            # 저장 목록에서 처리하는 신청도 동일 출처의 동시 등록을 차단한다.
            scope = "auto_process = 1"
            if saved_playlists.installed(db):
                scope += " OR request_id IN (SELECT request_id FROM saved_playlist_entries WHERE request_id IS NOT NULL)"
            rows = db.execute(f"SELECT request_id,source_url,status FROM requests WHERE ({scope}) AND status != 'registered'")
            if any(row['request_id'] != request_id and source_key(row['source_url']) == key and
                   (row['request_id'] in active_auto_requests or row['status'] in ('importing', 'analyzing', 'fingerprinting', 'awaiting_confirmation')) for row in rows):
                raise HTTPException(status_code=409, detail="동일 음원이 자동 처리 중입니다.")


def playable(song):
    if not song.get('analysis', {}).get('analyzed'):
        return False
    try:
        get_playable_audio_path(song)
    except HTTPException:
        return False
    return True


def new_request_record(title, artist, url):
    return {"request_id": generate_id([], "request_id", "request_"), "title": title, "artist": artist,
            "source_url": url, "status": "received", "requested_at": datetime.now().isoformat(timespec="seconds"),
            "completed_at": None, "song_id": None, "reserved_song_id": None, "audio_filename": None}


def submit_auto_request(title, artist, source_url, background_tasks):
    # 신규 자동 신청은 기존 다운로드 모듈의 허용 주소만 받음
    try:
        validate_download_source(source_url)
    except UnsupportedAudioSource as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    key = source_key(source_url)
    with data_lock:
        playlist_id = default_playlist_id()
        with database_manager.transaction(DB_PATH, immediate=False) as db:
            ensure_not_on_playlist(playlist_id, key, db)
            pending = [dict(row) for row in db.execute("SELECT * FROM requests WHERE status NOT IN ('registered','cancelled') ORDER BY rowid")
                       if source_key(row['source_url']) == key]
            ids = source_song_ids(db,key)
            if len(ids)>1:
                raise HTTPException(409,"동일 출처에 여러 곡이 연결되어 있어 확인이 필요합니다.")
            candidates = [song for song in load_songs(db)['songs'] if song['id'] in ids]
        if any(row['status']=='awaiting_confirmation' for row in pending):
            raise HTTPException(409,"중복 확인 대기 중입니다. 더보기에서 신청 현황을 열어 주세요.")
        if any(row['request_id'] in active_auto_requests or row['status'] in ('importing', 'analyzing', 'fingerprinting') for row in pending):
            raise HTTPException(status_code=409, detail="이미 다운로드 또는 분석 중인 음원입니다.")
        automatic = [row for row in pending if row['auto_process']]
        if len(automatic) > 1:
            raise HTTPException(status_code=409, detail="동일 음원의 자동 신청이 여러 건입니다. 요청 내역을 확인하세요.")
        # 실패한 자동 신청은 기존 예약 파일과 ID를 보존하여 재시도함
        if automatic:
            if candidates:
                raise HTTPException(status_code=409, detail="기존 등록 음원과 미완료 자동 신청이 함께 존재합니다. 미완료 신청을 삭제한 뒤 보관 음원을 추가하세요.")
            rid = automatic[0]['request_id']
            with database_manager.transaction(DB_PATH) as db:
                db.execute('UPDATE requests SET processing_error = NULL WHERE request_id = ?', (rid,))
                request = get_target_request(load_requests(db), rid)
        elif candidates:
            # 과거 중복 등록 데이터는 임의로 삭제하지 않고 재생 가능한 첫 번째 음원만 재활용함
            song = next((item for item in candidates if playable(item)), None)
            if song is None:
                raise HTTPException(status_code=409, detail="기존 음원의 MP3 또는 분석 정보가 누락되었습니다. 관리자 확인이 필요합니다.")
            request = new_request_record(title, artist, source_url)
            request.update(status='registered', song_id=song['id'], completed_at=datetime.now().isoformat(timespec='seconds'))
            with database_manager.transaction(DB_PATH) as db:
                ensure_not_on_playlist(playlist_id, key, db)
                data_repository.insert_request(db, request)
                db.execute('UPDATE requests SET auto_process = 1 WHERE request_id = ?', (request['request_id'],))
                playlist_manager.add_song_in_transaction(db, playlist_id, song['id'])
                sync_playback_membership(db, playlist_id)
            return {"message": "기존 음원을 재활용하여 플레이리스트에 추가했습니다.", "request": request,
                    "reused": True, "processing": False}
        else:
            request = new_request_record(title, artist, source_url)
            rid = request['request_id']
            with database_manager.transaction(DB_PATH) as db:
                data_repository.insert_request(db, request)
                db.execute('UPDATE requests SET auto_process = 1 WHERE request_id = ?', (rid,))
        # 응답 전 예약을 기록하여 동시 신청과 수동 API의 경쟁을 차단함
        active_auto_requests.add(rid)
        background_tasks.add_task(process_auto_request, rid)
        return {"message": "음원 신청이 접수되었습니다. 다운로드 및 분석을 진행합니다.", "request": request,
                "reused": False, "processing": True}


async def process_auto_request(request_id):
    # 기존 다운로드 및 분석 함수를 그대로 사용하며, 예약 파일이 있으면 분석만 재시도함
    token = auto_worker_request.set(request_id)
    try:
        with data_lock:
            requests = load_requests()
            target = get_target_request(requests, request_id)
            reserved = get_reserved_audio(target, requests, load_songs(), required=False)
            has_file = reserved is not None and reserved[2].is_file()
        if has_file:
            await run_in_threadpool(analyze_reserved_music, request_id)
        else:
            await download_music_request(request_id)
    except Exception as error:
        # 내부 경로와 외부 프로그램 출력은 사용자에게 노출하지 않음
        code = error.status_code if isinstance(error, HTTPException) else 500
        # 자동 처리의 원인 예외에서 허용된 진단 문구만 추출한다.
        summary = saved_playlists.failure_summary(code, error.__cause__)
        if code == 422 and isinstance(error.__cause__, AudioImportError):
            summary = saved_playlists._IMPORT
        with data_lock, database_manager.transaction(DB_PATH) as db:
            db.execute("""UPDATE requests SET status = CASE WHEN status IN ('importing','analyzing') THEN 'waiting_audio' ELSE status END,
                          processing_error = ? WHERE request_id = ? AND status != 'registered'""",
                       (summary or f'음원 처리 실패 (HTTP {code}). 동일 URL로 다시 신청하여 재시도할 수 있습니다.', request_id))
    finally:
        with data_lock:
            active_auto_requests.discard(request_id)
        auto_worker_request.reset(token)


def pending_auto_requests():
    # 기존 수동 신청은 현재 플레이리스트의 처리 목록에 포함하지 않음
    with database_manager.transaction(DB_PATH, immediate=False) as db:
        rows = db.execute("""SELECT request_id,title,artist,source_url,status,requested_at,processing_error
                             FROM requests WHERE (auto_process = 1 AND status NOT IN ('registered','cancelled'))
                             OR status IN ('awaiting_confirmation','fingerprinting') ORDER BY rowid""").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        if row['status']=='awaiting_confirmation':
            state = 'queued' if row['request_id'] in active_auto_requests else 'awaiting_confirmation'
        elif row['status']=='fingerprinting':
            state = 'fingerprinting'
        elif row['request_id'] in active_auto_requests or row['status'] in ('importing','analyzing'):
            state = 'analyzing' if row['status'] == 'analyzing' else 'downloading' if row['status'] == 'importing' else 'queued'
        else:
            state = 'failed'
        item['processing_state'] = state
        result.append(item)
    return result


@app.get('/api/playlist')
async def get_default_playlist(response: Response):
    with data_lock:
        reconcile_missing_audio_locked()
        playlist = playlist_manager.get_or_create_default_playlist(db_path=DB_PATH)
        pending = pending_auto_requests()
    response.headers['Cache-Control'] = 'no-store'
    return {"playlist": playlist_with_covers(playlist), "pending_requests": pending}


# 개발 08-02: 결합 조회 시 동일한 곡 목록과 신청 목록을 재사용한다.
# 호출자는 data_lock을 획득한 상태여야 한다.
def available_playlist_songs_locked(playlist_id, *, raw_songs=None, playlist=None, pending=None):
    available = playlist_manager.get_available_songs(playlist_id, db_path=DB_PATH)
    songs = {song['id']: song for song in (raw_songs if raw_songs is not None else load_songs()['songs'])}
    if playlist is None:
        playlist = playlist_manager.get_playlist(playlist_id, db_path=DB_PATH)
    occupied = {source_key(songs[sid]['source_url']) for sid in playlist['song_ids']}
    occupied.discard(None)
    # 처리 중인 자동 신청과 보관 음원이 동시에 추가되지 않도록 목록에서도 제외함
    occupied.update(source_key(row['source_url']) for row in (pending if pending is not None else pending_auto_requests()) if row['processing_state'] != 'failed')
    result = []
    unavailable = []
    for item in available['songs']:
        key = source_key(item['source_url'])
        if not playable(songs[item['id']]):
            unavailable.append({**song_with_cover(item), 'audio_available': False})
            continue
        if key in occupied:
            continue
        result.append(song_with_cover(item))
        if key is not None:
            occupied.add(key)
    return {"version": 1, "total": len(result), "songs": result, "unavailable_songs": unavailable}


@app.get('/api/playlist/available')
async def get_available_playlist_songs(response: Response):
    with data_lock:
        reconcile_missing_audio_locked()
        result = available_playlist_songs_locked(default_playlist_id())
    response.headers['Cache-Control'] = 'no-store'
    return result


@app.post('/api/playlist/restore-all')
def restore_all_playlist_songs(response: Response):
    # 보관곡 조회와 동일한 기준을 사용하고, 일괄 복원 및 대기열 동기화를 한 트랜잭션으로 처리함
    with data_lock:
        playlist_id = default_playlist_id()
        pending_keys = {source_key(row['source_url']) for row in pending_auto_requests()
                        if row['processing_state'] != 'failed'}
        restored = []
        with database_manager.transaction(DB_PATH) as db:
            songs = {song['id']: song for song in load_songs(db)['songs']}
            members = {row['song_id'] for row in db.execute(
                'SELECT song_id FROM playlist_songs WHERE playlist_id=?', (playlist_id,))}
            occupied = {source_key(songs[sid]['source_url']) for sid in members} | pending_keys
            occupied.discard(None)
            candidates = db.execute("""SELECT s.song_id FROM songs s JOIN audio_analysis a
                ON a.song_id=s.song_id AND a.analyzed=1 ORDER BY s.rowid""").fetchall()
            for row in candidates:
                sid = row['song_id']
                song = songs[sid]
                key = source_key(song['source_url'])
                if sid in members or key in occupied or not playable(song):
                    continue
                playlist_manager.add_song_in_transaction(db, playlist_id, sid)
                restored.append(sid)
                if key is not None:
                    occupied.add(key)
            if restored:
                sync_playback_membership(db, playlist_id)
        playlist = playlist_with_covers(playlist_manager.get_playlist(playlist_id, db_path=DB_PATH))
    response.headers['Cache-Control'] = 'no-store'
    return {'restored_count': len(restored), 'restored_song_ids': restored, 'playlist': playlist}


@app.post('/api/playlist/songs', status_code=201)
async def add_default_playlist_song(request: PlaylistSongRequest):
    with data_lock:
        playlist_id = default_playlist_id()
        song = find_registered_song(request.song_id)
        if not playable(song):
            raise HTTPException(status_code=409, detail="분석 정보 또는 실제 MP3 파일을 사용할 수 없습니다.")
        key = source_key(song['source_url'])
        if key is not None and any(source_key(row['source_url']) == key and row['processing_state'] != 'failed' for row in pending_auto_requests()):
            raise HTTPException(status_code=409, detail="자동 처리 중인 음원입니다.")
        with database_manager.transaction(DB_PATH) as db:
            ensure_not_on_playlist(playlist_id, key, db)
            playlist_manager.add_song_in_transaction(db, playlist_id, song['id'])
            sync_playback_membership(db, playlist_id)
        return {"playlist": playlist_with_covers(playlist_manager.get_playlist(playlist_id, db_path=DB_PATH))}


@app.delete('/api/playlist/songs/{item_id}')
async def remove_default_playlist_song(item_id: int):
    with data_lock:
        playlist_id = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            playlist = playlist_manager.remove_song_in_transaction(db, playlist_id, item_id)
            sync_playback_membership(db, playlist_id)
    return {"playlist": playlist_with_covers(playlist)}


@app.patch('/api/playlist/songs/{item_id}/position')
async def move_default_playlist_song(item_id: int, request: PlaylistPositionRequest):
    with data_lock:
        playlist = playlist_manager.move_song(default_playlist_id(), item_id, request.position, db_path=DB_PATH)
    return {"playlist": playlist_with_covers(playlist)}


@app.put('/api/playlist/order')
async def reorder_default_playlist(request: PlaylistOrderRequest):
    with data_lock:
        playlist = playlist_manager.reorder_songs(default_playlist_id(), request.item_ids, db_path=DB_PATH)
    return {"playlist": playlist_with_covers(playlist)}


# ============================================================
# 재생 대기열 및 재생 이벤트 API
# ============================================================

class PlaybackSyncRequest(BaseModel):
    playback_mode: Literal['A', 'B', 'C'] | None = None


class PlaybackIdentityRequest(BaseModel):
    # SQLite 행 번호가 재사용되어도 과거 요청으로 새 항목을 변경하지 않음
    playback_id: StrictInt = Field(ge=1, le=9223372036854775807)
    created_at: str = Field(min_length=1, max_length=64)


class PlaybackMoveRequest(BaseModel):
    expected_revision: StrictInt | None = Field(default=None, ge=1, le=9223372036854775807)
    position: StrictInt = Field(ge=1, le=9223372036854775807)
    created_at: str = Field(min_length=1, max_length=64)


class PlaybackLockRequest(BaseModel):
    expected_revision: StrictInt | None = Field(default=None, ge=1, le=9223372036854775807)
    is_locked: StrictBool
    created_at: str = Field(min_length=1, max_length=64)


class PlaybackStartRequest(PlaybackIdentityRequest, PlaybackSyncRequest):
    pass


class PlaybackFinishRequest(PlaybackIdentityRequest, PlaybackSyncRequest):
    status: Literal['PLAYED', 'SKIPPED', 'ERROR'] = 'PLAYED'


class PlaybackAdvanceRequest(PlaybackFinishRequest):
    next_playback_id: StrictInt = Field(ge=1, le=9223372036854775807)
    next_created_at: str = Field(min_length=1, max_length=64)


@app.exception_handler(playback_manager.PlaybackError)
async def playback_error_handler(request: Request, error: playback_manager.PlaybackError):
    status = (404 if isinstance(error, playback_manager.PlaybackNotFoundError) else
              409 if isinstance(error, playback_manager.PlaybackConflictError) else 400)
    return JSONResponse(status_code=status, content={'detail': str(error)})


@app.exception_handler(playback_manager.PlaybackDataError)
async def playback_data_error_handler(request: Request, error: playback_manager.PlaybackDataError):
    return JSONResponse(status_code=500, content={'detail': str(error)})


def playback_eligibility(db, playlist_id):
    # 원본 분석 JSON 전체를 반복 파싱하지 않고 실제 수록 음원의 파일과 분석 여부만 확인함
    eligible, unavailable = [], []
    for row in db.execute('''SELECT s.song_id,s.audio_filename,a.analyzed
        FROM playlist_songs p JOIN songs s ON s.song_id=p.song_id
        LEFT JOIN audio_analysis a ON a.song_id=s.song_id
        WHERE p.playlist_id=? ORDER BY p.position''', (playlist_id,)):
        song = {'id': row['song_id'], 'audio': {'filename': row['audio_filename']},
                'analysis': {'analyzed': bool(row['analyzed'])}}
        (eligible if playable(song) else unavailable).append(row['song_id'])
    return eligible, unavailable


def sync_playback_membership(db, playlist_id, playback_mode=None):
    # 등록/수록/제거와 대기열 변경이 하나의 트랜잭션에서 확정되도록 함
    eligible, _ = playback_eligibility(db, playlist_id)
    return playback_manager.sync_queue_in_transaction(db, playlist_id, playback_mode,
                                                       eligible_song_ids=eligible)


def playback_availability(playlist_id):
    with database_manager.transaction(DB_PATH, immediate=False) as db:
        return playback_eligibility(db, playlist_id)


def playback_response(state, response):
    # 대기열은 수록 목록과 별개의 실제 재생 순서임. 수록 항목 ID는 제거 UI 연결용으로 제공함
    playlist_id = state['playlist_id']
    with database_manager.transaction(DB_PATH, immediate=False) as db:
        eligible, unavailable = playback_eligibility(db, playlist_id)
        managed = playback_state.load(db, playlist_id)
        control = playback_state.view(db, playlist_id, eligible) if managed is not None else {}
        expected = set(eligible)
        if state['current']:
            expected.discard(state['current']['song_id'])
        if managed and managed['selected_mode'] == 'C':
            expected.difference_update(managed['cycle_consumed'])
        sync_required = expected != {row['song_id'] for row in state['waiting']}
        items = {row['song_id']: row['item_id'] for row in db.execute(
            'SELECT song_id,item_id FROM playlist_songs WHERE playlist_id=?', (playlist_id,))}
        rotation = playback_state.rotation_view(db, playlist_id, eligible)
        missing = [{**dict(row), 'audio_available': False,
                    'cover_url': cover_manager.cover_url(row['song_id'])}
                   for row in db.execute('''SELECT p.song_id,p.item_id AS playlist_item_id,p.position,s.title,s.artist
                       FROM playlist_songs p JOIN songs s ON s.song_id=p.song_id WHERE p.playlist_id=? ORDER BY p.position''',
                       (playlist_id,)) if row['song_id'] in unavailable]
    def decorate(row):
        if row is None:
            return None
        return {**row, 'playlist_item_id': items.get(row['song_id']),
                'audio_url': f"/api/songs/{row['song_id']}/audio",
                'cover_url': f"/api/songs/{row['song_id']}/cover"}
    response.headers['Cache-Control'] = 'no-store'
    return {**state, **control, 'current': decorate(state['current']),
            'waiting': [decorate(row) for row in state['waiting']],
            'unavailable_song_ids': unavailable, 'unavailable_songs': missing, 'rotation': rotation,
            'sync_required': sync_required}


@app.get('/api/playback/queue')
async def get_playback_queue(response: Response):
    with data_lock:
        reconcile_missing_audio_locked()
        return playback_response(playback_manager.get_queue(default_playlist_id(), db_path=DB_PATH), response)


@app.post('/api/playback/sync')
async def sync_playback_queue(request: PlaybackSyncRequest, response: Response):
    with data_lock:
        playlist_id = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            state = sync_playback_membership(db, playlist_id, request.playback_mode)
        return playback_response(state, response)


@app.patch('/api/playback/queue/{playback_id}/position')
async def move_playback_queue_item(playback_id: int, request: PlaybackMoveRequest, response: Response):
    with data_lock:
        state = playback_manager.move_waiting(default_playlist_id(), playback_id, request.position,
                                              expected_created_at=request.created_at, expected_revision=request.expected_revision, db_path=DB_PATH)
        return playback_response(state, response)


class RotationPositionRequest(BaseModel):
    expected_revision: StrictInt = Field(ge=1, le=9223372036854775807)
    position: StrictInt = Field(ge=1, le=9223372036854775807)


@app.patch('/api/playback/rotation/{song_id}/position')
def move_rotation_song(song_id: str, request: RotationPositionRequest, response: Response):
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.move_rotation(db, pid, request.expected_revision, eligible, song_id, request.position)
        return playback_response(state, response)


class RotationLockRequest(BaseModel):
    expected_revision: StrictInt = Field(ge=1, le=9223372036854775807)
    is_locked: StrictBool


@app.patch('/api/playback/rotation/{song_id}/lock')
def lock_rotation_song(song_id: str, request: RotationLockRequest, response: Response):
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.lock_rotation(db, pid, request.expected_revision, eligible, song_id, request.is_locked)
        return playback_response(state, response)


@app.patch('/api/playback/queue/{playback_id}/lock')
async def lock_playback_queue_item(playback_id: int, request: PlaybackLockRequest, response: Response):
    with data_lock:
        state = playback_manager.set_locked(default_playlist_id(), playback_id, request.is_locked,
                                            expected_created_at=request.created_at, expected_revision=request.expected_revision, db_path=DB_PATH)
        return playback_response(state, response)


@app.post('/api/playback/start')
async def start_playback(request: PlaybackStartRequest, response: Response):
    with data_lock:
        playlist_id = default_playlist_id()
        eligible, _ = playback_availability(playlist_id)
        state = playback_manager.start_next(playlist_id, request.playback_mode,
            expected_playback_id=request.playback_id, expected_created_at=request.created_at,
            eligible_song_ids=eligible, db_path=DB_PATH)
        return playback_response(state, response)


@app.post('/api/playback/finish')
async def finish_playback(request: PlaybackFinishRequest, response: Response):
    with data_lock:
        playlist_id = default_playlist_id()
        eligible, _ = playback_availability(playlist_id)
        state = playback_manager.finish_playback(playlist_id, request.playback_id, request.status,
            next_mode=request.playback_mode, expected_created_at=request.created_at,
            eligible_song_ids=eligible, db_path=DB_PATH)
        return playback_response(state, response)


@app.post('/api/playback/advance')
async def advance_playback(request: PlaybackAdvanceRequest, response: Response):
    with data_lock:
        playlist_id = default_playlist_id()
        eligible, _ = playback_availability(playlist_id)
        state = playback_manager.advance_playback(playlist_id, request.playback_id, request.next_playback_id,
            status=request.status, next_mode=request.playback_mode, expected_created_at=request.created_at,
            next_created_at=request.next_created_at, eligible_song_ids=eligible, db_path=DB_PATH)
        return playback_response(state, response)


# 신규 재생 제어 API는 명시적인 상태 번호 및 현재곡 식별자를 사용한다.
class PlaybackSettingsRequest(BaseModel):
    expected_revision: StrictInt = Field(ge=0, le=9223372036854775807)
    selected_mode: Literal['A', 'B', 'C'] | None = None
    shuffle_enabled: StrictBool | None = None
    repeat_mode: Literal['none', 'all', 'one'] | None = None


class PlaybackControlRequest(BaseModel):
    expected_revision: StrictInt = Field(ge=1, le=9223372036854775807)
    # 재생 중이 아니면 두 값 모두 null을 명시한다.
    playback_id: StrictInt | None = Field(ge=1, le=9223372036854775807)
    created_at: str | None = Field(min_length=1, max_length=64)


class PlaybackSelectRequest(PlaybackControlRequest):
    song_id: str = Field(min_length=1, max_length=64)
    target_playback_id: StrictInt | None = Field(default=None, ge=1, le=9223372036854775807)
    target_created_at: str | None = Field(default=None, min_length=1, max_length=64)


class PlaybackNextRequest(PlaybackControlRequest):
    natural: StrictBool = False
    status: Literal['PLAYED', 'SKIPPED', 'ERROR'] | None = None
    next_playback_id: StrictInt | None = Field(default=None, ge=1, le=9223372036854775807)
    next_created_at: str | None = Field(default=None, min_length=1, max_length=64)


class PlaybackRemoveCurrentRequest(PlaybackControlRequest):
    playlist_item_id: StrictInt = Field(ge=1, le=9223372036854775807)
    song_id: str = Field(min_length=1, max_length=64)
    added_at: str = Field(min_length=1, max_length=64)


@app.get('/api/playback/settings')
def get_playback_settings(response: Response):
    with data_lock:
        reconcile_missing_audio_locked()
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH, immediate=False) as db:
            eligible, _ = playback_eligibility(db, pid)
            result = playback_state.view(db, pid, eligible)
    response.headers['Cache-Control'] = 'no-store'
    return result


@app.patch('/api/playback/settings')
def change_playback_settings(request: PlaybackSettingsRequest, response: Response):
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.configure(db, pid, request.expected_revision, eligible,
                selected_mode=request.selected_mode, shuffle_enabled=request.shuffle_enabled, repeat_mode=request.repeat_mode)
        return playback_response(state, response)


@app.post('/api/playback/select')
def select_playback_song(request: PlaybackSelectRequest, response: Response):
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.select(db, pid, request.expected_revision, eligible,
                song_id=request.song_id, playback_id=request.playback_id, created_at=request.created_at,
                target_playback_id=request.target_playback_id, target_created_at=request.target_created_at)
        return playback_response(state, response)


@app.post('/api/playback/previous')
def previous_playback_song(request: PlaybackControlRequest, response: Response):
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.previous(db, pid, request.expected_revision, eligible,
                playback_id=request.playback_id, created_at=request.created_at)
        return playback_response(state, response)


@app.post('/api/playback/next')
def next_playback_song(request: PlaybackNextRequest, response: Response):
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.advance(db, pid, request.expected_revision, eligible,
                playback_id=request.playback_id, created_at=request.created_at, natural=request.natural,
                status=request.status, expected_next_id=request.next_playback_id, expected_next_at=request.next_created_at)
        return playback_response(state, response)


@app.post('/api/playback/remove-current')
def remove_current_playback_song(request: PlaybackRemoveCurrentRequest, response: Response):
    # 현재곡의 수록 제외와 다음곡 전환을 한 트랜잭션으로 확정한다.
    # 기존 일반곡 삭제 API와 영구 음원 삭제 정책은 변경하지 않는다.
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            playback_state.require(db, pid, request.expected_revision)
            current = playback_state._check_current(db, pid, request.playback_id, request.created_at)
            member = db.execute('SELECT song_id,added_at FROM playlist_songs WHERE playlist_id=? AND item_id=?',
                                (pid, request.playlist_item_id)).fetchone()
            if (current is None or current['song_id'] != request.song_id or member is None
                    or member['song_id'] != request.song_id or member['added_at'] != request.added_at):
                raise playback_manager.PlaybackConflictError('현재 재생곡 또는 수록 항목이 변경되었습니다.')
            # 먼저 수록 관계만 제거해야 한 곡 반복이나 새 주기에서도 제거곡을 선택하지 않는다.
            playlist_manager.remove_song_in_transaction(db, pid, request.playlist_item_id)
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.advance(db, pid, request.expected_revision, eligible,
                playback_id=request.playback_id, created_at=request.created_at, natural=False, status='SKIPPED')
        return playback_response(state, response)


@app.post('/api/playback/restart')
def restart_playback_cycle(request: PlaybackControlRequest, response: Response):
    with data_lock:
        pid = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            eligible, _ = playback_eligibility(db, pid)
            state = playback_state.restart(db, pid, request.expected_revision, eligible,
                playback_id=request.playback_id, created_at=request.created_at)
        return playback_response(state, response)


@app.get('/api/playback/history')
async def get_playback_history(response: Response):
    with data_lock:
        reconcile_missing_audio_locked()
        playlist_id = default_playlist_id()
        history = playback_manager.get_history(playlist_id, db_path=DB_PATH)
    response.headers['Cache-Control'] = 'no-store'
    return {'playlist_id': playlist_id, 'total': len(history), 'history': history}


# 개발 08-02: 원래 스냅샷 규격과 현재곡 분석 고정 정책을 그대로 유지한다.
# 호출자는 data_lock을 획득한 상태여야 한다.
def playback_snapshot_locked(playlist_id, response):
    state = playback_response(playback_manager.get_queue(playlist_id, db_path=DB_PATH), response)
    songs = [{**song_with_cover(song), 'audio_url': f"/api/songs/{song['id']}/audio",
              'audio_available': playable(song)} for song in load_songs()['songs']]
    playlist = playlist_with_covers(playlist_manager.get_playlist(playlist_id, db_path=DB_PATH))
    history = playback_manager.get_history(playlist_id, db_path=DB_PATH)
    pending = pending_auto_requests()
    current_song = next((song for song in songs if state['current'] and song['id'] == state['current']['song_id']), None)
    if current_song:
        with database_manager.transaction(DB_PATH, immediate=False) as db:
            pin = current_analysis_pin(db, playlist_id, state['current'])
        if pin:
            current_song = {**{k: v for k, v in current_song.items() if k not in ('analysis', 'highlight', 'playback_modes', 'playback_durations')}, **pin['fields']}
    return {'schema_version': 1, 'playlist': playlist, 'queue': state, 'history': history,
            'current_playback_song': current_song,
            'songs': songs, 'pending_requests': pending,
            'order_policy': {'recent_group_size': DEFAULT_POLICY.recent_group_size,
                             'energy_threshold': DEFAULT_POLICY.energy_threshold,
                             'bpm_threshold': DEFAULT_POLICY.bpm_threshold}}


@app.get('/api/playback/snapshot')
async def get_playback_snapshot(response: Response):
    # 독립 재생용 데이터의 기반 규격. 이 응답 자체가 오프라인 음원 배포를 의미하지는 않음
    with data_lock:
        reconcile_missing_audio_locked()
        return playback_snapshot_locked(default_playlist_id(), response)


def playback_overview_locked(playlist_id, response):
    # 한 번의 응답에서 동일 시점의 재생 상태와 보관함을 제공한다.
    snapshot = playback_snapshot_locked(playlist_id, response)
    available = available_playlist_songs_locked(playlist_id, raw_songs=snapshot['songs'],
                                               playlist=snapshot['playlist'], pending=snapshot['pending_requests'])
    response.headers['Cache-Control'] = 'no-store'
    return {'snapshot': snapshot, 'available': available}


@app.get('/api/playback/overview')
async def get_playback_overview(response: Response):
    with data_lock:
        reconcile_missing_audio_locked()
        return playback_overview_locked(default_playlist_id(), response)


@app.post('/api/playback/bootstrap')
async def bootstrap_playback(response: Response):
    # 기존 초기 진입의 재생목록 동기화를 서버에서 먼저 실행해 중복 스냅샷 전송을 제거한다.
    # 관리 미활성화 상태에서는 기존 설정 활성화 절차를 그대로 사용한다.
    with data_lock:
        reconcile_missing_audio_locked()
        playlist_id = default_playlist_id()
        with database_manager.transaction(DB_PATH) as db:
            if playback_state.load(db, playlist_id) is None:
                response.headers['Cache-Control'] = 'no-store'
                return {'managed': False}
            sync_playback_membership(db, playlist_id)
        return {'managed': True, **playback_overview_locked(playlist_id, response)}


# ============================================================
# 등록 음원 조회 공통 함수
# ============================================================

def find_registered_song(song_id: str):
    # 호출부에서 data_lock을 획득한 상태로 실행해야 함
    validate_delete_id(song_id, "song_")
    songs_data = load_songs()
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
        reconcile_missing_audio_locked()
        data = load_songs()

    # 삭제 또는 등록 이후 항상 최신 목록을 조회하도록 캐시 방지
    response.headers["Cache-Control"] = "no-store"
    return {
        "version": data["version"],
        "total": len(data["songs"]),
        "songs": [song_with_cover(song) for song in data["songs"]]
    }


@app.get("/api/songs/{song_id}")
async def get_song(song_id: str, response: Response):
    # 자동 분석 결과와 현재 검수 상태를 포함한 기존 곡 정보 반환
    with data_lock:
        reconcile_missing_audio_locked()
        song = find_registered_song(song_id)

    response.headers["Cache-Control"] = "no-store"
    return {"song": song_with_cover(song)}


# ============================================================
# 등록 음원 재생 API
# ============================================================

class SongMetadataPatch(BaseModel):
    title: StrictStr | None = Field(default=None, min_length=1, max_length=200)
    artist: StrictStr | None = Field(default=None, max_length=200)

    class Config:
        extra = "forbid"


@app.patch('/api/songs/{song_id}')
def edit_registered_song(song_id: str, request: SongMetadataPatch, response: Response):
    # 파일명, 기존 신청 기록, 분석 및 수록 정보를 변경하지 않는다.
    changes = request.model_dump(exclude_unset=True) if hasattr(request, "model_dump") else request.dict(exclude_unset=True)
    if not changes or any(value is None for value in changes.values()):
        raise HTTPException(status_code=400, detail='수정할 곡명 또는 가수명을 입력하세요.')
    changes = {key: value.strip() for key, value in changes.items()}
    if 'title' in changes and not changes['title']:
        raise HTTPException(status_code=400, detail='곡명은 비워 둘 수 없습니다.')
    if any(any(ord(char) < 32 for char in value) for value in changes.values()):
        raise HTTPException(status_code=400, detail='제어 문자는 입력할 수 없습니다.')
    with data_lock:
        find_registered_song(song_id)
        with database_manager.transaction(DB_PATH) as db:
            db.execute('UPDATE songs SET ' + ','.join(key+'=?' for key in changes) + ' WHERE song_id=?',
                       (*changes.values(), song_id))
        song = find_registered_song(song_id)
    response.headers['Cache-Control'] = 'no-store'
    return {'song': song_with_cover(song)}


@app.get('/api/songs/{song_id}/audio-diagnosis')
def diagnose_registered_audio(song_id: str, response: Response):
    # 접두어가 같아도 같은 음원이라고 판정하지 않는다. 후보의 이름만 반환한다.
    with data_lock:
        song = find_registered_song(song_id)
        try:
            get_playable_audio_path(song)
            status = 'present'
        except HTTPException as exc:
            status = 'missing' if exc.status_code == 404 else 'unsafe'
        candidates = []
        if AUDIO_DIR.is_dir() and not AUDIO_DIR.is_symlink():
            candidates = sorted(path.name for path in AUDIO_DIR.iterdir()
                                if path.name.startswith(song_id+'_') and path.suffix.lower() == '.mp3'
                                and path.is_file() and not path.is_symlink())
        result = {'song_id': song_id, 'expected_filename': song['audio']['filename'], 'status': status,
                  'candidate_filenames': candidates, 'candidate_identity_verified': False,
                  'audio_available': playable(song)}
    response.headers['Cache-Control'] = 'no-store'
    return result


@app.post('/api/songs/{song_id}/recover')
def recover_registered_audio(song_id: str, response: Response):
    # 사용자가 원래 파일을 복원한 후 수록된 목록만 동기화한다. 보관곡은 수록하지 않는다.
    with data_lock:
        song = find_registered_song(song_id)
        get_playable_audio_path(song)
        if not song['analysis']['analyzed']:
            raise HTTPException(status_code=409, detail='분석 데이터가 없어 재생할 수 없습니다.')
        with database_manager.transaction(DB_PATH) as db:
            pids = [r[0] for r in db.execute('SELECT playlist_id FROM playlist_songs WHERE song_id=?', (song_id,))]
            for pid in pids:
                sync_playback_membership(db, pid)
    response.headers['Cache-Control'] = 'no-store'
    return {'song_id': song_id, 'audio_available': True, 'synced_playlist_ids': pids}


def _job_key(song_id):
    return (str(Path(DB_PATH).resolve()), song_id)


def reanalysis_active(song_id):
    return reanalysis_jobs.get(_job_key(song_id), {}).get('status') in ('queued', 'running')


def _file_digest(path):
    # 원본 파일 내용이 분석 도중 달라졌는지 확인한다.
    digest = hashlib.sha256()
    with path.open('rb') as file:
        for chunk in iter(lambda: file.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def current_analysis_pin(db, pid, current):
    state = playback_state.load(db, pid)
    pin = state['settings'].get('_current_analysis_pin') if state else None
    if pin is None:
        pin = legacy_analysis_pins.get((str(Path(DB_PATH).resolve()), pid))
    if pin and (pin['playback_id'], pin['created_at']) == (current['playback_id'], current['created_at']):
        return pin
    return None


def _pin_current_analysis(db, song):
    # 진행 중인 재생 세션의 분석 구간을 최초 변경 직전 값으로 고정한다.
    legacy = []
    for row in db.execute("SELECT * FROM playback_items WHERE song_id=? AND status='PLAYING' AND playlist_id IS NOT NULL", (song['id'],)):
        pid = row['playlist_id']
        if current_analysis_pin(db, pid, row):
            continue
        pin = {'playback_id': row['playback_id'], 'created_at': row['created_at'],
               'fields': {key: song[key] for key in ('analysis', 'highlight', 'playback_modes', 'playback_durations') if key in song}}
        state = playback_state.load(db, pid)
        if state is None:
            legacy.append((pid, pin))
        else:
            state['settings']['_current_analysis_pin'] = pin
            db.execute('UPDATE playback_state SET settings_json=? WHERE playlist_id=?',
                       (json.dumps(state['settings'], ensure_ascii=False, allow_nan=False), pid))
    return legacy


def run_song_reanalysis(song_id, job_id, key):
    # 신규 신청과 같은 GPU 잠금을 사용하며 데이터 잠금은 오래 점유하지 않는다.
    try:
        with analysis_lock:
            with data_lock:
                job = reanalysis_jobs[key]
                if job['job_id'] != job_id:
                    return
                job.update(status='running', started_at=playback_manager._now())
                original = find_registered_song(song_id)
                path = get_playable_audio_path(original)
                digest = _file_digest(path)
            result = analyze_integrated(path)
            fields = analysis_fields(result)
            with data_lock:
                latest = find_registered_song(song_id)
                if get_playable_audio_path(latest) != path or _file_digest(path) != digest:
                    raise ValueError('분석 중 원본 음원이 변경되었습니다.')
                with database_manager.transaction(DB_PATH) as db:
                    legacy = _pin_current_analysis(db, latest)
                    data_repository.update_analysis(db, {**latest, **fields})
                for pid, pin in legacy:
                    legacy_analysis_pins[(key[0], pid)] = pin
                job.update(status='succeeded', finished_at=playback_manager._now(), error=None)
    except Exception as exc:
        # 실패는 별도 작업 상태로만 기록한다. 이전 분석 행과 음원은 그대로 유지한다.
        with data_lock:
            job = reanalysis_jobs.get(key)
            if job and job['job_id'] == job_id:
                job.update(status='failed', finished_at=playback_manager._now(),
                           error='재분석 실패: 원본 파일 및 분석 환경을 확인하세요.', error_type=type(exc).__name__)


@app.post('/api/songs/{song_id}/reanalyze', status_code=202)
def reanalyze_registered_song(song_id: str, background_tasks: BackgroundTasks, response: Response):
    with data_lock:
        song = find_registered_song(song_id)
        get_playable_audio_path(song)
        if reanalysis_active(song_id):
            raise HTTPException(status_code=409, detail='이미 재분석 대기 또는 진행 중입니다.')
        key = _job_key(song_id)
        job = {'job_id': uuid.uuid4().hex, 'song_id': song_id, 'status': 'queued',
               'requested_at': playback_manager._now(), 'started_at': None, 'finished_at': None, 'error': None}
        reanalysis_jobs[key] = job
        background_tasks.add_task(run_song_reanalysis, song_id, job['job_id'], key)
        result = dict(job)
    response.headers['Cache-Control'] = 'no-store'
    return result


@app.get('/api/songs/{song_id}/reanalyze')
def get_reanalysis_status(song_id: str, response: Response):
    with data_lock:
        find_registered_song(song_id)
        result = dict(reanalysis_jobs.get(_job_key(song_id), {'song_id': song_id, 'status': 'idle', 'job_id': None}))
    response.headers['Cache-Control'] = 'no-store'
    return result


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


# ============================================================
# 커버 이미지 관리 및 조회 API
# ============================================================

def song_with_cover(song):
    return {**song, "cover_url": cover_manager.cover_url(song["id"])}


def playlist_with_covers(playlist):
    return {**playlist, "items": [
        {**item, "cover_url": cover_manager.cover_url(item["song_id"])}
        for item in playlist["items"]
    ]}


def ensure_registered_cover(song):
    # 음원 등록은 이미 확정되었으므로 이미지 오류가 등록 실패로 전파되지 않음
    try:
        song_id, source_url = song["id"], song["source_url"]
        path = cover_manager.cover_path(PROJECT_DIR, song_id)
        if cover_manager.read_cover(path) is not None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".cover_", dir=path.parent) as work:
            prepared = cover_manager.prepare_cover(source_url, work)
            with data_lock:
                # 다운로드 중 영구 삭제된 곡의 커버가 다시 생성되는 것을 방지함
                with database_manager.transaction(DB_PATH, immediate=False) as db:
                    current = db.execute("SELECT source_url FROM songs WHERE song_id = ?", (song_id,)).fetchone()
                if current is not None and current[0] == source_url:
                    path = cover_manager.cover_path(PROJECT_DIR, song_id)
                    if cover_manager.read_cover(path) is None:
                        os.replace(prepared, path)
    except Exception as error:
        cover_manager.LOGGER.warning("커버 확보 실패 (%s): %s", song.get("id"), type(error).__name__)


@app.get("/api/songs/{song_id}/cover", response_class=Response, responses={
    200: {"content": {"image/jpeg": {}, "image/svg+xml": {}}, "description": "커버 이미지 또는 기본 이미지"},
    404: {"description": "등록 음원 없음"}
})
async def get_song_cover(song_id: str):
    # 이미지 누락 시에는 등록 음원에 한해 기본 이미지를 반환함
    with data_lock:
        validate_delete_id(song_id, "song_")
        with database_manager.transaction(DB_PATH, immediate=False) as db:
            if db.execute("SELECT 1 FROM songs WHERE song_id = ?", (song_id,)).fetchone() is None:
                raise HTTPException(status_code=404, detail="해당 등록 음원을 찾을 수 없습니다.")
        try:
            data = cover_manager.read_cover(cover_manager.cover_path(PROJECT_DIR, song_id))
        except (cover_manager.CoverError, OSError, RuntimeError):
            data = None
    return Response(content=data if data is not None else cover_manager.DEFAULT_COVER,
                    media_type="image/jpeg" if data is not None else "image/svg+xml",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


# ============================================================
# 조회 전용 음악 검색 및 영상 메타데이터
# ============================================================

class MusicMetadataRequest(BaseModel):
    source_url: str = Field(min_length=1, max_length=2048)


@app.get('/api/music/search')
def search_music(response: Response, q: str = Query(default='', max_length=200),
                 title: str = Query(default='', max_length=200),
                 artist: str = Query(default='', max_length=200),
                 limit: int = Query(default=10, ge=1, le=25)):
    query = ' '.join(part.strip() for part in (q, title, artist) if part.strip())
    if not query or len(query) > 400:
        raise HTTPException(400, '곡명 또는 가수명을 입력해 주세요. 최대 검색 길이는 400자입니다.')
    response.headers['Cache-Control'] = 'no-store'
    try:
        return music_metadata.search_music(query, limit)
    except music_metadata.MusicLookupError as error:
        raise HTTPException(error.status, str(error)) from None


saved_lists = saved_playlists.install(app, sys.modules[__name__])
my_playlists.install(app, sys.modules[__name__])


@app.post('/api/music/playlist-preview')
def preview_music_playlist(request: MusicMetadataRequest, response: Response):
    # 동기 라우터에서 목록만 조회한다. 재생 잠금이나 신청 및 등록 경로를 사용하지 않는다.
    response.headers['Cache-Control'] = 'no-store'
    try:
        return saved_lists.preview(playlist_preview.preview(request.source_url))
    except music_metadata.MusicLookupError as error:
        raise HTTPException(error.status, str(error)) from None


@app.post('/api/music/metadata')
def lookup_music_metadata(request: MusicMetadataRequest, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return music_metadata.lookup_metadata(request.source_url)
    except music_metadata.MusicLookupError as error:
        raise HTTPException(error.status, str(error)) from None


# ============================================================
# 동일 출처의 정적 프론트엔드 제공 (전체 프로젝트 공개 금지)
# ============================================================

@app.get('/player', include_in_schema=False)
def redirect_player():
    return RedirectResponse('/player/', status_code=307)


@app.get('/player/', include_in_schema=False)
def player_index():
    return frontend_files.serve_file(PROJECT_DIR, ('frontend', 'ui_preview'), 'index.html')


@app.get('/player/fonts/{font_name:path}', include_in_schema=False)
@app.get('/fonts/{font_name:path}', include_in_schema=False)
def player_font(font_name: str):
    return frontend_files.serve_file(PROJECT_DIR, ('fonts',), font_name, font=True)


@app.get('/player/{asset_path:path}', include_in_schema=False)
def player_asset(asset_path: str):
    return frontend_files.serve_file(PROJECT_DIR, ('frontend', 'ui_preview'), asset_path)
