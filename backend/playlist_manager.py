"""플레이리스트 관리 및 재생 시간 산출 (API와 독립된 SQLite 관리 계층)."""
import json
import math
from datetime import datetime

from backend import database_manager as db_manager
from backend import data_repository

DB_PATH = db_manager.DB_PATH
MODES = ('A', 'B', 'C')
DEFAULT_PLAYLIST_NAME = '크리스마스 플레이리스트'
_UNSET = object()


class PlaylistError(ValueError):
    """플레이리스트 입력 및 관리 오류."""


class PlaylistNotFoundError(PlaylistError):
    """플레이리스트, 수록 항목 또는 등록 음원이 존재하지 않음."""


class PlaylistDuplicateError(PlaylistError):
    """이미 수록된 음원의 중복 추가 오류."""


class PlaylistDataError(RuntimeError):
    """저장된 데이터의 정합성 오류."""


def _now():
    return datetime.now().isoformat(timespec='seconds')


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise PlaylistError('플레이리스트 이름은 비어 있지 않은 문자열이어야 합니다.')
    return value.strip()


def _description(value):
    if value is not None and not isinstance(value, str):
        raise PlaylistError('설명은 문자열 또는 None이어야 합니다.')
    return value


def _identifier(value, label):
    if not isinstance(value, str) or not value.strip():
        raise PlaylistError(f'{label}은 비어 있지 않은 문자열이어야 합니다.')
    return value


def _positive_integer(value, label):
    if type(value) is not int or value < 1 or value > 9223372036854775807:
        raise PlaylistError(f'{label}은 SQLite 범위 내의 양의 정수여야 합니다.')
    return value


def _require_playlist(db, playlist_id):
    _identifier(playlist_id, '플레이리스트 ID')
    row = db.execute('SELECT * FROM playlists WHERE playlist_id = ?', (playlist_id,)).fetchone()
    if row is None:
        raise PlaylistNotFoundError(f'플레이리스트를 찾을 수 없습니다: {playlist_id}')
    return row


def _ordered_ids(db, playlist_id):
    rows = db.execute('SELECT item_id, position FROM playlist_songs WHERE playlist_id = ? ORDER BY position',
                      (playlist_id,)).fetchall()
    # 기존 순서가 손상되었으면 임의로 보정하지 않고 중단함
    if any(row['position'] != i for i, row in enumerate(rows, 1)):
        raise PlaylistDataError(f'수록곡 순서가 연속적이지 않습니다: {playlist_id}')
    return [row['item_id'] for row in rows]


def _touch(db, playlist_id):
    db.execute('UPDATE playlists SET updated_at = ? WHERE playlist_id = ?', (_now(), playlist_id))


def _set_order(db, playlist_id, item_ids):
    # 양의 임시 순서로 먼저 이동하여 UNIQUE(playlist_id, position) 충돌을 방지함
    max_position = db.execute('SELECT COALESCE(MAX(position), 0) FROM playlist_songs WHERE playlist_id = ?',
                              (playlist_id,)).fetchone()[0]
    if max_position:
        db.execute('UPDATE playlist_songs SET position = position + ? WHERE playlist_id = ?',
                   (max_position, playlist_id))
        db.executemany('UPDATE playlist_songs SET position = ? WHERE playlist_id = ? AND item_id = ?',
                       [(position, playlist_id, item_id) for position, item_id in enumerate(item_ids, 1)])


def _duration(value, label):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise PlaylistDataError(f'유효하지 않은 재생 시간: {label}')
    return float(value)


def _song_durations(row):
    # 신규 음원의 저장된 재생 시간을 그대로 사용하고, 기존 음원의 C만 원곡 길이로 대체함
    raw = row['playback_durations_json']
    durations = json.loads(raw) if raw is not None else None
    if durations is not None and not isinstance(durations, dict):
        raise PlaylistDataError(f'재생 시간 데이터 형식 오류: {row["song_id"]}')
    durations = durations or {}
    original = _duration(row['duration'], row['song_id'])
    result = {mode: _duration(durations.get(mode), f'{row["song_id"]}/{mode}') for mode in MODES}
    if result['C'] is None:
        result['C'] = original
    return result


def _items(db, playlist_id=None):
    # 큰 비트 배열과 분석 JSON 전체를 읽지 않고 필요한 메타데이터만 조회함
    sql = '''SELECT p.playlist_id, p.item_id, p.song_id, p.position, p.added_at,
                    s.title, s.artist, s.duration, s.review_status,
                    a.analyzed, a.playback_durations_json
             FROM playlist_songs p JOIN songs s ON s.song_id = p.song_id
             LEFT JOIN audio_analysis a ON a.song_id = s.song_id'''
    params = ()
    if playlist_id is not None:
        sql += ' WHERE p.playlist_id = ?'
        params = (playlist_id,)
    sql += ' ORDER BY p.playlist_id, p.position'
    grouped = {}
    for row in db.execute(sql, params):
        items = grouped.setdefault(row['playlist_id'], [])
        if row['position'] != len(items) + 1:
            raise PlaylistDataError(f'수록곡 순서가 연속적이지 않습니다: {row["playlist_id"]}')
        items.append({'item_id': row['item_id'], 'song_id': row['song_id'], 'position': row['position'],
                      'added_at': row['added_at'], 'title': row['title'], 'artist': row['artist'],
                      'duration': row['duration'], 'review_status': row['review_status'],
                      'analyzed': bool(row['analyzed']), 'playback_durations': _song_durations(row)})
    return grouped


def _duration_summary(items):
    # 미확정 곡이 하나라도 있으면 전체 재생 시간은 None으로 반환함
    # 알려진 부분합은 별도로 제공함
    totals, known, missing = {}, {}, {}
    for mode in MODES:
        values = [item['playback_durations'][mode] for item in items]
        missing[mode] = sum(value is None for value in values)
        known[mode] = round(math.fsum(value for value in values if value is not None), 6)
        totals[mode] = None if missing[mode] else known[mode]
    return {'playback_durations': totals, 'known_playback_durations': known,
            'missing_duration_counts': missing}


def _serialize(row, items, *, detail):
    result = {'id': row['playlist_id'], 'name': row['name'], 'description': row['description'],
              'created_at': row['created_at'], 'updated_at': row['updated_at'],
              'song_count': len(items), **_duration_summary(items)}
    if detail:
        result.update(song_ids=[item['song_id'] for item in items], items=items)
    return result


def _detail(db, playlist_id):
    row = _require_playlist(db, playlist_id)
    return _serialize(row, _items(db, playlist_id).get(playlist_id, []), detail=True)


def create_playlist(name, description=None, *, db_path=DB_PATH):
    """빈 플레이리스트를 생성하고 상세 정보를 반환함."""
    name, description = _name(name), _description(description)
    # ID 발급 트랜잭션과 등록 트랜잭션을 분리하여 기존 ID 정책을 유지함
    playlist_id = db_manager.generate_id('playlist', db_path)
    with db_manager.transaction(db_path) as db:
        now = _now()
        db.execute('INSERT INTO playlists(playlist_id,name,description,created_at,updated_at) VALUES (?,?,?,?,?)',
                   (playlist_id, name, description, now, now))
        return _detail(db, playlist_id)


def _single_playlist_id(db):
    rows = db.execute('SELECT playlist_id FROM playlists ORDER BY rowid LIMIT 2').fetchall()
    if len(rows) > 1:
        raise PlaylistDataError('기본 플레이리스트를 선택할 수 없습니다. 기존 목록이 두 개 이상입니다.')
    return rows[0]['playlist_id'] if rows else None


def get_or_create_default_playlist(*, db_path=DB_PATH):
    """기존 단일 목록을 사용하고 없을 때만 기본 목록을 생성함."""
    with db_manager.transaction(db_path, immediate=False) as db:
        playlist_id = _single_playlist_id(db)
        if playlist_id is not None:
            return _detail(db, playlist_id)
    # 기존 ID 발급 정책을 지키며, 쓰기 잠금 안에서 재확인하여 동시 생성을 차단함
    candidate = db_manager.generate_id('playlist', db_path)
    with db_manager.transaction(db_path) as db:
        playlist_id = _single_playlist_id(db)
        if playlist_id is None:
            playlist_id = candidate
            now = _now()
            db.execute('INSERT INTO playlists(playlist_id,name,description,created_at,updated_at) VALUES (?,?,?,?,?)',
                       (playlist_id, DEFAULT_PLAYLIST_NAME, None, now, now))
        return _detail(db, playlist_id)


def get_available_songs(playlist_id, *, db_path=DB_PATH):
    """분석 완료된 등록곡 중 해당 목록에 없는 곡만 반환함."""
    with db_manager.transaction(db_path, immediate=False) as db:
        _require_playlist(db, playlist_id)
        rows = db.execute('''SELECT s.song_id, s.title, s.artist, s.source_url, s.duration, s.review_status,
                                      a.playback_durations_json
                               FROM songs s JOIN audio_analysis a ON s.song_id = a.song_id
                               WHERE a.analyzed = 1 AND NOT EXISTS (
                                   SELECT 1 FROM playlist_songs p WHERE p.playlist_id = ? AND p.song_id = s.song_id
                               ) ORDER BY s.rowid''', (playlist_id,)).fetchall()
        songs = [{'id': row['song_id'], 'title': row['title'], 'artist': row['artist'],
                  'source_url': row['source_url'], 'duration': row['duration'], 'review_status': row['review_status'],
                  'analyzed': True, 'playback_durations': _song_durations(row)} for row in rows]
        return {'version': 1, 'total': len(songs), 'songs': songs}


def get_playlists(*, db_path=DB_PATH):
    """플레이리스트 목록과 각 목록의 재생 시간 요약을 반환함."""
    with db_manager.transaction(db_path, immediate=False) as db:
        rows = db.execute('SELECT * FROM playlists ORDER BY rowid').fetchall()
        grouped = _items(db)
        return {'version': 1, 'total': len(rows), 'playlists': [
            _serialize(row, grouped.get(row['playlist_id'], []), detail=False) for row in rows]}


def get_playlist(playlist_id, *, db_path=DB_PATH):
    """플레이리스트 상세 및 순서대로 정렬된 수록 항목을 반환함."""
    with db_manager.transaction(db_path, immediate=False) as db:
        return _detail(db, playlist_id)


def update_playlist(playlist_id, *, name=_UNSET, description=_UNSET, db_path=DB_PATH):
    """이름과 설명을 부분 수정함. None인 설명은 기존 설명을 제거함."""
    if name is not _UNSET:
        name = _name(name)
    if description is not _UNSET:
        description = _description(description)
    with db_manager.transaction(db_path) as db:
        row = _require_playlist(db, playlist_id)
        new_name = row['name'] if name is _UNSET else name
        new_description = row['description'] if description is _UNSET else description
        if (new_name, new_description) != (row['name'], row['description']):
            db.execute('UPDATE playlists SET name = ?, description = ?, updated_at = ? WHERE playlist_id = ?',
                       (new_name, new_description, _now(), playlist_id))
        return _detail(db, playlist_id)


def delete_playlist(playlist_id, *, db_path=DB_PATH):
    """플레이리스트와 수록 관계만 삭제하고 음원 및 재생 이력은 유지함."""
    with db_manager.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        count = db.execute('SELECT COUNT(*) FROM playlist_songs WHERE playlist_id = ?', (playlist_id,)).fetchone()[0]
        db.execute('DELETE FROM playlists WHERE playlist_id = ?', (playlist_id,))
        return {'playlist_id': playlist_id, 'deleted_item_count': count}


def add_song_in_transaction(db, playlist_id, song_id, position=None):
    """호출자가 소유한 쓰기 트랜잭션에서 수록함. 커밋은 호출자가 담당함."""
    _identifier(song_id, '음원 ID')
    if position is not None:
        _positive_integer(position, '수록 위치')
    _require_playlist(db, playlist_id)
    if db.execute('SELECT 1 FROM songs WHERE song_id = ?', (song_id,)).fetchone() is None:
        raise PlaylistNotFoundError(f'등록 음원을 찾을 수 없습니다: {song_id}')
    if db.execute('SELECT 1 FROM playlist_songs WHERE playlist_id = ? AND song_id = ?',
                  (playlist_id, song_id)).fetchone() is not None:
        raise PlaylistDuplicateError(f'이미 플레이리스트에 수록된 음원입니다: {song_id}')
    item_ids = _ordered_ids(db, playlist_id)
    last = len(item_ids) + 1
    position = last if position is None else position
    if position > last:
        raise PlaylistError(f'수록 위치는 1~{last} 범위여야 합니다.')
    cursor = db.execute('INSERT INTO playlist_songs(playlist_id,song_id,position,added_at) VALUES (?,?,?,?)',
                        (playlist_id, song_id, last, _now()))
    item_id = cursor.lastrowid
    if position != last:
        item_ids.insert(position - 1, item_id)
        _set_order(db, playlist_id, item_ids)
    _touch(db, playlist_id)
    return item_id


def add_song(playlist_id, song_id, position=None, *, db_path=DB_PATH):
    """등록곡을 추가함. 위치 생략 시 마지막에 추가하며 중복 수록을 차단함."""
    with db_manager.transaction(db_path) as db:
        add_song_in_transaction(db, playlist_id, song_id, position)
        return _detail(db, playlist_id)


def remove_song_in_transaction(db, playlist_id, item_id):
    """호출자 트랜잭션에서 수록 항목 제거 및 위치 정리."""
    _positive_integer(item_id, '수록 항목 ID')
    _require_playlist(db, playlist_id)
    if item_id not in _ordered_ids(db, playlist_id):
        raise PlaylistNotFoundError(f'해당 플레이리스트의 수록 항목을 찾을 수 없습니다: {item_id}')
    db.execute('DELETE FROM playlist_songs WHERE playlist_id = ? AND item_id = ?', (playlist_id, item_id))
    data_repository.compact_playlist(db, playlist_id, _now())
    return _detail(db, playlist_id)


def remove_song(playlist_id, item_id, *, db_path=DB_PATH):
    """특정 수록 항목만 제거하고 순서를 정리함. 실제 음원은 삭제하지 않음."""
    with db_manager.transaction(db_path) as db:
        return remove_song_in_transaction(db, playlist_id, item_id)


def move_song(playlist_id, item_id, position, *, db_path=DB_PATH):
    """특정 수록 항목을 지정된 최종 위치로 이동함."""
    _positive_integer(item_id, '수록 항목 ID')
    _positive_integer(position, '수록 위치')
    with db_manager.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        item_ids = _ordered_ids(db, playlist_id)
        if item_id not in item_ids:
            raise PlaylistNotFoundError(f'해당 플레이리스트의 수록 항목을 찾을 수 없습니다: {item_id}')
        if position > len(item_ids):
            raise PlaylistError(f'수록 위치는 1~{len(item_ids)} 범위여야 합니다.')
        if item_ids.index(item_id) != position - 1:
            item_ids.remove(item_id)
            item_ids.insert(position - 1, item_id)
            _set_order(db, playlist_id, item_ids)
            _touch(db, playlist_id)
        return _detail(db, playlist_id)


def reorder_songs(playlist_id, item_ids, *, db_path=DB_PATH):
    """현재 수록 항목 전체의 ID 배열을 받아 순서를 일괄 변경함."""
    if not isinstance(item_ids, (list, tuple)):
        raise PlaylistError('수록 항목 ID 배열이 필요합니다.')
    item_ids = list(item_ids)
    for item_id in item_ids:
        _positive_integer(item_id, '수록 항목 ID')
    if len(set(item_ids)) != len(item_ids):
        raise PlaylistError('순서 배열에 중복 수록 항목 ID가 있습니다.')
    with db_manager.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        current = _ordered_ids(db, playlist_id)
        if set(current) != set(item_ids):
            raise PlaylistError('현재 수록 항목 전체의 ID가 정확히 한 번씩 포함되어야 합니다.')
        if current != item_ids:
            _set_order(db, playlist_id, item_ids)
            _touch(db, playlist_id)
        return _detail(db, playlist_id)


def get_playback_durations(playlist_id, *, db_path=DB_PATH):
    """모드별 전체 시간, 알려진 부분합, 미확정 수록 항목 수를 반환함."""
    with db_manager.transaction(db_path, immediate=False) as db:
        _require_playlist(db, playlist_id)
        return _duration_summary(_items(db, playlist_id).get(playlist_id, []))
