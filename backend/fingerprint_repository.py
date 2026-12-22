"""버전 5는 기존 외부 캐시, 버전 6은 통합 지문 테이블을 사용한다."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from backend.audio_fingerprint import ALGORITHM, Fingerprint, FingerprintError

CACHE_ID = 0x43504637
CACHE_VERSION = 1


def catalog(db_path: Path):
    # WAL에 남은 최신 커밋도 볼 수 있게 일반 읽기 전용 연결을 사용한다.
    source = db_path.resolve(strict=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] not in (5, 6):
            raise FingerprintError("스키마 버전 5와 6을 지원합니다. DB는 변경하지 않았습니다.")
        return [dict(s) for s in db.execute("""
            SELECT s.song_id, s.title, s.artist, s.audio_filename, s.source_url,
                   COALESCE(a.analyzed, 0) AS analyzed
            FROM songs s LEFT JOIN audio_analysis a ON a.song_id=s.song_id
            ORDER BY s.song_id""")]


def directory(db_path: Path) -> Path:
    root = db_path.resolve(strict=True).parent
    if root.name.lower() == "data":
        return root.parent.parent / (root.parent.name + "_fingerprints_07A")
    return root / (db_path.name + "_fingerprints_07A")


def cache_file(db_path: Path) -> Path:
    folder = directory(db_path)
    path = folder / "chromaprint.sqlite3"
    if folder.is_symlink() or folder.resolve() != folder or path.is_symlink():
        raise FingerprintError("캐시 경로의 링크는 허용하지 않습니다.")
    if path.exists() and (path.samefile(db_path) or path.stat().st_nlink != 1):
        raise FingerprintError("다른 파일과 연결된 캐시 경로입니다.")
    return path


@contextmanager
def cache(db_path: Path, *, write=False):
    source = db_path.resolve(strict=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as check:
        version = check.execute("PRAGMA user_version").fetchone()[0]
    if version == 6:
        # 검사 명령에서만 지문을 갱신한다. 기존 외부 캐시는 그대로 둔다.
        from backend.database_manager import V6_EXTENSIONS
        with closing(sqlite3.connect(source.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            definition = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='audio_fingerprints'").fetchone()
            if db.execute("PRAGMA user_version").fetchone()[0] != 6 or not definition or definition[0] != V6_EXTENSIONS[0]:
                raise FingerprintError("버전 6 통합 지문 테이블 확인 필요")
            yield db
        return
    if version != 5:
        raise FingerprintError("지문 저장소가 지원하지 않는 버전입니다.")
    path = cache_file(db_path)
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        raise FingerprintError("먼저 scan 명령으로 기존 음원 지문을 생성하세요.")
    fresh = not path.exists()
    if fresh:
        path.touch(exist_ok=False)
    uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        if fresh:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(f"PRAGMA application_id={CACHE_ID}")
                db.execute(f"PRAGMA user_version={CACHE_VERSION}")
                db.execute("""CREATE TABLE audio_fingerprints (
                    song_id TEXT PRIMARY KEY NOT NULL, algorithm TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL CHECK(length(file_sha256)=64),
                    file_size INTEGER NOT NULL CHECK(file_size>0), file_mtime_ns INTEGER NOT NULL,
                    duration REAL NOT NULL CHECK(duration>0),
                    fingerprint BLOB NOT NULL CHECK(length(fingerprint)>0 AND length(fingerprint)%4=0)
                )""")
        if (db.execute("PRAGMA application_id").fetchone()[0] != CACHE_ID
                or db.execute("PRAGMA user_version").fetchone()[0] != CACHE_VERSION):
            raise FingerprintError("다른 종류의 캐시입니다. 기존 파일을 보존하고 중단했습니다.")
        yield db


def store(db, song_id, fp, signature):
    # 중간에 검사가 중단돼도 완료된 곡은 다음 실행에서 재사용한다.
    with db:
        updated = ", imported_at=CURRENT_TIMESTAMP" if db.execute("PRAGMA user_version").fetchone()[0] == 6 else ""
        db.execute("""INSERT INTO audio_fingerprints
                   (song_id,algorithm,file_sha256,file_size,file_mtime_ns,duration,fingerprint)
                   VALUES (?,?,?,?,?,?,?) ON CONFLICT(song_id) DO UPDATE SET
                   algorithm=excluded.algorithm, file_sha256=excluded.file_sha256,
                   file_size=excluded.file_size, file_mtime_ns=excluded.file_mtime_ns,
                   duration=excluded.duration, fingerprint=excluded.fingerprint""" + updated,
                   (song_id, fp.algorithm, fp.sha256, *signature, fp.duration, fp.raw))


def load(db, song_id):
    row = db.execute("SELECT * FROM audio_fingerprints WHERE song_id=?", (song_id,)).fetchone()
    if row is None or row["algorithm"] != ALGORITHM:
        return None
    fp = Fingerprint(row["file_sha256"], row["duration"], row["fingerprint"], row["algorithm"])
    return fp, (row["file_size"], row["file_mtime_ns"])


def youtube_video_id(url: str | None) -> str | None:
    # 기존 유튜브 주소 허용 정책의 개별 영상 형식을 식별한다.
    if not isinstance(url, str) or any(ord(char) <= 32 for char in url):
        return None
    try:
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or p.username is not None or p.password is not None or p.port is not None:
            return None
        if p.hostname in {"youtube.com", "www.youtube.com", "music.youtube.com", "m.youtube.com"}:
            if p.path == "/watch":
                ids = parse_qs(p.query, keep_blank_values=True).get("v", [])
                video = ids[0] if len(ids) == 1 else ""
            elif p.path.startswith("/shorts/"):
                video = p.path.removeprefix("/shorts/").rstrip("/")
            else:
                return None
        elif p.hostname == "youtu.be":
            video = p.path.strip("/")
        else:
            return None
    except ValueError:
        return None
    return video if re.fullmatch(r"[A-Za-z0-9_-]{11}", video) else None


def sources(songs):
    # 항상 현재 보관곡에서 다시 구성하여 삭제된 곡이나 충돌하는 ID를 재사용하지 않는다.
    result = {}
    for song in songs:
        vid = youtube_video_id(song["source_url"])
        if vid:
            result.setdefault(vid, []).append(song["song_id"])
    return result
