# 파일명: migrate_audio_v150.py
# 기능: 기존 등록 음원을 단일 저장소로 이전하고 원본 폴더는 프로젝트 외부에 보관
import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def ensure_safe(path):
    # 심볼릭 링크 및 Windows 정션을 따라가지 않음
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError(f"링크 경로는 이전하지 않습니다: {path}")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_data(root, name, key):
    path = root / "data" / name
    ensure_safe(path)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get(key), list):
        raise ValueError(f"JSON 형식 오류: {name}")
    return data[key]


def valid_id(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r"[0-9]{4,}", value):
        raise ValueError(f"ID 형식 오류: {value}")
    return int(value[len(prefix):])


def make_plan(root):
    audio = root / "audio"
    original = audio / "original"
    analyzed = audio / "analyzed"
    for path in (root / "data", audio, original, analyzed):
        ensure_safe(path)
        if not path.is_dir():
            raise ValueError(f"기존 폴더가 없습니다: {path}")
    songs = load_data(root, "songs.json", "songs")
    requests = load_data(root, "requests.json", "requests")
    playlists = load_data(root, "playlists.json", "playlists")
    counter_path = root / "data" / "id_counters.json"
    ensure_safe(counter_path)
    counters = json.loads(counter_path.read_text(encoding="utf-8-sig"))
    if not isinstance(counters, dict) or counters.get("version") != 1:
        raise ValueError("ID 카운터 형식 오류")
    for key in ("last_request_id", "last_song_id", "last_playlist_id"):
        if type(counters.get(key)) is not int or counters[key] < 0:
            raise ValueError(f"ID 카운터 오류: {key}")

    moves = []
    registered = {}
    filenames = set()
    root_names = {p.name.casefold() for p in audio.iterdir()}
    for song in songs:
        sid = song.get("id")
        if valid_id(sid, "song_") > counters["last_song_id"] or sid in registered:
            raise ValueError(f"곡 ID 중복 또는 카운터 오류: {sid}")
        filename = song.get("audio", {}).get("filename")
        if (not isinstance(filename, str) or not filename.startswith(sid + "_")
                or not filename.lower().endswith(".mp3") or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)):
            raise ValueError(f"잘못된 음원 파일명: {filename}")
        if filename.casefold() in filenames or filename.casefold() in root_names:
            raise ValueError(f"파일명 충돌: {filename}")
        filenames.add(filename.casefold())
        source = analyzed / filename
        ensure_safe(source)
        if not source.is_file():
            raise ValueError(f"등록된 음원이 없습니다: {source}")
        digest = sha256(source)
        registered[sid] = (filename, digest)
        moves.append((source, audio / filename, digest))

    request_ids = set()
    linked = {}
    for request in requests:
        rid = request.get("request_id")
        if valid_id(rid, "request_") > counters["last_request_id"] or rid in request_ids:
            raise ValueError(f"요청 ID 중복 또는 카운터 오류: {rid}")
        request_ids.add(rid)
        status = request.get("status")
        sid = request.get("song_id")
        if status == "registered":
            if sid not in registered:
                raise ValueError(f"등록 요청의 곡 연결 오류: {rid}")
            linked[rid + ".mp3"] = sid
        elif status not in ("received", "waiting_audio") or sid is not None or request.get("reserved_song_id") is not None:
            raise ValueError(f"이전할 수 없는 요청 상태: {rid} / {status}")
    for playlist in playlists:
        ids = playlist.get("song_ids")
        if not isinstance(ids, list) or any(sid not in registered for sid in ids):
            raise ValueError("플레이리스트의 곡 참조 오류")

    originals = []
    for path in sorted(original.iterdir()):
        ensure_safe(path)
        if not path.is_file():
            raise ValueError(f"예상하지 못한 원본 폴더 항목: {path}")
        if path.suffix.lower() != ".mp3":
            originals.append((path, [], "기타 파일 보존"))
            continue
        digest = sha256(path)
        matches = [sid for sid, (_, registered_hash) in registered.items() if registered_hash == digest]
        if path.name in linked and linked[path.name] not in matches:
            raise ValueError(f"등록 요청과 원본 파일의 해시 불일치: {path.name}")
        if path.name in linked:
            label = "연결된 등록곡과 동일"
        elif matches:
            label = "등록곡과 동일한 데이터"
        else:
            label = "미등록 또는 별도 음원"
        originals.append((path, matches, label))

    # 분석 폴더의 미참조 파일도 삭제하지 않고 보관
    for path in analyzed.iterdir():
        ensure_safe(path)
        if not path.is_file():
            raise ValueError(f"예상하지 못한 분석 폴더 항목: {path}")
    return moves, originals, original, analyzed


def migrate(root, apply=False):
    moves, originals, original, analyzed = make_plan(root)
    print(f"등록 음원 이전 대상: {len(moves)}개")
    for source, destination, _ in moves:
        print(f"  {source.relative_to(root)} -> {destination.relative_to(root)}")
    print(f"원본 폴더 보관 대상: {len(originals)}개")
    for path, matches, label in originals:
        print(f"  {path.name} | {label} | {', '.join(matches) or '-'}")
    print("JSON 및 ID 카운터: 변경 없음")
    if not apply:
        print("미리보기 완료: 파일 변경 없음")
        return

    # 프로젝트 외부에 고유 폴더 생성, 기존 파일 덮어쓰기 없음
    archive = Path(tempfile.mkdtemp(prefix=f"{root.name}_audio_legacy_v150_", dir=root.parent))
    completed = []
    try:
        # 동일 디스크 내 이동이며 해시를 다시 확인
        for source, destination, digest in moves:
            if destination.exists() or destination.is_symlink():
                raise FileExistsError(destination)
            source.rename(destination)
            completed.append((source, destination))
            if sha256(destination) != digest:
                raise ValueError(f"이전 후 해시 불일치: {destination}")
        for source in (original, analyzed):
            destination = archive / source.name
            source.rename(destination)
            completed.append((source, destination))
    except Exception as error:
        failures = []
        for source, destination in reversed(completed):
            try:
                if source.exists() or source.is_symlink():
                    raise FileExistsError(source)
                destination.rename(source)
            except Exception as rollback_error:
                failures.append(f"{destination}: {rollback_error}")
        if not failures:
            archive.rmdir()
            raise RuntimeError(f"이전 실패, 완료된 이동 복구: {error}") from error
        raise RuntimeError(f"이전 실패 및 일부 복구 실패: {error}; {failures}; 보관 경로: {archive}") from error
    print(f"기존 폴더 보관 위치: {archive}")
    print(f"등록 음원 이전 및 해시 검증: {len(moves)}개 성공")
    print("Migration: OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="단일 음원 저장 구조 이전")
    parser.add_argument("--apply", action="store_true", help="미리보기 대신 실제 이동 수행")
    args = parser.parse_args()
    try:
        migrate(PROJECT_DIR, args.apply)
    except Exception as error:
        raise SystemExit(f"Migration: FAILED - {error}")
