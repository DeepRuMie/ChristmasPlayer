"""재생 제어 상태 및 탐색 경로. 기존 대기열과 이력을 동일 트랜잭션에서 관리한다."""
import copy
import json
import random

from backend import playback_manager as pm
from backend import smart_playback_order as smart

DEFAULT_SETTINGS = {'shuffle_enabled': False, 'repeat_mode': 'none'}
REPEATS = ('none', 'all', 'one')
JSON_FIELDS = {'settings': 'settings_json', 'cycle_song_ids': 'cycle_song_ids_json',
               'cycle_consumed': 'cycle_consumed_json', 'navigation': 'navigation_json'}


def _settings(value):
    # 알려진 필드는 엄격하게 검사하고 향후 추가된 저장 설정은 보존한다.
    if not isinstance(value, dict):
        raise pm.PlaybackDataError('저장된 재생 설정 형식 오류')
    result = {**DEFAULT_SETTINGS, **value}
    if type(result['shuffle_enabled']) is not bool or result['repeat_mode'] not in REPEATS:
        raise pm.PlaybackDataError('저장된 재생 설정 값 오류')
    return result


def load(db, pid):
    row = db.execute('SELECT * FROM playback_state WHERE playlist_id=?', (pid,)).fetchone()
    if row is None:
        return None
    state = dict(row)
    try:
        for key, column in JSON_FIELDS.items():
            state[key] = json.loads(state.pop(column))
        state['settings'] = _settings(state['settings'])
        for key in ('cycle_song_ids', 'cycle_consumed', 'navigation'):
            values = state[key]
            if not isinstance(values, list) or any(not isinstance(x, str) or not x for x in values):
                raise ValueError
        if any(len(state[k]) != len(set(state[k])) for k in ('cycle_song_ids', 'cycle_consumed')):
            raise ValueError
        if not set(state['cycle_consumed']) <= set(state['cycle_song_ids']):
            raise ValueError
        if not (-1 <= state['navigation_cursor'] < len(state['navigation'])):
            raise ValueError
        if state['navigation'] and state['navigation_cursor'] == -1:
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise pm.PlaybackDataError('저장된 재생 주기 또는 탐색 경로 형식 오류') from exc
    return state


def _legacy_mode(db, pid):
    waiting, current = pm._waiting(db, pid), pm._current(db, pid)
    history = pm._history(db, pid) if not waiting and current is None else []
    return waiting[0]['playback_mode'] if waiting else current['playback_mode'] if current else history[-1]['playback_mode'] if history else 'A'


def _new(db, pid):
    current = pm._current(db, pid)
    return {'playlist_id': pid, 'selected_mode': _legacy_mode(db, pid), 'settings': dict(DEFAULT_SETTINGS),
            'cycle_id': 0, 'cycle_status': 'inactive', 'cycle_song_ids': [], 'cycle_consumed': [],
            'navigation': [current['song_id']] if current else [], 'navigation_cursor': 0 if current else -1,
            'state_revision': 0, 'updated_at': pm._now()}


def _save(db, state, old, before, *, force=False):
    # 동일한 동기화 요청은 상태 번호를 불필요하게 증가시키지 않는다.
    after = pm._snapshot(db, state['playlist_id'])
    pin = state['settings'].get('_current_analysis_pin')
    current = after['current']
    if pin and (not current or (pin['playback_id'], pin['created_at']) != (current['playback_id'], current['created_at'])):
        state['settings'].pop('_current_analysis_pin', None)
    if old is not None and state == old and before == after and not force:
        return after
    state['state_revision'] += 1
    state['updated_at'] = pm._now()
    columns = ['playlist_id', 'selected_mode', 'cycle_id', 'cycle_status', 'navigation_cursor', 'state_revision', 'updated_at']
    values = [state[k] for k in columns]
    for key, column in JSON_FIELDS.items():
        columns.append(column)
        values.append(json.dumps(state[key], ensure_ascii=False, allow_nan=False, separators=(',', ':')))
    db.execute(f"INSERT INTO playback_state({','.join(columns)}) VALUES ({','.join('?' for _ in values)}) "
               f"ON CONFLICT(playlist_id) DO UPDATE SET {','.join(c+'=excluded.'+c for c in columns[1:])}", values)
    return after


def _members(db, pid, eligible=None):
    # 수록 여부와 현재 파일 가용성을 분리한다. 보관곡은 항상 제외한다.
    members = [r[0] for r in db.execute('SELECT song_id FROM playlist_songs WHERE playlist_id=? ORDER BY position', (pid,))]
    valid = {r[0] for r in db.execute('SELECT song_id FROM audio_analysis WHERE analyzed=1')}
    if eligible is not None:
        valid &= set(eligible)
    return members, [sid for sid in members if sid in valid]


def _check_revision(state, revision):
    if revision is not None and revision != state['state_revision']:
        raise pm.PlaybackConflictError('재생 상태가 변경되었습니다. 다시 조회하세요.')


def require(db, pid, revision=None):
    pm._require_playlist(db, pid)
    state = load(db, pid)
    if state is None:
        raise pm.PlaybackConflictError('먼저 재생 설정 API로 신규 재생 제어를 활성화하세요.')
    _check_revision(state, revision)
    return state


def _check_current(db, pid, playback_id, created_at):
    current = pm._current(db, pid)
    if (playback_id is None) != (created_at is None):
        raise pm.PlaybackError('현재 재생 항목 ID와 생성 시각을 함께 지정하세요.')
    if current is None:
        if playback_id is not None:
            raise pm.PlaybackConflictError('현재 재생 항목이 변경되었습니다.')
    elif current['playback_id'] != playback_id or current['created_at'] != created_at:
        raise pm.PlaybackConflictError('현재 재생 항목이 변경되었습니다.')
    return current


def _normalize_rotation(state, current_sid):
    # 이전 버전의 완료곡 선두 배치를 현재 주기를 리셋하지 않고 끝으로 옮긴다.
    if state['settings'].get('_rotation_version') != 1:
        consumed = set(state['cycle_consumed'])
        order = state['cycle_song_ids']
        state['cycle_song_ids'] = [x for x in order if x not in consumed] + [x for x in order if x in consumed]
        state['settings']['_rotation_version'] = 1


def _c_queue(db, state, eligible, *, reorder=None, avoid=None):
    pid = state['playlist_id']
    current = pm._current(db, pid)
    current_sid = current['song_id'] if current else None
    _normalize_rotation(state, current_sid)
    members, valid = _members(db, pid, eligible)
    member_set, valid_set = set(members), set(valid)
    # 제거된 수록곡은 주기에서 제외하며 실제 재생 이력은 그대로 둔다.
    state['cycle_song_ids'] = [sid for sid in state['cycle_song_ids'] if sid in member_set]
    state['cycle_consumed'] = [sid for sid in state['cycle_consumed'] if sid in member_set]
    locks = state['settings'].get('_rotation_locks', [])
    state['settings']['_rotation_locks'] = [sid for sid in locks if sid in member_set]
    known = set(state['cycle_song_ids'])
    state['cycle_song_ids'] += [sid for sid in members if sid not in known]
    if current_sid in member_set and current_sid not in state['cycle_consumed']:
        state['cycle_consumed'].append(current_sid)
    consumed = set(state['cycle_consumed'])
    desired = [sid for sid in state['cycle_song_ids'] if sid in valid_set and sid not in consumed and sid != current_sid]
    desired_set = set(desired)
    waiting = pm._waiting(db, pid)
    keep = [r for r in waiting if r['song_id'] in desired_set]
    keep_ids = {r['playback_id'] for r in keep}
    for r in waiting:
        if r['is_locked'] and r['song_id'] in member_set and r['song_id'] not in valid_set:
            if r['song_id'] not in state['settings']['_rotation_locks']:
                state['settings']['_rotation_locks'].append(r['song_id'])
    db.executemany("DELETE FROM playback_items WHERE playback_id=? AND status='WAITING'",
                   [(r['playback_id'],) for r in waiting if r['playback_id'] not in keep_ids])
    pm._set_positions(db, pid, [r['playback_id'] for r in keep])
    kept = {r['song_id'] for r in keep}
    pos = len(keep)
    for sid in desired:
        if sid not in kept:
            pos += 1
            db.execute('INSERT INTO playback_items(song_id,playlist_id,position,playback_mode,created_at) VALUES (?,?,?,?,?)',
                       (sid, pid, pos, 'C', pm._now()))
            if sid in state['settings']['_rotation_locks']:
                db.execute("UPDATE playback_items SET is_locked=1 WHERE playlist_id=? AND song_id=? AND status='WAITING'", (pid, sid))
    db.execute("UPDATE playback_items SET playback_mode='C' WHERE playlist_id=? AND status='WAITING'", (pid,))
    rows = list(pm._waiting(db, pid))
    if reorder is not None:
        free = [r for r in rows if not r['is_locked']]
        if reorder == 'shuffle':
            random.SystemRandom().shuffle(free)
        elif reorder in ('membership', 'unshuffle'):
            order = members if reorder == 'unshuffle' else state['cycle_song_ids']
            ranks = {sid: i for i, sid in enumerate(order)}
            free.sort(key=lambda r: ranks[r['song_id']])
        else:
            raise pm.PlaybackDataError('알 수 없는 정렬 정책')
        it = iter(free)
        rows = [r if r['is_locked'] else next(it) for r in rows]
        # 셔플 주기 시작 시 직전 곡을 피하되 고정 슬롯은 이동시키지 않는다.
        if reorder == 'shuffle' and len(rows) > 1 and rows[0]['song_id'] == avoid and not rows[0]['is_locked']:
            idx = next((i for i, r in enumerate(rows[1:], 1) if not r['is_locked'] and r['song_id'] != avoid), None)
            if idx is not None:
                rows[0], rows[idx] = rows[idx], rows[0]
        pm._set_positions(db, pid, [r['playback_id'] for r in rows])
    else:
        # 복원된 곡과 수동 이동을 포함해 전체 순환 순서에서 다음 후보만 추출한다.
        ranks = {sid: i for i, sid in enumerate(state['cycle_song_ids'])}
        rows.sort(key=lambda r: ranks[r['song_id']])
        pm._set_positions(db, pid, [r['playback_id'] for r in rows])
    # 완료곡과 누락곡의 위치를 잃지 않고 실제 대기곡 슬롯만 갱신한다.
    ordered = [r['song_id'] for r in rows]
    _merge_waiting_order(state, ordered)
    if current is not None or ordered:
        state['cycle_status'] = 'active'
    elif state['cycle_status'] != 'inactive':
        state['cycle_status'] = 'ended' if members else 'idle'


def _merge_waiting_order(state, ordered):
    slots = set(ordered)
    values = iter(ordered)
    state['cycle_song_ids'] = [next(values) if sid in slots else sid for sid in state['cycle_song_ids']]


def _rotate_finished(state, current):
    # 실제로 떠나는 곡만 목록 끝으로 이동한다. 한 곡 반복은 호출하지 않는다.
    if current is not None and state['selected_mode'] == 'C':
        sid = current['song_id']
        _normalize_rotation(state, sid)
        if sid in state['cycle_song_ids']:
            state['cycle_song_ids'].remove(sid)
            state['cycle_song_ids'].append(sid)


def _new_cycle(db, state, eligible, *, avoid=None, rotate_current=False):
    pid = state['playlist_id']
    members, _ = _members(db, pid, eligible)
    current = pm._current(db, pid)
    sid = current['song_id'] if current else None
    if not rotate_current:
        prior = [x for x in state['cycle_song_ids'] if x in members]
        members = prior + [x for x in members if x not in prior]
    if rotate_current and sid in members:
        index = members.index(sid)
        members = members[index + 1:] + members[:index + 1]
    state['settings']['_rotation_version'] = 1
    state['cycle_id'] += 1
    state['cycle_status'] = 'active' if members or current else 'idle'
    state['cycle_song_ids'] = members
    state['cycle_consumed'] = [sid] if sid in members else []
    _c_queue(db, state, eligible, reorder='shuffle' if state['settings']['shuffle_enabled'] else 'membership', avoid=avoid)


def _apply(db, state, mode, eligible, *, policy=pm.DEFAULT_POLICY, auto_order=True, shuffle_changed=False, force_smart=False, defer_smart=False):
    prev = state['selected_mode']
    if mode is not None:
        state['selected_mode'] = pm._mode(mode)
    if state['selected_mode'] == 'C':
        state['settings'].pop(smart.STATE_KEY, None)
        if prev != 'C' or state['cycle_status'] == 'inactive':
            _new_cycle(db, state, eligible, rotate_current=True)
        elif shuffle_changed:
            # 셔플 해제 시 남은 비고정곡만 수록 순서로 돌린다.
            _c_queue(db, state, eligible, reorder='shuffle' if state['settings']['shuffle_enabled'] else 'unshuffle')
        else:
            _c_queue(db, state, eligible)
    else:
        state['cycle_status'] = 'inactive'
        state['cycle_song_ids'] = []
        state['cycle_consumed'] = []
        state['settings'].pop('_rotation_locks', None)
        state['settings'].pop('_rotation_version', None)
        if type(auto_order) is not bool:
            raise pm.PlaybackError('자동 정렬 여부는 bool이어야 합니다.')
        pm._legacy_sync(db, state['playlist_id'], state['selected_mode'], policy,
                        auto_order=False, eligible_song_ids=eligible)
        # 이미 예약한 다음 곡이 있는 첫 전환에서는 신규 경로 생성을 전환 이후로 미룬다.
        if not defer_smart:
            smart.sync_queue(db, pm, state, force=force_smart, auto_order=auto_order)


def sync(db, pid, mode, eligible, *, policy=pm.DEFAULT_POLICY, auto_order=True):
    old = require(db, pid)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    _apply(db, state, mode, eligible, policy=policy, auto_order=auto_order)
    return _save(db, state, old, before)


def replace_queue_membership(db, pid, eligible):
    # 현재 항목과 재생 이력을 보존하며 새 수록 목록으로 대기열 및 순환 상태를 초기화한다.
    old = load(db, pid)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old) if old else _new(db, pid)
    current = before['current']
    # 삭제 시 SQLite가 항목 ID를 재사용할 수 있으므로 기존 대기 항목을 가능한 한 유지한다.
    db.execute("UPDATE playback_items SET is_locked=0 WHERE playlist_id=? AND status='WAITING'",(pid,))
    sid = current['song_id'] if current else None
    state['navigation'] = [sid] if sid else []
    state['navigation_cursor'] = 0 if sid else -1
    state['cycle_song_ids'] = []
    state['cycle_consumed'] = []
    state['cycle_status'] = 'inactive'
    state['settings'].pop('_rotation_locks',None)
    state['settings'].pop(smart.STATE_KEY,None)
    if state['selected_mode'] == 'C':
        _new_cycle(db,state,eligible)
    else:
        # 기존 자동 정렬 정책을 사용하며 명시적으로 새 순서를 계산한다.
        _apply(db,state,None,eligible,force_smart=True)
    return _save(db,state,old,before,force=True)


def sync_after_missing_song(db, pid, song_id, eligible, before):
    # 삭제된 음원에 대한 이전/다음 탐색 및 순환 고정 참조를 함께 제거한다.
    old = require(db, pid)
    state = copy.deepcopy(old)
    cursor = state['navigation_cursor']
    path = state['navigation']
    remaining = [sid for sid in path if sid != song_id]
    preceding = sum(sid != song_id for sid in path[:cursor + 1])
    state['navigation'] = remaining
    state['navigation_cursor'] = max(0, preceding - 1) if remaining else -1
    _apply(db, state, None, eligible)
    return _save(db, state, old, before, force=True)


def configure(db, pid, revision, eligible, *, selected_mode=None, shuffle_enabled=None, repeat_mode=None):
    pm._require_playlist(db, pid)
    old = load(db, pid)
    state = copy.deepcopy(old) if old else _new(db, pid)
    _check_revision(state, revision)
    before = pm._snapshot(db, pid)
    old_shuffle = state['settings']['shuffle_enabled']
    if shuffle_enabled is not None:
        if type(shuffle_enabled) is not bool:
            raise pm.PlaybackError('셔플 설정은 bool이어야 합니다.')
        state['settings']['shuffle_enabled'] = shuffle_enabled
    if repeat_mode is not None:
        if repeat_mode not in REPEATS:
            raise pm.PlaybackError('잘못된 반복 설정입니다.')
        state['settings']['repeat_mode'] = repeat_mode
    _apply(db, state, selected_mode, eligible, shuffle_changed=old_shuffle != state['settings']['shuffle_enabled'])
    return _save(db, state, old, before)


def _nav_target(state, eligible, step, current_sid=None):
    valid = set(eligible)
    cursor = state['navigation_cursor'] + step
    while 0 <= cursor < len(state['navigation']):
        sid = state['navigation'][cursor]
        if sid in valid and sid != current_sid:
            return cursor, sid
        cursor += step
    return None, None


def _record_navigation(state, sid, cursor=None):
    if cursor is not None:
        state['navigation_cursor'] = cursor
        return
    # 동일곡 반복은 실제 이력에는 매번 추가하되 탐색 경로에 연속 중복시키지 않는다.
    path = state['navigation'][:state['navigation_cursor'] + 1]
    if not path or path[-1] != sid:
        path.append(sid)
    state['navigation'] = path
    state['navigation_cursor'] = len(path) - 1


def _begin(db, state, sid, eligible, *, cursor=None):
    pid = state['playlist_id']
    if sid not in eligible:
        raise pm.PlaybackConflictError('선택한 곡은 현재 재생 가능한 수록곡이 아닙니다.')
    if pm._current(db, pid):
        raise pm.PlaybackConflictError('이미 재생 중인 항목이 있습니다.')
    rows = pm._waiting(db, pid)
    row = next((r for r in rows if r['song_id'] == sid), None)
    now = pm._now()
    if row is None:
        # 완료곡/반복곡은 과거 이력 행을 수정하지 않고 새 재생 행을 생성한다.
        db.execute("""INSERT INTO playback_items(song_id,playlist_id,position,status,playback_mode,created_at,started_at,is_locked)
                   VALUES (?,?,1,'PLAYING',?,?,?,0)""", (sid, pid, state['selected_mode'], now, now))
    else:
        db.execute("UPDATE playback_items SET status='PLAYING',playback_mode=?,started_at=?,is_locked=0 WHERE playback_id=?",
                   (state['selected_mode'], now, row['playback_id']))
        pm._set_positions(db, pid, [r['playback_id'] for r in rows if r['playback_id'] != row['playback_id']])
    _record_navigation(state, sid, cursor)
    if '_rotation_locks' in state['settings']:
        state['settings']['_rotation_locks'] = [x for x in state['settings']['_rotation_locks'] if x != sid]
    if state['selected_mode'] == 'C':
        if sid not in state['cycle_song_ids']:
            state['cycle_song_ids'].append(sid)
        if sid not in state['cycle_consumed']:
            state['cycle_consumed'].append(sid)
        state['cycle_status'] = 'active'


def _check_target(db, pid, sid, expected_id, expected_at, *, required=False):
    if (expected_id is None) != (expected_at is None):
        raise pm.PlaybackError('선택 항목 ID와 생성 시각을 함께 지정하세요.')
    row = next((r for r in pm._waiting(db, pid) if r['song_id'] == sid), None)
    if expected_id is not None:
        if row is None or row['playback_id'] != expected_id or row['created_at'] != expected_at:
            raise pm.PlaybackConflictError('선택 또는 예정 대기 항목이 변경되었습니다.')
    elif required and row is not None:
        raise pm.PlaybackError('대기곡 선택에는 재생 항목 ID와 생성 시각이 필요합니다.')


def select(db, pid, revision, eligible, *, song_id, playback_id, created_at, target_playback_id=None, target_created_at=None):
    old = require(db, pid, revision)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    current = _check_current(db, pid, playback_id, created_at)
    _, valid = _members(db, pid, eligible)
    if song_id not in valid:
        raise pm.PlaybackConflictError('선택한 곡은 현재 재생 가능한 수록곡이 아닙니다.')
    _check_target(db, pid, song_id, target_playback_id, target_created_at, required=True)
    if current and current['song_id'] == song_id:
        return before
    if current:
        _rotate_finished(state, current)
        pm._finish(db, pid, current['playback_id'], 'SKIPPED', current['created_at'])
    _begin(db, state, song_id, valid)
    # 직접 선택한 곡을 기준으로 순환 경로를 새로 계산한다.
    _apply(db, state, None, eligible, force_smart=True)
    return _save(db, state, old, before)


def previous(db, pid, revision, eligible, *, playback_id, created_at):
    old = require(db, pid, revision)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    current = _check_current(db, pid, playback_id, created_at)
    _, valid = _members(db, pid, eligible)
    # 커서가 가리키는 곡보다 앞선 탐색 항목으로 이동한다.
    cursor, sid = _nav_target(state, valid, -1, current['song_id'] if current else None)
    if sid is None:
        return before
    if current:
        _rotate_finished(state, current)
        pm._finish(db, pid, current['playback_id'], 'SKIPPED', current['created_at'])
    _begin(db, state, sid, valid, cursor=cursor)
    _apply(db, state, None, eligible)
    return _save(db, state, old, before)


def advance(db, pid, revision, eligible, *, playback_id, created_at, natural=False, status=None,
            mode=None, expected_next_id=None, expected_next_at=None, policy=pm.DEFAULT_POLICY, auto_order=True):
    old = require(db, pid, revision)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    current = _check_current(db, pid, playback_id, created_at)
    if natural and current is None:
        raise pm.PlaybackConflictError('자연 종료할 현재곡이 없습니다.')
    if status is not None and status not in pm.TERMINAL:
        raise pm.PlaybackError('잘못된 종료 상태입니다.')
    defer_smart = (expected_next_id is not None and smart.valid_plan(state) is None
                   and state['selected_mode'] in ('A', 'B'))
    _apply(db, state, mode, eligible, policy=policy, auto_order=auto_order, defer_smart=defer_smart)
    _, valid = _members(db, pid, eligible)
    current_sid = current['song_id'] if current else None
    mode = state['selected_mode']
    repeat = state['settings']['repeat_mode']
    # 오류 종료에는 한 곡 반복을 적용하지 않는다.
    repeat_current = (natural and status in (None, 'PLAYED') and mode == 'C' and repeat == 'one'
                      and current is not None and current['playback_mode'] == 'C' and current_sid in valid)
    cursor, sid = (state['navigation_cursor'], current_sid) if repeat_current else _nav_target(state, valid, 1, current_sid)
    if sid is None:
        waiting = pm._waiting(db, pid)
        sid = waiting[0]['song_id'] if waiting else None
    # 기존 advance API의 예정 항목 식별자와 실제 정책상 다음 곡이 일치해야 한다.
    if expected_next_id is not None or expected_next_at is not None:
        if sid is None:
            raise pm.PlaybackConflictError('예정 다음 곡이 없습니다.')
        _check_target(db, pid, sid, expected_next_id, expected_next_at, required=True)
    if current:
        if not repeat_current:
            _rotate_finished(state, current)
        pm._finish(db, pid, current['playback_id'], status or ('PLAYED' if natural else 'SKIPPED'), current['created_at'])
    if sid is None and valid:
        if mode != 'C':
            # A/B에서 한 곡만 수록된 경우 종료 후 새 대기 행을 생성한다.
            _apply(db, state, None, eligible, policy=policy, auto_order=auto_order)
            rows = pm._waiting(db, pid)
            sid = rows[0]['song_id'] if rows else None
        elif not natural or repeat == 'all':
            _new_cycle(db, state, eligible, avoid=current_sid or _last_song(db, pid))
            rows = pm._waiting(db, pid)
            sid = rows[0]['song_id'] if rows else None
    if sid is not None:
        _begin(db, state, sid, valid, cursor=cursor)
    _apply(db, state, None, eligible, policy=policy, auto_order=auto_order)
    return _save(db, state, old, before)


def _last_song(db, pid):
    history = [r for r in pm._history(db, pid) if r['started_at'] is not None]
    return history[-1]['song_id'] if history else None


def restart(db, pid, revision, eligible, *, playback_id=None, created_at=None):
    old = require(db, pid, revision)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    current = _check_current(db, pid, playback_id, created_at)
    if current is not None:
        raise pm.PlaybackConflictError('재생 중에는 새 주기를 시작할 수 없습니다.')
    if state['selected_mode'] == 'C':
        if state['cycle_status'] == 'active' and pm._waiting(db, pid):
            raise pm.PlaybackConflictError('기존 주기의 대기곡을 먼저 재생하세요.')
        _new_cycle(db, state, eligible, avoid=_last_song(db, pid))
    else:
        _apply(db, state, None, eligible)
    rows = pm._waiting(db, pid)
    if rows:
        _, valid = _members(db, pid, eligible)
        _begin(db, state, rows[0]['song_id'], valid)
    _apply(db, state, None, eligible)
    return _save(db, state, old, before)


def start(db, pid, mode, eligible, expected_id, expected_at, *, policy=pm.DEFAULT_POLICY, auto_order=True):
    old = require(db, pid)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    if pm._current(db, pid):
        raise pm.PlaybackConflictError('이미 재생 중인 항목이 있습니다.')
    defer_smart = (expected_id is not None and smart.valid_plan(state) is None
                   and state['selected_mode'] in ('A', 'B'))
    _apply(db, state, mode, eligible, policy=policy, auto_order=auto_order, defer_smart=defer_smart)
    rows = pm._waiting(db, pid)
    if expected_id is not None and (not rows or rows[0]['playback_id'] != expected_id or
                                    (expected_at is not None and rows[0]['created_at'] != expected_at)):
        raise pm.PlaybackConflictError('다음 재생 항목이 변경되었습니다. 다시 조회하세요.')
    if rows:
        _, valid = _members(db, pid, eligible)
        _begin(db, state, rows[0]['song_id'], valid)
    _apply(db, state, None, eligible, policy=policy, auto_order=auto_order)
    return _save(db, state, old, before)


def finish(db, pid, playback_id, status, mode, expected_at, eligible, *, policy=pm.DEFAULT_POLICY, auto_order=True):
    old = require(db, pid)
    before = pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    # 모드 변경은 종료 전 적용해 현재곡의 새 C 주기 소비 여부를 보존한다.
    _apply(db, state, mode, eligible, policy=policy, auto_order=auto_order)
    _rotate_finished(state, pm._current(db, pid))
    pm._finish(db, pid, playback_id, status, expected_at)
    _apply(db, state, None, eligible, policy=policy, auto_order=auto_order)
    return _save(db, state, old, before)


def queue_changed(db, pid, before):
    old = load(db, pid)
    if old is None:
        return pm._snapshot(db, pid)
    state = copy.deepcopy(old)
    if state['selected_mode'] == 'C':
        ordered = [r['song_id'] for r in pm._waiting(db, pid)]
        current = pm._current(db, pid)
        _normalize_rotation(state, current['song_id'] if current else None)
        _merge_waiting_order(state, ordered)
        # 기존 대기곡 고정 해제 시 내부 순환 고정도 함께 해제한다.
        locks = state['settings'].get('_rotation_locks', [])
        unlocked = {r['song_id'] for r in pm._waiting(db, pid) if not r['is_locked']}
        state['settings']['_rotation_locks'] = [sid for sid in locks if sid not in unlocked]
    else:
        # 드래그로 지정한 실제 순서를 저장하며 자동 재정렬하지 않는다.
        smart.remember(db, pm, state)
    return _save(db, state, old, before)


def view(db, pid, eligible):
    state = load(db, pid)
    active = state is not None
    state = state or _new(db, pid)
    current = pm._current(db, pid)
    current_sid = current['song_id'] if current else None
    _, valid = _members(db, pid, eligible)
    _, previous_sid = _nav_target(state, valid, -1, current_sid)
    _, forward_sid = _nav_target(state, valid, 1, current_sid)
    waiting = pm._waiting(db, pid)
    completed = [sid for sid in state['cycle_consumed'] if sid != current_sid and sid in valid] if state['selected_mode'] == 'C' else []
    return {'managed': active, 'settings': {**{k: v for k, v in state['settings'].items() if k not in ('_rotation_locks', '_rotation_version', '_current_analysis_pin', smart.STATE_KEY)}, 'selected_mode': state['selected_mode']},
            'state_revision': state['state_revision'],
            'cycle': {'id': state['cycle_id'], 'status': state['cycle_status'], 'total': len(state['cycle_song_ids']),
                      'consumed': len(state['cycle_consumed']), 'remaining': len(waiting) if state['selected_mode'] == 'C' else 0},
            'completed_song_ids': completed,
            'navigation': {'can_previous': previous_sid is not None, 'can_forward': forward_sid is not None,
                           'previous_song_id': previous_sid, 'forward_song_id': forward_sid}}


def rotation_view(db, pid, eligible):
    # 화면용 목록은 수록 관계를 기준으로 하며 완료곡을 별도 분리하지 않는다.
    state = load(db, pid)
    if state is None or state['selected_mode'] != 'C':
        return None
    current = pm._current(db, pid)
    current_sid = current['song_id'] if current else None
    _normalize_rotation(state, current_sid)
    rows = {r['song_id']: dict(r) for r in db.execute('''SELECT p.song_id,p.item_id AS playlist_item_id,s.title,s.artist
        FROM playlist_songs p JOIN songs s ON s.song_id=p.song_id WHERE p.playlist_id=? ORDER BY p.position''', (pid,))}
    waiting = {r['song_id']: r for r in pm._waiting(db, pid)}
    order = [sid for sid in state['cycle_song_ids'] if sid in rows]
    order += [sid for sid in rows if sid not in order]
    locks = state['settings'].get('_rotation_locks', [])
    result = []
    for sid in order:
        if sid == current_sid:
            continue
        row = waiting.get(sid)
        result.append({**rows[sid], 'position': len(result)+1,
                       'playback_id': row['playback_id'] if row else None,
                       'created_at': row['created_at'] if row else None,
                       'is_locked': bool(row['is_locked']) if row else sid in locks,
                       'audio_available': sid in eligible,
                       'audio_url': f'/api/songs/{sid}/audio', 'cover_url': f'/api/songs/{sid}/cover'})
    return result


def move_rotation(db, pid, revision, eligible, sid, position):
    old = require(db, pid, revision)
    if old['selected_mode'] != 'C':
        raise pm.PlaybackConflictError('원곡 모드에서만 통합 목록을 이동할 수 있습니다.')
    state = copy.deepcopy(old)
    before = pm._snapshot(db, pid)
    _c_queue(db, state, eligible)
    current = pm._current(db, pid)
    current_sid = current['song_id'] if current else None
    order = [x for x in state['cycle_song_ids'] if x != current_sid]
    if sid not in order:
        raise pm.PlaybackConflictError('이동 가능한 수록곡이 아닙니다.')
    pm._positive(position, '순환 위치')
    if position > len(order):
        raise pm.PlaybackError('순환 위치가 범위를 벗어났습니다.')
    if order.index(sid) != position - 1:
        order.remove(sid)
        order.insert(position-1, sid)
        state['cycle_song_ids'] = ([current_sid] if current_sid in state['cycle_song_ids'] else []) + order
        locks = state['settings'].setdefault('_rotation_locks', [])
        if sid not in locks:
            locks.append(sid)
        db.execute("UPDATE playback_items SET is_locked=1 WHERE playlist_id=? AND song_id=? AND status='WAITING'", (pid, sid))
        _c_queue(db, state, eligible)
    return _save(db, state, old, before)


def lock_rotation(db, pid, revision, eligible, sid, is_locked):
    old = require(db, pid, revision)
    if old['selected_mode'] != 'C':
        raise pm.PlaybackConflictError('원곡 모드에서만 통합 목록을 고정할 수 있습니다.')
    state = copy.deepcopy(old)
    before = pm._snapshot(db, pid)
    _c_queue(db, state, eligible)
    current = pm._current(db, pid)
    if sid not in state['cycle_song_ids'] or (current and current['song_id'] == sid):
        raise pm.PlaybackConflictError('고정 가능한 수록곡이 아닙니다.')
    locks = state['settings'].setdefault('_rotation_locks', [])
    if is_locked and sid not in locks:
        locks.append(sid)
    elif not is_locked and sid in locks:
        locks.remove(sid)
    db.execute("UPDATE playback_items SET is_locked=? WHERE playlist_id=? AND song_id=? AND status='WAITING'", (int(is_locked), pid, sid))
    return _save(db, state, old, before)
