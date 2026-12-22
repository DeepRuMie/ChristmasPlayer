"""기존 음원 지문 생성 및 중복 후보 보고서. 등록곡은 삭제하거나 병합하지 않는다."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import re
import sys
from dataclasses import asdict
from datetime import datetime
from itertools import combinations
from pathlib import Path

import sqlite3
from backend import fingerprint_repository as repository
from backend.audio_fingerprint import (
    ALGORITHM, Fingerprint, FingerprintError, check_tools, compare, extract, file_sha256, file_signature,
)

ROOT = Path(__file__).resolve().parent.parent


def registered_path(audio_dir: Path, song: dict) -> Path:
    filename = song["audio_filename"]
    if (not isinstance(filename, str) or not filename.lower().endswith(".mp3")
            or not filename.startswith(song["song_id"] + "_")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)):
        raise FingerprintError("등록 음원 파일명이 올바르지 않습니다.")
    path = audio_dir / filename
    if audio_dir.is_symlink() or path.is_symlink() or path.resolve().parent != audio_dir.resolve():
        raise FingerprintError("등록 음원 경로가 올바르지 않습니다.")
    return path


def scan_library(db_path: Path, audio_dir: Path, *, tools=None, progress=print):
    tools = tools or check_tools()
    songs = repository.catalog(db_path)
    conflicts = [{"video_id": vid, "song_ids": ids}
                 for vid, ids in repository.sources(songs).items() if len(ids) > 1]
    with repository.cache(db_path, write=True) as db:
        cached = {song["song_id"]: repository.load(db, song["song_id"]) for song in songs}
        # 버전 6은 외래 키로 관리하므로 스캔 도중 삭제하지 않는다.
        if db.execute("PRAGMA user_version").fetchone()[0] == repository.CACHE_VERSION:
            removed = {r[0] for r in db.execute("SELECT song_id FROM audio_fingerprints")} - cached.keys()
            with db:
                db.executemany("DELETE FROM audio_fingerprints WHERE song_id=?", [(sid,) for sid in removed])

    results: list[tuple[dict, Fingerprint]] = []
    report = {"algorithm": ALGORITHM, "total_songs": len(songs), "generated": 0, "cached": 0,
              "failed": [], "source_conflicts": conflicts, "matches": [], "compared_pairs": 0}
    for index, song in enumerate(songs, start=1):
        sid = song["song_id"]
        try:
            path = registered_path(audio_dir, song)
            signature = file_signature(path)
            prior = cached[sid]
            if prior is not None and prior[1] == signature and file_sha256(path) == prior[0].sha256:
                fingerprint = prior[0]
                if file_signature(path) != signature:
                    raise FingerprintError("검사 중 음원 파일이 변경되었습니다.")
                origin = "cached"
            else:
                fingerprint = extract(path, tools=tools)
                if file_signature(path) != signature:
                    raise FingerprintError("검사 중 음원 파일이 변경되었습니다.")
                with repository.cache(db_path, write=True) as db:
                    repository.store(db, sid, fingerprint, signature)
                origin = "generated"
            results.append((song, fingerprint))
            report[origin] += 1
            progress(f"[{index}/{len(songs)}] {sid} {song['title']} - {'기존 지문 사용' if origin == 'cached' else '지문 생성 완료'}")
        except (OSError, FingerprintError, ValueError) as error:
            report["failed"].append({"song_id": sid, "title": song["title"], "error": str(error)})
            progress(f"[{index}/{len(songs)}] {sid} 실패: {error}")

    if songs != repository.catalog(db_path):
        raise FingerprintError("검사 중 보관곡이 바뀌었습니다. scan을 다시 실행하세요.")
    report["insufficient_pairs"] = 0
    # 길이가 전혀 다른 후보는 비교 모듈에서 즉시 제외된다.
    for (song_a, fp_a), (song_b, fp_b) in combinations(results, 2):
        if (fp_a.sha256 != fp_b.sha256
                and abs(fp_a.duration - fp_b.duration) > max(15, 0.12 * max(fp_a.duration, fp_b.duration))):
            continue
        comparison = compare(fp_a, fp_b)
        report["compared_pairs"] += 1
        if comparison.classification == "insufficient":
            report["insufficient_pairs"] += 1
        if comparison.classification in ("identical_file", "strong_candidate", "review_candidate"):
            report["matches"].append({
                "song_a": {key: song_a[key] for key in ("song_id", "title", "artist")},
                "song_b": {key: song_b[key] for key in ("song_id", "title", "artist")},
                **asdict(comparison),
            })
    report["matches"].sort(key=lambda item: (-float(item["score"] or 0), item["song_a"]["song_id"], item["song_b"]["song_id"]))
    report["generated_at"] = datetime.now().isoformat(timespec="seconds")
    return report


def match_library(new_file: Path, db_path: Path, audio_dir: Path, *, tools=None) -> dict:
    """신규 음원 한 곡을 기존에 저장된 지문과 비교한다. DB와 음원은 수정하지 않는다."""
    tools = tools or check_tools()
    if not Path(db_path).is_file():
        raise FileNotFoundError("기존 크리스마스 플레이어 DB를 찾을 수 없습니다.")
    query = extract(new_file, tools=tools)
    songs = repository.catalog(db_path)
    with repository.cache(db_path) as db:
        records = [(song, repository.load(db, song["song_id"])) for song in songs]
    matches = []
    skipped = []
    compared = 0
    for song, record in records:
        sid = song["song_id"]
        try:
            if record is None:
                raise FingerprintError("저장된 지문이 없습니다.")
            existing, signature = record
            path = registered_path(audio_dir, song)
            if file_signature(path) != signature:
                raise FingerprintError("지문 생성 후 파일이 변경되었습니다.")
            if file_sha256(path) != existing.sha256 or file_signature(path) != signature:
                raise FingerprintError("저장된 지문과 실제 파일이 일치하지 않습니다.")
            if existing.sha256 != query.sha256 and abs(existing.duration - query.duration) > max(15, 0.12 * max(existing.duration, query.duration)):
                continue
            result = compare(query, existing)
            compared += 1
            if result.classification in ("identical_file", "strong_candidate", "review_candidate"):
                matches.append({"song_id": sid, "title": song["title"], "artist": song["artist"],
                                "analyzed": bool(song["analyzed"]), **asdict(result)})
            elif result.classification == "insufficient":
                skipped.append({"song_id": sid, "error": "지문 정보 부족"})
        except (FingerprintError, OSError, ValueError) as error:
            skipped.append({"song_id": sid, "error": str(error)})
    matches.sort(key=lambda item: (-float(item["score"] or 0), item["song_id"]))
    if songs != repository.catalog(db_path):
        raise FingerprintError("비교 중 보관곡이 바뀌었습니다. 다시 실행하세요.")
    exact = [m for m in matches if m["classification"] == "identical_file"]
    decision = "no_match"
    if len(exact) == 1 and exact[0]["analyzed"] and not skipped:
        decision = "exact_reuse_candidate"
    elif matches:
        decision = "review"
    elif skipped:
        decision = "incomplete"
    return {"algorithm": ALGORITHM, "compared": compared, "skipped": skipped, "matches": matches,
            "decision": decision, "preview_only": True}


def precheck(url, db_path, audio_dir):
    """실제 다운로드 없이 영상 ID가 유일한지, 분석 및 파일이 존재하는지 점검한다."""
    vid = repository.youtube_video_id(url)
    if not vid:
        raise FingerprintError("유효한 개별 영상 URL을 입력하세요.")
    songs = repository.catalog(db_path)
    ids = repository.sources(songs).get(vid, [])
    # 사용자가 승인한 추가 영상 주소도 실제 자동 신청과 같은 기준으로 조회한다.
    with closing(sqlite3.connect(db_path.resolve(strict=True).as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] == 6:
            row = db.execute("SELECT song_id FROM song_sources WHERE video_id=?", (vid,)).fetchone()
            if row and row[0] not in ids:
                ids.append(row[0])
    decision = "need_audio" if not ids else "conflict"
    if len(ids) == 1:
        song = next((s for s in songs if s["song_id"] == ids[0]), None)
        decision = "unavailable"
        try:
            if not song:
                raise FingerprintError("영상 주소의 보관곡을 확인하세요.")
            file_signature(registered_path(audio_dir, song))
            if song["analyzed"]:
                decision = "known_video"
        except (FingerprintError, OSError, ValueError):
            pass
    return {"video_id": vid, "song_ids": ids, "decision": decision, "preview_only": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description="크리스마스 플레이어 음원 지문 검사")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="FFmpeg 지원 여부 검사")
    scan = sub.add_parser("scan", help="기존 음원 지문 저장 및 중복 후보 보고서 생성")
    scan.add_argument("--db", type=Path, default=ROOT / "data" / "christmas.db")
    scan.add_argument("--audio", type=Path, default=ROOT / "audio")
    scan.add_argument("--output", type=Path)
    pair = sub.add_parser("compare", help="두 음원을 실제로 비교")
    pair.add_argument("file_a", type=Path)
    pair.add_argument("file_b", type=Path)
    match = sub.add_parser("match", help="별도 음원을 기존 등록곡 지문과 비교")
    match.add_argument("file", type=Path)
    match.add_argument("--db", type=Path, default=ROOT / "data" / "christmas.db")
    match.add_argument("--audio", type=Path, default=ROOT / "audio")
    pre = sub.add_parser("precheck", help="개별 영상 주소로 기존 등록 여부만 확인")
    pre.add_argument("url")
    pre.add_argument("--db", type=Path, default=ROOT / "data" / "christmas.db")
    pre.add_argument("--audio", type=Path, default=ROOT / "audio")
    args = parser.parse_args(argv)
    try:
        if args.command == "precheck":
            print(json.dumps(precheck(args.url, args.db, args.audio), ensure_ascii=False, indent=2))
            return 0
        tools = check_tools()
        if args.command == "check":
            print("FFmpeg Chromaprint 테스트 통과")
        elif args.command == "compare":
            print(json.dumps(asdict(compare(extract(args.file_a, tools=tools), extract(args.file_b, tools=tools))),
                             ensure_ascii=False, indent=2, allow_nan=False))
        elif args.command == "match":
            print(json.dumps(match_library(args.file, args.db, args.audio, tools=tools),
                             ensure_ascii=False, indent=2, allow_nan=False))
        else:
            report = scan_library(args.db, args.audio, tools=tools)
            output = args.output or repository.directory(args.db) / ("fingerprint_report_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".json")
            if args.output is None:
                if output.parent.resolve() != output.parent:
                    raise FingerprintError("보고서 경로 링크 확인 필요")
                output.parent.mkdir(parents=True, exist_ok=True)
            # 사용자의 기존 파일을 덮어쓰지 않는다.
            with output.open("x", encoding="utf-8") as file:
                json.dump(report, file, ensure_ascii=False, indent=2, allow_nan=False)
            print(f"지문 생성: {report['generated']}곡 / 재사용: {report['cached']}곡 / 실패: {len(report['failed'])}곡")
            print(f"중복 후보: {len(report['matches'])}쌍 / 원본 ID 충돌: {len(report['source_conflicts'])}건")
            print(f"보고서: {output}")
            return 1 if report["failed"] else 0
        return 0
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        print(f"실행 실패: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
