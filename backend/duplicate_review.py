"""07-01D. 지문 대조와 출처 연결. 사용자 결정은 해당 요청과 비교한 파일에만 적용한다."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException

from backend import audio_fingerprint as audio, fingerprint_repository as repo
from backend.fingerprint_scan import registered_path


def enabled(db):
    return db.execute("PRAGMA user_version").fetchone()[0] == 6


def mapped(db, url):
    vid = repo.youtube_video_id(url)
    if not vid or not enabled(db):
        return None
    row = db.execute("SELECT song_id FROM song_sources WHERE video_id=?", (vid,)).fetchone()
    return row[0] if row else None


def link(db, url, sid, method):
    vid = repo.youtube_video_id(url)
    if vid:
        current = mapped(db, url)
        if current and current != sid:
            raise HTTPException(409, "이미 다른 보관곡에 연결된 영상입니다.")
        if not current:
            db.execute("INSERT INTO song_sources(video_id,song_id,source_url,method) VALUES(?,?,?,?)",
                       (vid, sid, url, method))


@dataclass
class Review:
    sha: str
    signature: tuple | None
    fp: audio.Fingerprint | None
    choices: list
    issues: list

    @property
    def revision(self):
        # 표시한 후보와 실제 결정 시점의 파일 및 비교 상태가 같은지 검증한다.
        data = [self.sha, self.choices, self.issues, audio.ALGORITHM]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def detail(self, request):
        return dict(request_id=request['request_id'], title=request['title'], artist=request['artist'],
                    duration=self.fp.duration if self.fp else None, revision=self.revision,
                    candidates=[{k:v for k,v in item.items() if k != 'sha'} for item in self.choices],
                    unavailable=self.signature is None, incomplete=len(self.issues),
                    extraction_failed=self.fp is None)

    def check_file(self, path):
        if self.signature is None:
            if not path.exists() and not path.is_symlink():
                return
        elif audio.file_signature(path) == self.signature and audio.file_sha256(path) == self.sha:
            return
        raise HTTPException(409, "검사한 음원이 변경되었습니다. 다시 확인하세요.")

    def log(self, db, rid, decision, selected=None):
        for item in self.choices:
            if selected is not None and selected != item['song_id']:
                continue
            db.execute("""INSERT INTO duplicate_decisions
                (request_id,candidate_song_id,query_sha256,candidate_sha256,algorithm,score,decision)
                VALUES(?,?,?,?,?,?,?)""",
                (rid,item['song_id'],self.sha,item['sha'],audio.ALGORITHM,item['score'],decision))

    def register(self, db, song, rid, separate):
        sid = song['id']
        link(db, song['source_url'], sid, 'original')
        if self.fp:
            # 기존 저장소의 독립 커밋을 사용하지 않고 음원 등록과 동시에 확정한다.
            db.execute("""INSERT INTO audio_fingerprints
                       (song_id,algorithm,file_sha256,file_size,file_mtime_ns,duration,fingerprint)
                       VALUES(?,?,?,?,?,?,?)""",
                       (sid,self.fp.algorithm,self.sha,*self.signature,self.fp.duration,self.fp.raw))
        if separate:
            self.log(db,rid,'different')


def inspect(db_path: Path, directory: Path, path: Path):
    if not path.exists() and not path.is_symlink():
        return Review('',None,None,[],['missing'])
    signature = audio.file_signature(path)
    sha = audio.file_sha256(path)
    try:
        fp = audio.extract(path)
        if fp.sha256 != sha:
            raise HTTPException(409, "검사 중 음원이 변경되었습니다.")
    except (audio.FingerprintError, ValueError, OSError):
        fp = None
    result = Review(sha,signature,fp,[],[])
    if not fp or not audio.informative(fp):
        result.issues.append('query')
    songs = repo.catalog(db_path)
    with repo.cache(db_path) as db:
        db.execute("BEGIN")
        records = [(s,repo.load(db,s["song_id"])) for s in songs]
    for song, record in records:
        sid = song['song_id']
        try:
            existing = registered_path(directory,song)
            sig = audio.file_signature(existing)
            if not song["analyzed"]:
                result.issues.append(sid)
                continue
            # 파일 길이가 같은 경우에는 기존 지문이 없어도 원본 바이트를 확인할 수 있다.
            digest = audio.file_sha256(existing) if sig[0] == signature[0] else None
            if digest == sha:
                kind,score = 'identical_file',1.0
            else:
                if not record or sig != record[1] or (digest and digest != record[0].sha256):
                    result.issues.append(sid)
                    continue
                if not fp:
                    continue
                prior = record[0]
                if abs(prior.duration-fp.duration) > max(15,0.12*max(fp.duration,prior.duration)):
                    continue
                # 크기와 수정 시각을 유지한 파일 교체도 잘못된 후보로 표시하지 않는다.
                digest = digest or audio.file_sha256(existing)
                if digest != prior.sha256:
                    result.issues.append(sid)
                    continue
                comparison = audio.compare(fp,prior)
                kind,score = comparison.classification,comparison.score
                if kind == 'insufficient':
                    result.issues.append(sid)
                    continue
                if kind == 'different':
                    continue
            if sig != audio.file_signature(existing):
                result.issues.append(sid)
                continue
            result.choices.append(dict(song_id=sid,title=song['title'],artist=song['artist'],
                                       duration=record[0].duration if record else None,
                                       sha=digest,kind=kind,score=float(score)))
        except (audio.FingerprintError, OSError, ValueError):
            result.issues.append(sid)
    result.choices.sort(key=lambda item:(-item['score'],item['song_id']))
    result.check_file(path)
    return result
