"""SQLite 레코드와 기존 API 데이터 형식 사이의 변환 및 저장."""
import json
from contextlib import contextmanager

from backend import database_manager as db_manager

REQUEST_COLUMNS = (
    'request_id', 'title', 'artist', 'source_url', 'status', 'requested_at',
    'completed_at', 'song_id', 'reserved_song_id', 'audio_filename',
)


@contextmanager
def read_connection(db_path, connection=None):
    # 여러 테이블을 읽는 경우에도 동일한 읽기 스냅샷을 사용함
    if connection is not None:
        yield connection
    else:
        with db_manager.transaction(db_path, immediate=False) as db:
            yield db


def load_requests(db_path, connection=None):
    with read_connection(db_path, connection) as db:
        rows = db.execute(f'SELECT {", ".join(REQUEST_COLUMNS)} FROM requests ORDER BY rowid').fetchall()
        return {'version': 1, 'requests': [dict(row) for row in rows]}


def load_songs(db_path, connection=None):
    # 기존 음원 응답의 중첩 구조와 선택 필드를 그대로 복원함
    with read_connection(db_path, connection) as db:
        rows = db.execute('''SELECT s.*, a.song_id AS analysis_id, a.analyzed,
            a.analyzed_at, a.bpm, a.energy, a.analysis_json, a.highlight_json,
            a.playback_modes_json, a.playback_durations_json
            FROM songs s LEFT JOIN audio_analysis a ON s.song_id = a.song_id
            ORDER BY s.rowid''').fetchall()
        songs = []
        for row in rows:
            if row['analysis_id'] is None:
                raise ValueError(f"분석 데이터가 누락된 등록 음원: {row['song_id']}")
            analysis = json.loads(row['analysis_json'])
            analysis.update(analyzed=bool(row['analyzed']), analyzed_at=row['analyzed_at'],
                            bpm=row['bpm'], energy=row['energy'])
            song = {'id': row['song_id'], 'title': row['title'], 'artist': row['artist'],
                    'source_url': row['source_url'],
                    'audio': {'filename': row['audio_filename'], 'duration': row['duration'],
                              'format': row['audio_format']},
                    'analysis': analysis,
                    'highlight': json.loads(row['highlight_json']) if row['highlight_json'] is not None else None,
                    'review_status': row['review_status']}
            for key in ('playback_modes', 'playback_durations'):
                if row[key + '_json'] is not None:
                    song[key] = json.loads(row[key + '_json'])
            songs.append(song)
        return {'version': 1, 'songs': songs}


def load_playlists(db_path, connection=None):
    with read_connection(db_path, connection) as db:
        playlists = []
        for row in db.execute('SELECT * FROM playlists ORDER BY rowid'):
            playlists.append({'id': row['playlist_id'], 'name': row['name'],
                              'description': row['description'], 'created_at': row['created_at'],
                              'updated_at': row['updated_at'], 'song_ids': [r[0] for r in db.execute(
                                  'SELECT song_id FROM playlist_songs WHERE playlist_id = ? ORDER BY position',
                                  (row['playlist_id'],))]})
        return {'version': 1, 'playlists': playlists}


def load_id_counters(db_path, connection=None):
    with read_connection(db_path, connection) as db:
        return {'version': 1, **{f'last_{kind}_id': db_manager._validate_counter(db, kind)
                                for kind in db_manager.COUNTER_TARGETS}}


def insert_request(db, request):
    db.execute(f'INSERT INTO requests ({", ".join(REQUEST_COLUMNS)}) VALUES ({", ".join("?" for _ in REQUEST_COLUMNS)})',
               tuple(request.get(key) for key in REQUEST_COLUMNS))


def update_request(db, request, expected):
    # 이전 스냅샷과 일치할 때만 해당 요청 한 행을 갱신함
    # NULL도 비교할 수 있도록 SQLite IS 연산자를 사용함
    columns = REQUEST_COLUMNS[1:]
    result = db.execute('UPDATE requests SET ' + ', '.join(f'{key} = ?' for key in columns)
                        + ' WHERE ' + ' AND '.join(f'{key} IS ?' for key in REQUEST_COLUMNS),
                        tuple(request.get(key) for key in columns)
                        + tuple(expected.get(key) for key in REQUEST_COLUMNS))
    return result.rowcount == 1


def insert_song(db, song):
    # 기존 분석 결과를 임의로 수정하지 않고 개별 컬럼과 JSON 컬럼에 저장함
    audio = song['audio']
    db.execute('''INSERT INTO songs(song_id,title,artist,source_url,audio_filename,duration,audio_format,review_status)
                  VALUES (?,?,?,?,?,?,?,?)''',
               (song['id'], song['title'], song['artist'], song['source_url'], audio['filename'],
                audio['duration'], audio['format'], song['review_status']))
    db.execute('''INSERT INTO audio_analysis(song_id,analyzed,analyzed_at,bpm,energy,analysis_json,
                  highlight_json,playback_modes_json,playback_durations_json) VALUES (?,?,?,?,?,?,?,?,?)''',
               (song['id'], *_analysis_values(song)))


def _analysis_values(song):
    # 신규 등록과 재분석이 동일한 형식으로 분석 결과를 직렬화한다.
    analysis = song['analysis']
    extracted = ('analyzed', 'analyzed_at', 'bpm', 'energy')
    def encode(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    return (int(analysis['analyzed']), analysis['analyzed_at'], analysis['bpm'], analysis['energy'],
            encode({k: v for k, v in analysis.items() if k not in extracted}), encode(song['highlight']),
            encode(song['playback_modes']) if 'playback_modes' in song else None,
            encode(song['playback_durations']) if 'playback_durations' in song else None)


def update_analysis(db, song):
    # 음원 및 수록 관계를 수정하지 않고 기존 분석 행만 갱신한다.
    result = db.execute('''UPDATE audio_analysis SET analyzed=?,analyzed_at=?,bpm=?,energy=?,analysis_json=?,
        highlight_json=?,playback_modes_json=?,playback_durations_json=? WHERE song_id=?''',
        (*_analysis_values(song), song['id']))
    if result.rowcount != 1:
        raise ValueError('갱신할 기존 분석 행이 없습니다.')


def delete_song(db, song_id):
    # 외래 키 CASCADE로 관련 분석, 신청, 수록곡을 삭제함
    db.execute('DELETE FROM songs WHERE song_id = ?', (song_id,))


def compact_playlist(db, playlist_id, updated_at):
    # 앞쪽 빈 순서부터 채우면 UNIQUE 제약조건과 충돌하지 않음
    rows = db.execute('SELECT item_id, position FROM playlist_songs WHERE playlist_id = ? ORDER BY position',
                      (playlist_id,)).fetchall()
    for position, row in enumerate(rows, 1):
        if row['position'] != position:
            db.execute('UPDATE playlist_songs SET position = ? WHERE item_id = ?', (position, row['item_id']))
    db.execute('UPDATE playlists SET updated_at = ? WHERE playlist_id = ?', (updated_at, playlist_id))
