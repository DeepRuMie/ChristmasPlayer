"""저장 목록은 재생 대기열과 분리한다. 항목별 처리와 원본 순서를 DB에 보존한다."""
import logging
import sqlite3
import tempfile
import threading
import time
import uuid
from collections import OrderedDict, defaultdict
from contextlib import closing
from pathlib import Path

from fastapi import BackgroundTasks, HTTPException, Response
from pydantic import BaseModel, Field, StrictInt
from starlette.concurrency import run_in_threadpool

from backend import database_manager as dm, data_repository, duplicate_review, playlist_manager


# 외부 도구의 출력, 주소, 경로를 저장하거나 사용자에게 전달하지 않는다.
_FAILURE_RULES = (
    ('실행 파일을 찾을 수 없습니다', '변환 도구 없음'),
    ('MP3 파일이 생성되지', 'MP3 미생성 또는 용량 초과'),
    ('임시 파일 처리 실패', '도구 실행 또는 임시 파일 오류'),
    ('http error 429', '요청 제한(429)'),
    ('http error 403', '접근 거부(403)'),
    ('private video', '비공개 영상'),
    ('sign in to confirm', '인증 확인 필요'),
    ('video unavailable', '영상 이용 불가'),
    ('requested format is not available', '요청 형식 없음'),
    ('postprocessing:', '후처리 오류'),
    ('yt-dlp 다운로드 실패', '외부 도구 실행 오류'),
)
_GENERIC = '다운로드·변환 실패 (HTTP 502)'
_TIMEOUT = '다운로드·변환 시간 초과 (HTTP 504)'
_IMPORT = '음원 파일 검증 실패 (HTTP 422)'


def failure_summary(code, cause):
    if code == 504:
        return _TIMEOUT
    if code != 502:
        return None
    text = str(cause).lower()
    for marker, label in _FAILURE_RULES:
        if marker in text:
            return f'{label} (HTTP 502)'
    return _GENERIC


def visible_failure(stored, fallback):
    # 과거 공통 문구는 화면에서만 변환하고 DB 원문은 보존한다.
    if not isinstance(stored, str) or fallback != '다운로드 또는 분석 실패':
        return fallback
    if stored.startswith('음원 처리 실패 (HTTP 502).'):
        return _GENERIC
    if stored.startswith('음원 처리 실패 (HTTP 504).'):
        return _TIMEOUT
    if stored in (_GENERIC, _TIMEOUT, _IMPORT) or any(
            stored == f'{label} (HTTP 502)' for _, label in _FAILURE_RULES):
        return stored
    return fallback


# 기존 버전 6 테이블을 변경하지 않고 처음 저장할 때만 별도 테이블을 만든다.
_TABLES = {
    'saved_playlists': """CREATE TABLE saved_playlists (
        id TEXT PRIMARY KEY NOT NULL,
        source_id TEXT NOT NULL,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    'saved_playlist_entries': """CREATE TABLE saved_playlist_entries (
        list_id TEXT NOT NULL REFERENCES saved_playlists(id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position > 0),
        video_id TEXT NOT NULL,
        title TEXT NOT NULL,
        artist TEXT NOT NULL,
        request_id TEXT UNIQUE REFERENCES requests(request_id) ON DELETE SET NULL,
        song_id TEXT REFERENCES songs(song_id) ON DELETE SET NULL,
        state TEXT NOT NULL CHECK(state IN ('queued','working','review','new','reused','failed','cancelled')),
        error TEXT,
        PRIMARY KEY(list_id,position),
        UNIQUE(list_id,video_id)
    )""",
}


class ImportSelection(BaseModel):
    token: str = Field(pattern=r'^[a-f0-9]{32}$')
    positions: list[StrictInt] = Field(min_length=1, max_length=10000)


class Selection(ImportSelection):
    name: str = Field(min_length=1, max_length=200)


class MergeTarget(BaseModel):
    target_id: str = Field(pattern=r'^[a-f0-9]{32}$')


def installed(db):
    tables = dict(db.execute("""SELECT name,sql FROM sqlite_master
        WHERE name IN ('saved_playlists','saved_playlist_entries')"""))
    if tables and tables != _TABLES:
        raise HTTPException(409, '저장 목록 테이블이 일치하지 않아 작업을 중단했습니다.')
    return bool(tables)


def backup_before_install(path, *, cancellation=False):
    # SQLite 백업 API로 WAL까지 포함한 일관된 복사본을 만들고 무결성을 대조한다.
    path = Path(path).resolve(strict=True)
    project = path.parent.parent
    folder = project.parent / (project.name + '_playlist_backups')
    if cancellation:
        folder = project / 'logs' / 'DEV07_03E_backups'
        if folder.parent.is_symlink():
            raise RuntimeError('백업 경로를 확인해 주세요.')
    if folder.is_symlink():
        raise HTTPException(409, '백업 폴더 연결을 확인해 주세요.')
    folder.mkdir(parents=True, exist_ok=True)
    dest = Path(tempfile.mkdtemp(prefix='before_cancel_' if cancellation else 'before_import_', dir=folder)) / 'christmas.db'
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(dest)) as copy:
        src.execute('BEGIN')
        src.backup(copy)
        for db in (src, copy):
            if (db.execute('PRAGMA user_version').fetchone()[0] != 6
                    or db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
                    or db.execute('PRAGMA foreign_key_check').fetchone() is not None):
                raise HTTPException(409, '운영 DB 또는 백업 검증 실패로 저장하지 않았습니다.')
        for table in ('songs','requests','audio_analysis','playlists','playlist_songs','playback_state',
                      'playback_items','id_counters','song_sources','duplicate_decisions','audio_fingerprints'):
            sql = 'SELECT count(*) FROM ' + table
            if src.execute(sql).fetchone() != copy.execute(sql).fetchone():
                raise HTTPException(409, 'DB 백업 건수가 일치하지 않습니다.')
    return dest


def cancel_failures(db, key=None, pos=None):
    # 실제로 실패한 목록 행만 처리한다. 대기 중인 신청과 정상 보관곡은 건드리지 않는다.
    scope = "state='failed' AND song_id IS NULL"
    args = ()
    if key is not None:
        scope += ' AND list_id=? AND position=?'
        args = (key, pos)
    rows = db.execute(f"""SELECT list_id,position,request_id,error FROM saved_playlist_entries
                          WHERE {scope}""", args).fetchall()
    for list_id, position, rid, message in rows:
        if rid:
            req = db.execute("""SELECT status,auto_process,song_id,processing_error
                                FROM requests WHERE request_id=?""", (rid,)).fetchone()
            if req:
                status, automatic, sid, diagnostic = req
                if automatic or sid or status not in ('received','waiting_audio','failed','cancelled'):
                    continue
                message = visible_failure(diagnostic, message)
                db.execute("""UPDATE requests SET status='cancelled',
                              completed_at=COALESCE(completed_at,CURRENT_TIMESTAMP)
                              WHERE request_id=? AND status!='cancelled'""", (rid,))
        # 목록에 사유를 보존해 신청 기록이 분리되어도 표시한다.
        db.execute("""UPDATE saved_playlist_entries SET state='cancelled',error=?
                      WHERE list_id=? AND position=? AND state='failed'""",
                   (message or '처리 실패',list_id,position))


def recover(db):
    # 변경 전 별도 연결로 커밋된 원본을 백업한다. 백업에 실패하면 취소도 진행하지 않는다.
    if not installed(db):
        return
    if db.execute("""SELECT 1 FROM saved_playlist_entries e LEFT JOIN requests r
            ON r.request_id=e.request_id WHERE e.state='failed' AND e.song_id IS NULL AND
            (r.request_id IS NULL OR (r.auto_process=0 AND r.song_id IS NULL AND
            r.status IN ('received','waiting_audio','failed','cancelled'))) LIMIT 1""").fetchone():
        path = db.execute('PRAGMA database_list').fetchone()[2]
        backup_before_install(path, cancellation=True)
    db.execute("""UPDATE requests SET status='waiting_audio'
        WHERE auto_process=0 AND status IN ('importing','analyzing') AND request_id IN
        (SELECT request_id FROM saved_playlist_entries WHERE request_id IS NOT NULL)""")
    db.execute("""UPDATE saved_playlist_entries SET state='review',error=NULL
        WHERE request_id IN (SELECT request_id FROM requests WHERE status='awaiting_confirmation')""")
    db.execute("""UPDATE saved_playlist_entries SET state='failed',error='작업 중 서버가 종료되었습니다.'
        WHERE state='working'""")
    cancel_failures(db)


def request_changed(db, target, previous):
    # 사용자 중복 결정과 목록 반영을 등록 처리와 같은 트랜잭션에서 확정한다.
    status = target['status']
    if status not in ('registered', 'cancelled', 'awaiting_confirmation') or not installed(db):
        return
    sid = target.get('song_id')
    if status == 'registered':
        state = 'new' if previous.get('reserved_song_id') == sid else 'reused'
    else:
        state = 'review' if status == 'awaiting_confirmation' else 'cancelled'
    db.execute("""UPDATE saved_playlist_entries SET state=?,song_id=?,error=NULL WHERE request_id=?""",
               (state, sid, target['request_id']))


class SavedPlaylists:
    def __init__(self, player):
        self.player = player
        self.active = None
        self.pausing = False
        self.previews = OrderedDict()
        self.preview_lock = threading.Lock()

    def _sources(self, db):
        # 여러 영상이 같은 보관곡으로 확정된 경우도 한 번에 확인한다.
        mapped = defaultdict(set)
        if duplicate_review.enabled(db):
            for vid, sid in db.execute('SELECT video_id,song_id FROM song_sources'):
                mapped[vid].add(sid)
            for sid, url in db.execute('SELECT song_id,source_url FROM songs WHERE source_url IS NOT NULL'):
                key = self.player.source_key(url)
                if key and key[0] == 'youtube':
                    mapped[key[1]].add(sid)
        return mapped

    def preview(self, data):
        # 출처만 일괄 조회한다. 곡마다 파일을 해독하거나 보관곡 지문을 다시 생성하지 않는다.
        mapped = {}
        targets = []
        path = Path(self.player.DB_PATH)
        if path.is_file():
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw', uri=True)) as db:
                db.execute('PRAGMA query_only=ON')
                db.execute('BEGIN')
                db.row_factory = sqlite3.Row
                mapped = self._sources(db)
                targets = self._catalog(db)
        for row in data['items']:
            row['known_source'] = len(mapped.get(row['video_id'], ())) == 1
        # 클라이언트는 원본 위치만 제출한다. 주소와 제목을 임의로 바꿔 전송할 수 없다.
        token = uuid.uuid4().hex
        with self.preview_lock:
            self.previews[token] = (time.monotonic(), data['playlist_id'], data['items'])
            while len(self.previews) > 16:
                self.previews.popitem(last=False)
        return dict(data, token=token, targets=targets)

    def selected(self, selection):
        with self.preview_lock:
            preview = self.previews.get(selection.token)
        if not preview or time.monotonic() - preview[0] > 3600:
            raise HTTPException(409, '조회가 만료되었습니다. 목록을 다시 조회해 주세요.')
        positions = set(selection.positions)
        if len(positions) != len(selection.positions):
            raise HTTPException(422, '선택 위치가 중복되었습니다.')
        chosen, videos = [], set()
        for item in preview[2]:
            if item['position'] not in positions:
                continue
            positions.remove(item['position'])
            vid = item['video_id']
            if not vid or item['unavailable_reason']:
                raise HTTPException(422, '접근 불가 항목은 선택할 수 없습니다.')
            if vid not in videos:
                videos.add(vid)
                chosen.append(item)
        if positions or not chosen:
            raise HTTPException(422, '선택한 곡이 원본 목록과 일치하지 않습니다.')
        return preview[1], chosen

    def _start(self, key, tasks):
        self.active = key
        self.pausing = False
        tasks.add_task(self.run, key)

    def save(self, selection: Selection, background_tasks: BackgroundTasks):
        name = selection.name.strip()
        key = selection.token
        if not name:
            raise HTTPException(422, '저장할 목록 이름을 입력해 주세요.')
        p = self.player
        with p.data_lock:
            with dm.transaction(p.DB_PATH, immediate=False) as db:
                if not duplicate_review.enabled(db):
                    raise HTTPException(409, '지문이 준비된 DB 버전 6에서만 일괄 등록할 수 있습니다.')
                ready = installed(db)
                if ready and db.execute('SELECT 1 FROM saved_playlists WHERE id=?', (key,)).fetchone():
                    return {'id': key, 'existing': True}
                if ready and db.execute('SELECT 1 FROM saved_playlists WHERE name=?', (name,)).fetchone():
                    raise HTTPException(409, '같은 이름의 저장 목록이 있습니다. 이름을 변경해 주세요.')
            if self.active:
                raise HTTPException(409, '다른 목록을 처리 중입니다. 저장 목록에서 진행 상황을 확인해 주세요.')
            source, items = self.selected(selection)
            if not ready:
                try:
                    backup_before_install(p.DB_PATH)
                except (OSError, sqlite3.Error) as exc:
                    raise HTTPException(503, 'DB 백업에 실패해 저장을 중단했습니다. 경로와 여유 공간을 확인하세요.') from exc
            with dm.transaction(p.DB_PATH) as db:
                if not ready:
                    for sql in _TABLES.values():
                        db.execute(sql)
                db.execute('INSERT INTO saved_playlists(id,source_id,name) VALUES(?,?,?)', (key,source,name))
                db.executemany("""INSERT INTO saved_playlist_entries
                    (list_id,position,video_id,title,artist,state) VALUES (?,?,?,?,?,'queued')""",
                    [(key, item['position'], item['video_id'], item['title'][:200], item['artist'][:200])
                     for item in items])
            self._start(key, background_tasks)
            return {'id': key, 'existing': False}

    def _prepare(self, key):
        p = self.player
        with p.data_lock:
            if self.pausing:
                return None
            with dm.transaction(p.DB_PATH) as db:
                row = db.execute("""SELECT * FROM saved_playlist_entries
                    WHERE list_id=? AND state='queued' ORDER BY position LIMIT 1""", (key,)).fetchone()
                if not row:
                    return None
                pos = row['position']
                db.execute("UPDATE saved_playlist_entries SET state='working' WHERE list_id=? AND position=?", (key,pos))
            try:
                rid = self._claim(row)
            except Exception as exc:
                message = exc.detail if isinstance(exc, HTTPException) else '곡 준비 실패'
                self._fail(key, pos, message)
                rid = None
            return pos, rid

    def _claim(self, row):
        # 단일 곡 신청과 동일한 출처 검사, 파일 검증, 예약 절차를 사용한다.
        p = self.player
        vid, key, pos = row['video_id'], row['list_id'], row['position']
        rid = row['request_id']
        source = ('youtube',vid)
        with dm.transaction(p.DB_PATH) as db:
            ids = p.source_song_ids(db,source)
            if len(ids) > 1:
                raise HTTPException(409,'한 영상에 보관곡이 여러 개 있습니다.')
            pending = [r for r in db.execute("""SELECT request_id,source_url,status,reserved_song_id FROM requests
                WHERE status NOT IN ('registered','cancelled')""") if p.source_key(r['source_url']) == source]
            own = next((r for r in pending if r['request_id'] == rid),None)
            if rid and (not own or own['status'] not in ('received','waiting_audio') or rid in p.active_auto_requests):
                raise HTTPException(409,'신청 상태를 확인해 주세요.')
            if ids:
                sid = next(iter(ids))
                song = next((s for s in p.load_songs(db)['songs'] if s['id']==sid),None)
                if not song or not p.playable(song):
                    raise HTTPException(409,'보관곡의 파일 또는 분석 정보가 없습니다.')
                if own and own['reserved_song_id']:
                    raise HTTPException(409,'기존 예약 파일과 등록곡을 확인해 주세요.')
                if own:
                    db.execute("""UPDATE requests SET status='registered',song_id=?,processing_error=NULL,
                          completed_at=CURRENT_TIMESTAMP WHERE request_id=?""", (sid,rid))
                db.execute("""UPDATE saved_playlist_entries SET song_id=?,state='reused',error=NULL
                    WHERE list_id=? AND position=?""", (sid,key,pos))
                return None
            if any(r['request_id'] != rid and (r['status'] != 'received' or r['request_id'] in p.active_auto_requests)
                   for r in pending):
                raise HTTPException(409,'같은 영상의 신청이 이미 있습니다.')
        # 자동 대기열 추가는 사용하지 않는다. 대기열을 바꾸지 않는 요청으로 분석까지 진행한다.
        record = None if rid else p.new_request_record(row['title'],row['artist'],
                                                       'https://music.youtube.com/watch?v='+vid)
        with dm.transaction(p.DB_PATH) as db:
            if record:
                data_repository.insert_request(db, record)
                rid = record['request_id']
                db.execute('UPDATE saved_playlist_entries SET request_id=? WHERE list_id=? AND position=?',
                           (rid,key,pos))
            db.execute('UPDATE requests SET processing_error=NULL WHERE request_id=?', (rid,))
        p.active_auto_requests.add(rid)
        return rid

    def _fail(self, key, pos, message):
        with dm.transaction(self.player.DB_PATH) as db:
            db.execute("""UPDATE saved_playlist_entries SET state='failed',error=?
                WHERE list_id=? AND position=? AND state='working'""", (message,key,pos))
            cancel_failures(db, key, pos)

    async def run(self, key):
        p = self.player
        try:
            while True:
                pair = await run_in_threadpool(self._prepare, key)
                if pair is None:
                    break
                pos, rid = pair
                if not rid:
                    continue
                try:
                    await p.process_auto_request(rid)
                except Exception:
                    logging.exception('저장 목록의 개별 신청 처리 실패')
                # 성공과 중복 확인 대기는 요청 갱신과 함께 확정된다. 남은 한 곡만 실패 처리한다.
                with p.data_lock:
                    self._fail(key, pos, '다운로드 또는 분석 실패')
        finally:
            with p.data_lock:
                self.active = None
                self.pausing = False

    def _require(self, db, key):
        row = installed(db) and db.execute('SELECT * FROM saved_playlists WHERE id=?', (key,)).fetchone()
        if not row:
            raise HTTPException(404, '저장 목록을 찾을 수 없습니다.')
        return dict(row)

    def _catalog(self, db):
        if not installed(db):
            return []
        rows = db.execute("""SELECT l.id,l.name,count(e.position) AS total,
            count(DISTINCT e.song_id) AS ready,
            count(CASE WHEN e.state IN ('working','queued') THEN 1 END) AS pending,
            count(CASE WHEN e.state='review' AND e.request_id IS NOT NULL THEN 1 END) AS review,
            count(CASE WHEN e.state='cancelled' THEN 1 END) AS cancelled,
            count(CASE WHEN e.state='failed' OR (e.state IN ('new','reused') AND e.song_id IS NULL)
                OR (e.state='review' AND e.request_id IS NULL) THEN 1 END) AS failed
            FROM saved_playlists l LEFT JOIN saved_playlist_entries e ON e.list_id=l.id
            GROUP BY l.id ORDER BY l.rowid DESC""")
        return [dict(r,active=(self.active==r['id'])) for r in rows]

    def index(self, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        with dm.transaction(self.player.DB_PATH, immediate=False) as db:
            return self._catalog(db)

    def _settled(self, db, key):
        self._require(db, key)
        rows = list(self._items(db, key))
        if self.active == key or any(r['state'] in ('working','queued','review') for r in rows):
            raise HTTPException(409, '해당 목록의 가져오기와 중복 확인을 먼저 마쳐 주세요.')
        return rows

    def _extend(self, db, key, items, *, from_saved):
        # 기존 행과 원본 번호는 그대로 유지한다. 추가분은 마지막 번호 뒤부터 원본 순서로 배치한다.
        rows = self._settled(db, key)
        last = rows[-1]['position'] if rows else 0
        videos = {row['video_id']:row['song_id'] for row in rows}
        songs = {sid for sid in videos.values() if sid}
        links = {} if from_saved else self._sources(db)
        batch = []
        skipped = unresolved = 0
        for item in items:
            vid = item['video_id']
            if from_saved:
                sid = item['song_id']
                if not sid:
                    unresolved += 1
                    continue
            else:
                ids = links.get(vid, ())
                sid = next(iter(ids)) if len(ids)==1 else None
            if vid in videos and not videos[vid]:
                # 실패 및 취소 기록이 있는 기존 행은 임의로 덮어쓰거나 재신청하지 않는다.
                unresolved += 1
                continue
            if vid in videos or sid in songs:
                skipped += 1
                continue
            last += 1
            videos[vid] = sid
            if sid:
                songs.add(sid)
            # 저장 목록 간 복사는 신청을 복제하지 않는다. 외부 곡은 기존 등록 경로로 검증한다.
            batch.append((key, last, vid, item['title'][:200], item['artist'][:200],
                          sid if from_saved else None, 'reused' if from_saved else 'queued'))
        db.executemany("""INSERT INTO saved_playlist_entries
            (list_id,position,video_id,title,artist,song_id,state) VALUES (?,?,?,?,?,?,?)""", batch)
        return dict(id=key, added=len(batch), skipped=skipped, unresolved=unresolved)

    def import_selection(self, key: str, selection: ImportSelection, background_tasks: BackgroundTasks):
        with self.player.data_lock:
            if self.active:
                raise HTTPException(409, '다른 목록을 처리 중입니다. 신청 현황에서 확인해 주세요.')
            _, items = self.selected(selection)
            with dm.transaction(self.player.DB_PATH) as db:
                if not duplicate_review.enabled(db):
                    raise HTTPException(409, '지문이 준비된 DB 버전 6에서만 일괄 등록할 수 있습니다.')
                result = self._extend(db, key, items, from_saved=False)
            if result['added']:
                self._start(key, background_tasks)
            return result

    def merge(self, key: str, target: MergeTarget):
        if key == target.target_id:
            raise HTTPException(422, '다른 저장 목록을 선택해 주세요.')
        with self.player.data_lock, dm.transaction(self.player.DB_PATH) as db:
            source = self._settled(db, key)
            return self._extend(db, target.target_id, source, from_saved=True)

    def _items(self, db, key):
        rows = db.execute("""SELECT e.*,r.status AS phase,r.processing_error AS diagnostic,s.title AS local_title,s.artist AS local_artist
            FROM saved_playlist_entries e LEFT JOIN requests r ON r.request_id=e.request_id
            LEFT JOIN songs s ON e.song_id=s.song_id WHERE e.list_id=? ORDER BY e.position""", (key,))
        seen = set()
        for row in rows:
            item = dict(row)
            diagnostic = item.pop('diagnostic')
            if item['state'] in ('failed','cancelled'):
                item['error'] = visible_failure(diagnostic, item['error'])
            sid = item['song_id']
            if sid:
                item['title'] = item.pop('local_title')
                item['artist'] = item.pop('local_artist')
                # 서로 다른 출처가 한 보관곡으로 확정되면 첫 번째 원본 위치만 수록한다.
                if sid in seen:
                    item['state'] = 'duplicate'
                seen.add(sid)
            elif item['state'] in ('reused','new') or (item['state']=='review' and not item['request_id']):
                item.update(state='failed', error='연결한 음원 또는 신청을 찾을 수 없습니다.')
            elif item['state']=='review' and item['request_id'] in self.player.active_auto_requests:
                item['state'] = 'working'
            yield item

    def detail(self, key: str, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        with self.player.data_lock, dm.transaction(self.player.DB_PATH, immediate=False) as db:
            info = self._require(db, key)
            return dict(info,items=list(self._items(db,key)),active=self.active==key,
                        pausing=self.active==key and self.pausing)

    def pause(self, key: str):
        with self.player.data_lock:
            if self.active == key:
                self.pausing = True
            return {'id': key}

    def resume(self, key: str, background_tasks: BackgroundTasks):
        with self.player.data_lock:
            if self.active:
                raise HTTPException(409, '실행 중인 목록 처리가 끝난 뒤 다시 시도하세요.')
            with dm.transaction(self.player.DB_PATH) as db:
                self._require(db,key)
                if not db.execute("SELECT 1 FROM saved_playlist_entries WHERE list_id=? AND state='queued'",
                                  (key,)).fetchone():
                    raise HTTPException(409, '다시 처리할 곡이 없습니다.')
            self._start(key, background_tasks)
        return {'id': key}

    def retry(self, key: str):
        # 구형 화면에서 들어온 요청도 취소된 곡을 다시 등록하지 않는다.
        raise HTTPException(410, '실패한 곡은 자동 취소됩니다. 신청 현황을 새로고침해 주세요.')

    def append(self, key: str):
        # 이 동작은 사용자가 별도로 요청할 때만 실행한다. 재생 중인 곡과 기존 대기곡은 유지한다.
        p = self.player
        with p.data_lock:
            with dm.transaction(p.DB_PATH, immediate=False) as db:
                self._require(db,key)
                rows = list(self._items(db,key))
            if self.active == key or any(r['state'] in ('working','queued','review') for r in rows):
                raise HTTPException(409, '가져오기와 중복 확인을 먼저 마쳐 주세요.')
            pid = p.default_playlist_id()
            with dm.transaction(p.DB_PATH) as db:
                songs = {s['id']:s for s in p.load_songs(db)['songs']}
                members = {r[0] for r in db.execute('SELECT song_id FROM playlist_songs WHERE playlist_id=?',(pid,))}
                occupied = {p.source_key(songs[s]['source_url']) for s in members}
                occupied.discard(None)
                added = 0
                for row in rows:
                    sid = row['song_id']
                    if not sid or sid in members or sid not in songs:
                        continue
                    source = p.source_key(songs[sid]['source_url'])
                    if source in occupied or not p.playable(songs[sid]):
                        continue
                    playlist_manager.add_song_in_transaction(db, pid, sid)
                    members.add(sid)
                    if source:
                        occupied.add(source)
                    added += 1
                if added:
                    p.sync_playback_membership(db, pid)
        return {'added': added}


def install(app, player):
    manager = SavedPlaylists(player)
    base = '/api/saved-playlists'
    app.get(base)(manager.index)
    app.post(base)(manager.save)
    app.get(base+'/{key}')(manager.detail)
    app.post(base+'/{key}/pause')(manager.pause)
    app.post(base+'/{key}/resume')(manager.resume)
    app.post(base+'/{key}/retry')(manager.retry)
    app.post(base+'/{key}/append')(manager.append)
    app.post(base+'/{key}/import')(manager.import_selection)
    app.post(base+'/{key}/merge')(manager.merge)
    return manager
