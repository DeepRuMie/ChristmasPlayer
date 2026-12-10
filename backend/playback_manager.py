"""SQLite 재생 대기열 및 이력 관리. 실제 오디오 재생은 호출 계층에서 담당함."""
from datetime import datetime

from backend import database_manager as dm
from backend.playback_order import DEFAULT_POLICY, SongFeatures, recommend_order

DB_PATH = dm.DB_PATH
MODES = ('A', 'B', 'C')
TERMINAL = ('PLAYED', 'SKIPPED', 'ERROR')


class PlaybackError(ValueError):
    """재생 입력 오류."""


class PlaybackNotFoundError(PlaybackError):
    """목록 또는 재생 항목 없음."""


class PlaybackConflictError(PlaybackError):
    """재생 상태 또는 요청 시점 충돌."""


class PlaybackDataError(RuntimeError):
    """저장된 재생 상태 정합성 오류."""


def _now():
    return datetime.now().isoformat(timespec='microseconds')


def _require_playlist(db, playlist_id):
    if not isinstance(playlist_id, str) or not playlist_id.strip():
        raise PlaybackError('유효한 플레이리스트 ID가 필요합니다.')
    if db.execute('SELECT 1 FROM playlists WHERE playlist_id=?', (playlist_id,)).fetchone() is None:
        raise PlaybackNotFoundError('플레이리스트가 존재하지 않습니다.')


def _mode(value):
    if value not in MODES:
        raise PlaybackError('재생 모드는 A, B, C 중 하나여야 합니다.')
    return value


def _positive(value, label):
    if type(value) is not int or not 1 <= value <= 9223372036854775807:
        raise PlaybackError(f'{label}: 양의 정수가 필요합니다.')
    return value


def _waiting(db, playlist_id):
    rows = db.execute('''SELECT p.*, s.title, s.artist, a.energy, a.bpm
        FROM playback_items p JOIN songs s ON s.song_id=p.song_id
        LEFT JOIN audio_analysis a ON a.song_id=p.song_id
        WHERE p.playlist_id=? AND p.status='WAITING' ORDER BY p.position, p.playback_id''', (playlist_id,)).fetchall()
    if len({row['song_id'] for row in rows}) != len(rows):
        raise PlaybackDataError('대기열에 동일 음원이 중복되어 있습니다.')
    if [row['position'] for row in rows] != list(range(1, len(rows) + 1)):
        raise PlaybackDataError('대기열의 위치 번호가 연속적이지 않습니다.')
    return rows


def _current(db, playlist_id):
    rows = db.execute('''SELECT p.*, s.title, s.artist, a.energy, a.bpm
        FROM playback_items p JOIN songs s ON s.song_id=p.song_id
        LEFT JOIN audio_analysis a ON a.song_id=p.song_id
        WHERE p.playlist_id=? AND p.status='PLAYING' ''', (playlist_id,)).fetchall()
    if len(rows) > 1:
        raise PlaybackDataError('재생 중인 항목이 두 개 이상입니다.')
    return rows[0] if rows else None


def _history(db, playlist_id):
    # 재생 시작이 확인된 항목만 순서 판단에 사용함. 실제 시작되지 않은 항목은 제외함
    return db.execute('''SELECT p.*, s.title, s.artist, a.energy, a.bpm
        FROM playback_items p JOIN songs s ON s.song_id=p.song_id
        LEFT JOIN audio_analysis a ON a.song_id=p.song_id
        WHERE p.playlist_id=? AND p.status IN ('PLAYED','SKIPPED','ERROR')
        ORDER BY COALESCE(p.started_at, p.created_at), p.playback_id''', (playlist_id,)).fetchall()


def _serialize(row):
    if row is None:
        return None
    result = dict(row)
    result['is_locked'] = bool(result['is_locked'])
    return result


def _snapshot(db, playlist_id):
    current, waiting = _current(db, playlist_id), _waiting(db, playlist_id)
    if current and any(row['song_id'] == current['song_id'] for row in waiting):
        raise PlaybackDataError('현재 재생곡이 대기열에 중복되어 있습니다.')
    return {'playlist_id': playlist_id, 'current': _serialize(current),
            'waiting': [_serialize(row) for row in waiting]}


def _set_positions(db, playlist_id, ids):
    # 위치 번호는 대기곡에만 적용하며 종료된 이력의 위치는 변경하지 않음
    db.executemany("UPDATE playback_items SET position=? WHERE playlist_id=? AND status='WAITING' AND playback_id=?",
                   [(i, playlist_id, item_id) for i, item_id in enumerate(ids, 1)])


def _features(row):
    return SongFeatures(row['song_id'], row['energy'], row['bpm'], bool(row['is_locked']))


def _reorder(db, playlist_id, policy):
    waiting = _waiting(db, playlist_id)
    history = [row for row in _history(db, playlist_id) if row['started_at'] is not None]
    previous = _current(db, playlist_id) or (history[-1] if history else None)
    selected = recommend_order([_features(row) for row in waiting],
                               [row['song_id'] for row in history],
                               previous=_features(previous) if previous else None, policy=policy)
    ids = {row['song_id']: row['playback_id'] for row in waiting}
    _set_positions(db, playlist_id, [ids[song.song_id] for song in selected])


def _legacy_sync(db, playlist_id, playback_mode, policy, *, auto_order=True, eligible_song_ids=None):
    _require_playlist(db, playlist_id)
    if type(auto_order) is not bool:
        raise PlaybackError('자동 정렬 여부는 bool이어야 합니다.')
    current, waiting = _current(db, playlist_id), _waiting(db, playlist_id)
    # 수록 변경이나 재생 종료로 동기화할 때 기존의 다음 곡 모드를 임의로 A로 되돌리지 않음
    if playback_mode is None:
        history = _history(db, playlist_id) if not waiting and current is None else []
        playback_mode = (waiting[0]['playback_mode'] if waiting else current['playback_mode'] if current
                         else history[-1]['playback_mode'] if history else 'A')
    mode = _mode(playback_mode)
    # 분석 완료 음원만 대기 대상으로 등록함. MP3 존재 검증은 API 계층의 책임임
    members = [row[0] for row in db.execute('''SELECT p.song_id FROM playlist_songs p
        JOIN audio_analysis a ON a.song_id=p.song_id AND a.analyzed=1
        WHERE p.playlist_id=? ORDER BY p.position''', (playlist_id,))]
    if eligible_song_ids is not None:
        # API에서 확인한 실제 재생 가능한 파일의 음원 ID만 포함함
        eligible = set(eligible_song_ids)
        members = [song_id for song_id in members if song_id in eligible]
    member_set = set(members)
    current_song = current['song_id'] if current else None
    keep = [row for row in waiting if row['song_id'] in member_set and row['song_id'] != current_song]
    keep_ids = {row['playback_id'] for row in keep}
    # 목록에서 제거한 미재생 대기 항목은 삭제하며 실제 재생 이력은 유지함
    db.executemany("DELETE FROM playback_items WHERE playlist_id=? AND status='WAITING' AND playback_id=?",
                   [(playlist_id, row['playback_id']) for row in waiting if row['playback_id'] not in keep_ids])
    _set_positions(db, playlist_id, [row['playback_id'] for row in keep])
    known = {row['song_id'] for row in keep}
    position = len(keep)
    for song_id in members:
        if song_id == current_song or song_id in known:
            continue
        position += 1
        db.execute('''INSERT INTO playback_items(song_id,playlist_id,position,playback_mode,created_at)
                      VALUES (?,?,?,?,?)''', (song_id, playlist_id, position, mode, _now()))
    # 현재 재생 중인 모드는 변경하지 않고 이후 대기곡에만 적용함
    db.execute("UPDATE playback_items SET playback_mode=? WHERE playlist_id=? AND status='WAITING'", (mode, playlist_id))
    if auto_order:
        _reorder(db, playlist_id, policy)
    return _snapshot(db, playlist_id)


def _sync(db, playlist_id, playback_mode, policy, *, auto_order=True, eligible_song_ids=None):
    # 신규 제어를 활성화한 목록만 주기 정책을 적용한다. 기존 호출의 순환 재생 계약은 유지한다.
    from backend import playback_state as control
    if control.load(db, playlist_id) is not None:
        return control.sync(db, playlist_id, playback_mode, eligible_song_ids, policy=policy, auto_order=auto_order)
    return _legacy_sync(db, playlist_id, playback_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)


def get_queue(playlist_id, *, db_path=DB_PATH):
    """저장된 상태를 변경하지 않고 조회함."""
    with dm.transaction(db_path, immediate=False) as db:
        _require_playlist(db, playlist_id)
        return _snapshot(db, playlist_id)


def get_history(playlist_id, *, db_path=DB_PATH):
    """종료된 이력을 오래된 재생 시작 순으로 반환함."""
    with dm.transaction(db_path, immediate=False) as db:
        _require_playlist(db, playlist_id)
        return [_serialize(row) for row in _history(db, playlist_id)]


def sync_queue(playlist_id, playback_mode=None, *, policy=DEFAULT_POLICY, auto_order=True, eligible_song_ids=None, db_path=DB_PATH):
    """수록곡과 대기곡을 동기화하고 선택적으로 자동 순서를 적용함."""
    if type(auto_order) is not bool:
        raise PlaybackError('자동 정렬 여부는 bool이어야 합니다.')
    with dm.transaction(db_path) as db:
        return _sync(db, playlist_id, playback_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)


def sync_queue_in_transaction(db, playlist_id, playback_mode=None, *, policy=DEFAULT_POLICY, auto_order=True, eligible_song_ids=None):
    """호출자의 쓰기 트랜잭션에서 수록 변경과 함께 사용할 동기화 함수."""
    if not db.in_transaction:
        raise PlaybackError('활성 트랜잭션이 필요합니다.')
    if type(auto_order) is not bool:
        raise PlaybackError('자동 정렬 여부는 bool이어야 합니다.')
    return _sync(db, playlist_id, playback_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)


def _find_waiting(db, playlist_id, playback_id, expected_created_at=None):
    _positive(playback_id, '재생 항목 ID')
    row = next((row for row in _waiting(db, playlist_id) if row['playback_id'] == playback_id), None)
    if row is None:
        raise PlaybackNotFoundError('대기 중인 재생 항목이 존재하지 않습니다.')
    # 삭제된 SQLite 행 번호 재사용으로 인한 오래된 요청을 식별할 수 있음
    if expected_created_at is not None and row['created_at'] != expected_created_at:
        raise PlaybackConflictError('대기 항목이 변경되었습니다. 다시 조회하세요.')
    return row


def move_waiting(playlist_id, playback_id, position, *, expected_created_at=None, expected_revision=None, db_path=DB_PATH):
    """사용자가 직접 옮긴 항목만 잠그고 나머지는 이동에 따라 밀어냄."""
    _positive(position, '대기 위치')
    with dm.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        if expected_revision is not None:
            from backend import playback_state as control
            control.require(db, playlist_id, expected_revision)
        row = _find_waiting(db, playlist_id, playback_id, expected_created_at)
        before = _snapshot(db, playlist_id)
        ids = [item['playback_id'] for item in _waiting(db, playlist_id)]
        if position > len(ids):
            raise PlaybackError('대기 위치가 범위를 벗어났습니다.')
        if row['position'] == position:
            return _snapshot(db, playlist_id)
        ids.remove(row['playback_id'])
        ids.insert(position - 1, row['playback_id'])
        _set_positions(db, playlist_id, ids)
        db.execute('UPDATE playback_items SET is_locked=1 WHERE playback_id=?', (playback_id,))
        from backend import playback_state as control
        return control.queue_changed(db, playlist_id, before)


def set_locked(playlist_id, playback_id, is_locked, *, expected_created_at=None, expected_revision=None, db_path=DB_PATH):
    """대기 항목의 수동 고정 또는 해제. 재정렬은 별도 호출에서 수행함."""
    if type(is_locked) is not bool:
        raise PlaybackError('위치 고정 여부는 bool이어야 합니다.')
    with dm.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        if expected_revision is not None:
            from backend import playback_state as control
            control.require(db, playlist_id, expected_revision)
        _find_waiting(db, playlist_id, playback_id, expected_created_at)
        before = _snapshot(db, playlist_id)
        db.execute('UPDATE playback_items SET is_locked=? WHERE playback_id=?', (int(is_locked), playback_id))
        from backend import playback_state as control
        return control.queue_changed(db, playlist_id, before)


def _start(db, playlist_id, expected_playback_id, expected_created_at):
    if _current(db, playlist_id):
        raise PlaybackConflictError('이미 재생 중인 항목이 있습니다.')
    rows = _waiting(db, playlist_id)
    if expected_playback_id is not None:
        _positive(expected_playback_id, '예정 재생 항목 ID')
        if not rows or rows[0]['playback_id'] != expected_playback_id or (
                expected_created_at is not None and rows[0]['created_at'] != expected_created_at):
            raise PlaybackConflictError('다음 재생 항목이 변경되었습니다. 다시 조회하세요.')
    elif expected_created_at is not None:
        raise PlaybackError('생성 시각 확인에는 예정 재생 항목 ID가 필요합니다.')
    if not rows:
        return
    item_id = rows[0]['playback_id']
    db.execute("UPDATE playback_items SET status='PLAYING',playback_mode=?,started_at=?,is_locked=0 WHERE playback_id=?",
               (rows[0]['playback_mode'], _now(), item_id))
    # 소비된 슬롯을 제거하여 남은 고정곡도 상대적인 대기 순서대로 한 칸 당겨짐
    _set_positions(db, playlist_id, [row['playback_id'] for row in rows[1:]])


def start_next(playlist_id, playback_mode=None, *, expected_playback_id=None, expected_created_at=None,
               policy=DEFAULT_POLICY, auto_order=True, eligible_song_ids=None, db_path=DB_PATH):
    """재생 시작을 기록함. 오디오 시작을 확인한 호출자가 사용해야 함."""
    with dm.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        from backend import playback_state as control
        if control.load(db, playlist_id) is not None:
            return control.start(db, playlist_id, playback_mode, eligible_song_ids,
                                 expected_playback_id, expected_created_at, policy=policy, auto_order=auto_order)
        if _current(db, playlist_id):
            raise PlaybackConflictError('이미 재생 중인 항목이 있습니다.')
        _sync(db, playlist_id, playback_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)
        _start(db, playlist_id, expected_playback_id, expected_created_at)
        return _snapshot(db, playlist_id)


def _finish(db, playlist_id, playback_id, status, expected_created_at):
    _positive(playback_id, '재생 항목 ID')
    if status not in TERMINAL:
        raise PlaybackError('종료 상태는 PLAYED, SKIPPED, ERROR 중 하나여야 합니다.')
    current = _current(db, playlist_id)
    if current is None or current['playback_id'] != playback_id or (
            expected_created_at is not None and current['created_at'] != expected_created_at):
        raise PlaybackConflictError('현재 재생 항목이 변경되었습니다.')
    db.execute('UPDATE playback_items SET status=?,ended_at=?,is_locked=0 WHERE playback_id=?',
               (status, _now(), playback_id))


def finish_playback(playlist_id, playback_id, status='PLAYED', *, next_mode=None, expected_created_at=None,
                    policy=DEFAULT_POLICY, auto_order=True, eligible_song_ids=None, db_path=DB_PATH):
    """현재 곡의 종료를 기록하고 다음 대기곡을 갱신함. 자동 재생 시작은 하지 않음."""
    with dm.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        from backend import playback_state as control
        if control.load(db, playlist_id) is not None:
            return control.finish(db, playlist_id, playback_id, status, next_mode, expected_created_at,
                                  eligible_song_ids, policy=policy, auto_order=auto_order)
        _finish(db, playlist_id, playback_id, status, expected_created_at)
        return _sync(db, playlist_id, next_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)


def advance_playback(playlist_id, playback_id, next_playback_id, *, status='PLAYED', next_mode=None,
                     expected_created_at=None, next_created_at=None, policy=DEFAULT_POLICY,
                     auto_order=True, eligible_song_ids=None, db_path=DB_PATH):
    """기존 곡 종료와 예정곡 시작을 하나의 트랜잭션으로 기록함."""
    _positive(next_playback_id, '예정 재생 항목 ID')
    with dm.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        from backend import playback_state as control
        if control.load(db, playlist_id) is not None:
            current = _current(db, playlist_id)
            # 내부 호출의 선택적 생성 시각 형식도 유지한다. 공개 API에서는 필수 값이다.
            timestamp = expected_created_at if expected_created_at is not None else current['created_at'] if current else None
            target = next((r for r in _waiting(db, playlist_id) if r['playback_id'] == next_playback_id), None)
            next_timestamp = next_created_at if next_created_at is not None else target['created_at'] if target else None
            if current is None or target is None:
                raise PlaybackConflictError('현재 또는 예정 항목이 변경되었습니다.')
            return control.advance(db, playlist_id, None, eligible_song_ids,
                                   playback_id=playback_id, created_at=timestamp, natural=status == 'PLAYED',
                                   status=status, mode=next_mode, expected_next_id=next_playback_id,
                                   expected_next_at=next_timestamp, policy=policy, auto_order=auto_order)
        # 기존 재생 중 곡은 제외한 상태로 최신 수록 목록을 반영함
        _sync(db, playlist_id, next_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)
        _finish(db, playlist_id, playback_id, status, expected_created_at)
        _start(db, playlist_id, next_playback_id, next_created_at)
        # 실제 종료곡을 다시 후보에 포함하고 새 재생곡 기준으로 정렬함
        return _sync(db, playlist_id, next_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)


def recover_interrupted(playlist_id, *, next_mode=None, policy=DEFAULT_POLICY, auto_order=True, eligible_song_ids=None, db_path=DB_PATH):
    """실제 재생이 중단되었음이 확인된 경우에만 호출하여 오류 이력으로 종료함."""
    with dm.transaction(db_path) as db:
        _require_playlist(db, playlist_id)
        current = _current(db, playlist_id)
        if current:
            from backend import playback_state as control
            if control.load(db, playlist_id) is not None:
                return control.finish(db, playlist_id, current['playback_id'], 'ERROR', next_mode,
                                      current['created_at'], eligible_song_ids, policy=policy, auto_order=auto_order)
            _finish(db, playlist_id, current['playback_id'], 'ERROR', current['created_at'])
        return _sync(db, playlist_id, next_mode, policy, auto_order=auto_order, eligible_song_ids=eligible_song_ids)
