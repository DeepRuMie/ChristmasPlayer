"""사용자 재생목록. 실제 재생 대기열 및 외부 목록 신청 내역과 독립적으로 관리한다."""
import sqlite3
import tempfile
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field, StrictInt

from backend import database_manager as dm, playlist_manager, playback_manager, playback_state

_TABLES = {
    'user_playlists': """CREATE TABLE user_playlists (
        id TEXT PRIMARY KEY NOT NULL,
        name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK(length(trim(name)) BETWEEN 1 AND 100),
        revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    'user_playlist_songs': """CREATE TABLE user_playlist_songs (
        playlist_id TEXT NOT NULL REFERENCES user_playlists(id) ON DELETE CASCADE,
        song_id TEXT NOT NULL REFERENCES songs(song_id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position > 0),
        PRIMARY KEY(playlist_id,song_id),
        UNIQUE(playlist_id,position)
    )"""
}


def installed(db):
    tables = dict(db.execute("""SELECT name,sql FROM sqlite_master
        WHERE name IN ('user_playlists','user_playlist_songs')"""))
    if tables and tables != _TABLES:
        raise HTTPException(409, '내 재생목록 저장 구조가 일치하지 않습니다.')
    return bool(tables)


def backup_database(path):
    # SQLite의 백업 기능으로 WAL을 포함한 일관된 원본을 보존한다.
    path = Path(path).resolve(strict=True)
    folder = path.parent.parent / 'logs' / 'DEV07_03F_backups'
    if folder.is_symlink() or folder.parent.is_symlink():
        raise HTTPException(409, '재생목록 백업 경로를 확인해 주세요.')
    folder.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix='before_lists_', dir=folder)) / 'christmas.db'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5)) as src, closing(sqlite3.connect(target)) as dst:
        src.execute('BEGIN')
        src.backup(dst)
        for db in (src,dst):
            if db.execute('PRAGMA user_version').fetchone()[0] != 6 or db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
                raise HTTPException(409,'DB 백업 검증에 실패했습니다.')
        tables = src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        for (name,) in tables:
            query = 'SELECT count(*) FROM "'+name.replace('"','""')+'"'
            if src.execute(query).fetchone()!=dst.execute(query).fetchone():
                raise HTTPException(409,'DB 백업 건수가 일치하지 않습니다.')
    return target


class Source(BaseModel):
    source: Literal['empty','queue','import','saved']
    source_id: str | None = Field(default=None,max_length=64)


class Create(Source):
    name: str = Field(min_length=1,max_length=100)


class ChangeName(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    revision: StrictInt = Field(ge=1)


class ChangeSongs(Source):
    revision: StrictInt = Field(ge=1)


class EditSongs(BaseModel):
    revision: StrictInt = Field(ge=1)
    song_ids: list[str] = Field(max_length=10000)


class Revision(BaseModel):
    revision: StrictInt = Field(ge=1)


class Transfer(Source):
    mode: Literal['append','replace']
    queue_revision: StrictInt | None = Field(default=None,ge=1)


def name_value(name):
    name = name.strip()
    if not name:
        raise HTTPException(422,'재생목록 이름을 입력해 주세요.')
    return name


class MyPlaylists:
    def __init__(self, player):
        self.p = player

    @contextmanager
    def write(self):
        # 첫 쓰기에서만 테이블을 추가한다. 기존 DB 구조와 재생 목록 ID는 변경하지 않는다.
        with self.p.data_lock, dm.transaction(self.p.DB_PATH) as db:
            if not installed(db):
                backup_database(self.p.DB_PATH)
                for ddl in _TABLES.values():
                    db.execute(ddl)
            yield db

    def require(self, db, key, revision=None):
        row = db.execute('SELECT * FROM user_playlists WHERE id=?',(key,)).fetchone() if installed(db) else None
        if not row:
            raise HTTPException(404,'재생목록을 찾을 수 없습니다.')
        if revision is not None and row['revision'] != revision:
            raise HTTPException(409,'재생목록이 변경되었습니다. 다시 열어 주세요.')
        return row

    def items(self, db, key):
        return [dict(r) for r in db.execute("""SELECT i.song_id,i.position,s.title,s.artist,a.analyzed
            FROM user_playlist_songs i JOIN songs s ON s.song_id=i.song_id
            LEFT JOIN audio_analysis a ON a.song_id=s.song_id
            WHERE i.playlist_id=? ORDER BY i.position""",(key,))]

    def detail_in(self, db, key):
        row = dict(self.require(db,key))
        row['items'] = self.items(db,key)
        row['count'] = len(row['items'])
        return row

    def index(self, response: Response):
        response.headers['Cache-Control']='no-store'
        with dm.transaction(self.p.DB_PATH,immediate=False) as db:
            if not installed(db):
                return []
            return [dict(r) for r in db.execute("""SELECT l.id,l.name,l.revision,count(i.song_id) AS count
                FROM user_playlists l LEFT JOIN user_playlist_songs i ON i.playlist_id=l.id
                GROUP BY l.id ORDER BY l.rowid""")]

    def detail(self, key: str, response: Response):
        response.headers['Cache-Control']='no-store'
        with dm.transaction(self.p.DB_PATH,immediate=False) as db:
            return self.detail_in(db,key)

    def unique_name(self, db, name, key=None):
        name=name_value(name)
        if db.execute('SELECT 1 FROM user_playlists WHERE name=? COLLATE NOCASE AND id!=?',(name,key or '')).fetchone():
            raise HTTPException(409,'같은 이름의 재생목록이 있습니다.')
        return name

    def ids(self, db, body, pid=None):
        if body.source == 'empty':
            return []
        if body.source == 'saved':
            self.require(db,body.source_id)
            return [r['song_id'] for r in self.items(db,body.source_id)]
        if body.source == 'import':
            rows=self.p.saved_lists._settled(db,body.source_id)
            return list(dict.fromkeys(r['song_id'] for r in rows if r['state'] in ('new','reused') and r['song_id']))
        # 원곡 모드의 표시 순서 또는 실제 대기 순서를 먼저 사용하고, 현재곡 및 빠진 수록곡도 보존한다.
        members=[r[0] for r in db.execute('SELECT song_id FROM playlist_songs WHERE playlist_id=? ORDER BY position',(pid,))]
        member_set=set(members)
        state=playback_state.load(db,pid)
        current=playback_manager._current(db,pid)
        waiting=[r['song_id'] for r in playback_manager._waiting(db,pid)]
        if state and state['selected_mode']=='C':
            waiting=state['cycle_song_ids']
        order=([current['song_id']] if current else [])+waiting+members
        return list(dict.fromkeys(sid for sid in order if sid in member_set))

    def replace_songs(self, db, key, ids):
        db.execute('DELETE FROM user_playlist_songs WHERE playlist_id=?',(key,))
        db.executemany('INSERT INTO user_playlist_songs VALUES (?,?,?)',[(key,sid,i) for i,sid in enumerate(ids,1)])

    def create(self, body: Create):
        with self.write() as db:
            pid=playlist_manager._single_playlist_id(db) if body.source=='queue' else None
            name=self.unique_name(db,body.name)
            ids=self.ids(db,body,pid) if pid or body.source!='queue' else []
            key=uuid.uuid4().hex
            db.execute('INSERT INTO user_playlists(id,name) VALUES (?,?)',(key,name))
            self.replace_songs(db,key,ids)
            return self.detail_in(db,key)

    def rename(self, key: str, body: ChangeName):
        with self.write() as db:
            self.require(db,key,body.revision)
            name=self.unique_name(db,body.name,key)
            db.execute('UPDATE user_playlists SET name=?,revision=revision+1 WHERE id=?',(name,key))
            return self.detail_in(db,key)

    def change(self, key, body, *, overwrite):
        with self.write() as db:
            self.require(db,key,body.revision)
            pid=playlist_manager._single_playlist_id(db) if body.source=='queue' else None
            before=[r['song_id'] for r in self.items(db,key)]
            source=self.ids(db,body,pid) if pid or body.source!='queue' else []
            if overwrite and body.source!='queue':
                raise HTTPException(422,'현재 재생목록만 덮어쓸 수 있습니다.')
            after=source if overwrite else list(dict.fromkeys(before+source))
            if after!=before:
                self.replace_songs(db,key,after)
                db.execute('UPDATE user_playlists SET revision=revision+1 WHERE id=?',(key,))
            result=self.detail_in(db,key)
            result['added']=len(set(after)-set(before))
            return result

    def merge(self,key: str,body: ChangeSongs):
        return self.change(key,body,overwrite=False)

    def overwrite(self,key: str,body: ChangeSongs):
        return self.change(key,body,overwrite=True)

    def edit(self,key: str,body: EditSongs):
        with self.write() as db:
            self.require(db,key,body.revision)
            before=[r['song_id'] for r in self.items(db,key)]
            ids=body.song_ids
            if len(ids)!=len(set(ids)) or not set(ids)<=set(before):
                raise HTTPException(422,'현재 수록곡 내에서만 순서를 변경하거나 제거할 수 있습니다.')
            if before!=ids:
                self.replace_songs(db,key,ids)
                db.execute('UPDATE user_playlists SET revision=revision+1 WHERE id=?',(key,))
            return self.detail_in(db,key)

    def delete(self,key: str,body: Revision):
        with self.write() as db:
            self.require(db,key,body.revision)
            db.execute('DELETE FROM user_playlists WHERE id=?',(key,))
            return {'id':key}

    def transfer(self,body: Transfer):
        if body.source not in ('saved','import'):
            raise HTTPException(422,'저장된 재생목록을 선택해 주세요.')
        p=self.p
        with p.data_lock:
            pid=p.default_playlist_id()
            with dm.transaction(p.DB_PATH) as db:
                current_state=playback_state.load(db,pid)
                if body.mode=='replace' and current_state and body.queue_revision!=current_state['state_revision']:
                    raise HTTPException(409,'재생 상태가 변경되었습니다. 다시 확인해 주세요.')
                source=self.ids(db,body,pid)
                songs={s['id']:s for s in p.load_songs(db)['songs']}
                old=[r[0] for r in db.execute('SELECT song_id FROM playlist_songs WHERE playlist_id=? ORDER BY position',(pid,))]
                result=[] if body.mode=='replace' else old[:]
                occupied={p.source_key(songs[sid]['source_url']) for sid in result if sid in songs}
                occupied.discard(None)
                known=set(result)
                skipped=0
                for sid in source:
                    song=songs.get(sid)
                    key=p.source_key(song['source_url']) if song else None
                    if sid in known or key in occupied or not song or not p.playable(song):
                        skipped+=1
                        continue
                    result.append(sid)
                    known.add(sid)
                    if key:
                        occupied.add(key)
                if body.mode=='replace' and not result:
                    raise HTTPException(409,'재생 가능한 곡이 없습니다. 기존 대기열을 유지합니다.')
                if body.mode=='replace':
                    # 현재 재생 항목과 이력은 그대로 유지하고 대기열의 소속만 교체한다.
                    db.execute('DELETE FROM playlist_songs WHERE playlist_id=?',(pid,))
                    for sid in result:
                        playlist_manager.add_song_in_transaction(db,pid,sid)
                    eligible,_=p.playback_eligibility(db,pid)
                    playback_state.replace_queue_membership(db,pid,eligible)
                elif result!=old:
                    for sid in result[len(old):]:
                        playlist_manager.add_song_in_transaction(db,pid,sid)
                    p.sync_playback_membership(db,pid)
                return {'count':len(result),'added':len(set(result)-set(old)),'skipped':skipped,'mode':body.mode}


def install(app,player):
    manager=MyPlaylists(player)
    base='/api/my-playlists'
    app.get(base)(manager.index)
    app.post(base)(manager.create)
    app.post(base+'/transfer')(manager.transfer)
    app.get(base+'/{key}')(manager.detail)
    app.post(base+'/{key}/rename')(manager.rename)
    app.post(base+'/{key}/merge')(manager.merge)
    app.post(base+'/{key}/overwrite')(manager.overwrite)
    app.post(base+'/{key}/edit')(manager.edit)
    app.post(base+'/{key}/delete')(manager.delete)
