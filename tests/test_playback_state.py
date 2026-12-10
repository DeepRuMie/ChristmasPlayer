"""신규 재생 제어 정책 및 스키마 확장 검증. 운영 DB 및 외부 서버에는 접근하지 않는다."""
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database_manager as dm, main, playback_state as control, playback_manager as pm
import test_playback_api


class PlaybackStateTests(unittest.TestCase):
    # 기존 테스트를 상속해 중복 실행하지 않고 임시 환경과 API 호출 도우미만 재사용한다.
    setUp = test_playback_api.PlaybackApiTests.setUp
    api = test_playback_api.PlaybackApiTests.api
    make_song = test_playback_api.PlaybackApiTests.make_song
    queue = test_playback_api.PlaybackApiTests.queue
    start = test_playback_api.PlaybackApiTests.start
    history = test_playback_api.PlaybackApiTests.history
    identity = staticmethod(test_playback_api.PlaybackApiTests.identity)
    sync = test_playback_api.PlaybackApiTests.sync

    def settings(self, **kwargs):
        rev = self.api('GET', '/api/playback/settings')['state_revision']
        return self.api('PATCH', '/api/playback/settings', {'expected_revision': rev, **kwargs})

    def payload(self, state=None):
        state = state if state is not None else self.queue()
        row = state['current']
        return {'expected_revision': state['state_revision'], 'playback_id': row['playback_id'] if row else None,
                'created_at': row['created_at'] if row else None}

    def action(self, action, *, state=None, expected=200, **kwargs):
        return self.api('POST', '/api/playback/' + action, {**self.payload(state), **kwargs}, expected)

    def choose(self, sid, state=None, expected=200):
        state = state if state is not None else self.queue()
        row = next((r for r in state['waiting'] if r['song_id'] == sid), None)
        return self.action('select', state=state, expected=expected, song_id=sid,
                           target_playback_id=row['playback_id'] if row else None, target_created_at=row['created_at'] if row else None)

    def waiting(self, state=None):
        return [r['song_id'] for r in (state if state is not None else self.queue())['waiting']]

    def members(self):
        return self.api('GET', '/api/playlist')['playlist']['song_ids']

    def dump(self):
        with dm.transaction(self.db, immediate=False) as db:
            return list(db.iterdump())

    def test_v4_upgrade_preserves_all_original_rows(self):
        self.make_song(); self.make_song(); self.make_song()
        state = self.start()
        current, target = state['current'], state['waiting'][0]
        state = self.api('POST', '/api/playback/advance', {**self.identity(current),
            'next_playback_id': target['playback_id'], 'next_created_at': target['created_at']})
        row = state['waiting'][-1]
        self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/lock", {**{'created_at': row['created_at']}, 'is_locked': True})
        with dm.transaction(self.db) as db:
            db.execute('DROP TABLE playback_state')
            db.execute('PRAGMA user_version=4')
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            before = {name: [tuple(r) for r in db.execute(f'SELECT * FROM {name}')] for name in tables}
        dm.initialize_database(self.db); dm.initialize_database(self.db)
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM playback_state').fetchone()[0], 0)
            for name, rows in before.items():
                self.assertEqual([tuple(r) for r in db.execute(f'SELECT * FROM {name}')], rows)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertFalse(self.api('GET', '/api/playback/settings')['managed'])

    def test_v4_upgrade_rolls_back_on_invalid_counter(self):
        self.make_song()
        with dm.transaction(self.db) as db:
            db.execute('DROP TABLE playback_state')
            db.execute('PRAGMA user_version=4')
            db.execute("UPDATE id_counters SET last_id=0 WHERE entity_type='song'")
        before = self.dump()
        with self.assertRaises(RuntimeError):
            dm.initialize_database(self.db)
        self.assertEqual(self.dump(), before)
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 4)

    def test_activation_is_explicit_and_idempotent(self):
        self.make_song(); self.make_song()
        before = self.dump()
        s = self.api('GET', '/api/playback/settings')
        self.assertFalse(s['managed']); self.assertEqual(s['state_revision'], 0)
        self.assertEqual(self.dump(), before)
        q = self.settings(selected_mode='A')
        self.assertTrue(q['managed']); self.assertEqual(q['state_revision'], 1)
        self.assertEqual(self.settings(selected_mode='A'), q)
        self.assertEqual(self.sync(), q)

    def test_json_defaults_and_unknown_settings_survive(self):
        self.settings()
        with dm.transaction(self.db) as db:
            db.execute('UPDATE playback_state SET settings_json=?', (json.dumps({'future': {'threshold': 2}}),))
        s = self.api('GET', '/api/playback/settings')
        self.assertEqual(s['settings']['repeat_mode'], 'none')
        self.assertFalse(s['settings']['shuffle_enabled'])
        self.assertEqual(self.settings(repeat_mode='all')['settings']['future'], {'threshold': 2})
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(json.loads(db.execute('SELECT settings_json FROM playback_state').fetchone()[0])['future'], {'threshold': 2})

    def test_invalid_settings_and_stale_revision(self):
        s = self.settings()
        before = self.dump()
        self.api('PATCH', '/api/playback/settings', {'expected_revision': 0, 'selected_mode': 'C'}, 409)
        self.api('PATCH', '/api/playback/settings', {'expected_revision': s['state_revision'], 'repeat_mode': 'bad'}, 422)
        self.api('PATCH', '/api/playback/settings', {'expected_revision': s['state_revision'], 'shuffle_enabled': 1}, 422)
        self.assertEqual(self.dump(), before)

    def test_select_arbitrary_atomic_preserves_members_and_locks(self):
        a,b,c,d = [self.make_song() for _ in range(4)]
        self.settings(); self.start()
        row = next(r for r in self.queue()['waiting'] if r['song_id'] == b)
        self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/lock", {'created_at': row['created_at'], 'is_locked': True})
        before = self.queue()
        after = self.choose(d)
        self.assertEqual(after['current']['song_id'], d)
        self.assertEqual(self.members(), [a,b,c,d])
        self.assertEqual(self.history()[0]['song_id'], a)
        self.assertEqual(self.history()[0]['status'], 'SKIPPED')
        locked = next(r for r in after['waiting'] if r['song_id'] == b)
        self.assertEqual(locked['playback_id'], row['playback_id']); self.assertTrue(locked['is_locked'])
        self.assertEqual(locked['position'], row['position'])
        self.choose(c, state=before, expected=409)
        self.assertEqual(self.queue(), after)

    def test_select_invalid_identity_and_rollback(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(); self.start()
        before = self.dump(); state = self.queue(); target = state['waiting'][0]
        self.action('select', song_id=b, target_playback_id=target['playback_id'], target_created_at='stale', expected=409)
        self.action('select', song_id=b, expected=400)
        with patch.object(control, '_begin', side_effect=sqlite3.OperationalError('모의 오류')):
            self.choose(b, expected=500)
        self.assertEqual(self.dump(), before)

    def test_missing_and_archived_target_rejected(self):
        a = self.make_song(); b = self.make_song(add=False); c = self.make_song(audio=False, add=False)
        self.settings(); self.start()
        before = self.dump()
        self.choose(b, expected=409); self.choose(c, expected=409)
        self.assertEqual(self.dump(), before)

    def test_navigation_backward_forward_and_history(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(); self.choose(a); self.choose(b); self.choose(c)
        self.assertEqual(self.action('previous')['current']['song_id'], b)
        self.assertEqual(self.action('previous')['current']['song_id'], a)
        self.assertFalse(self.queue()['navigation']['can_previous'])
        self.assertEqual(self.action('previous')['current']['song_id'], a)
        self.assertEqual(self.action('next')['current']['song_id'], b)
        self.assertEqual(self.action('next')['current']['song_id'], c)
        self.assertEqual([r['song_id'] for r in self.history()], [a,b,c,b,a,b])
        self.assertEqual(len({r['playback_id'] for r in self.history()}), 6)
        self.assertFalse(self.queue()['navigation']['can_forward'])

    def test_direct_selection_branches_navigation(self):
        a,b,c,d = [self.make_song() for _ in range(4)]
        self.settings(); self.choose(a); self.choose(b); self.choose(c); self.action('previous')
        self.choose(d)
        self.assertFalse(self.queue()['navigation']['can_forward'])
        self.assertEqual(self.action('previous')['current']['song_id'], b)
        self.assertEqual(self.action('next')['current']['song_id'], d)
        self.assertIn(c, [r['song_id'] for r in self.history()])

    def test_navigation_skips_removed_and_missing_tracks(self):
        a,b,c,d = [self.make_song() for _ in range(4)]
        self.settings(); self.choose(a); self.choose(b); self.choose(c); self.choose(d)
        row = next(r for r in self.queue()['waiting'] if r['song_id'] == c)
        self.api('DELETE', f"/api/playlist/songs/{row['playlist_item_id']}")
        (self.audio / f'{b}_테스트.mp3').unlink()
        self.assertEqual(self.action('previous')['current']['song_id'], a)
        self.assertEqual(self.action('next')['current']['song_id'], d)
        self.assertNotIn(c, self.members())

    def test_c_no_repeat_stops_and_restarts(self):
        a,b,c = [self.make_song() for _ in range(3)]
        q = self.settings(selected_mode='C')
        self.assertEqual(self.waiting(q), [a,b,c])
        first_cycle = q['cycle']['id']
        self.start(); self.action('next', natural=True); self.action('next', natural=True)
        ended = self.action('next', natural=True)
        self.assertIsNone(ended['current']); self.assertEqual(ended['waiting'], [])
        self.assertEqual(ended['cycle']['status'], 'ended')
        self.assertEqual(ended['completed_song_ids'], [a,b,c])
        self.assertEqual(self.members(), [a,b,c]); self.assertEqual(len(self.history()), 3)
        self.assertEqual(self.sync(), ended)
        restarted = self.action('restart')
        self.assertEqual(restarted['current']['song_id'], a)
        self.assertEqual(restarted['cycle']['id'], first_cycle+1)
        self.assertEqual(restarted['completed_song_ids'], [])

    def test_c_all_repeat_completes_full_cycle(self):
        a,b,c = [self.make_song() for _ in range(3)]
        s = self.settings(selected_mode='C', repeat_mode='all')
        cycle = s['cycle']['id']; self.start()
        self.assertEqual(self.action('next', natural=True)['current']['song_id'], b)
        self.assertEqual(self.waiting(), [c])
        self.assertEqual(self.action('next', natural=True)['current']['song_id'], c)
        after = self.action('next', natural=True)
        self.assertEqual(after['current']['song_id'], a)
        self.assertEqual(after['cycle']['id'], cycle+1)
        self.assertEqual(self.waiting(), [b,c]); self.assertEqual(len(self.history()), 3)

    def test_c_one_repeat_new_history_and_manual_next(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='C', repeat_mode='one'); q = self.start()
        after = self.action('next', natural=True)
        self.assertEqual(after['current']['song_id'], a)
        self.assertNotEqual(after['current']['playback_id'], q['current']['playback_id'])
        self.assertEqual(self.history()[0]['status'], 'PLAYED')
        self.assertFalse(after['navigation']['can_previous'])
        self.assertEqual(self.action('next')['current']['song_id'], b)
        self.assertEqual(self.action('next')['current']['song_id'], a)
        self.assertEqual(self.queue()['cycle']['id'], 2)

    def test_c_repeat_one_after_previous_keeps_forward(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start(); self.action('next'); self.action('next')
        self.action('previous'); self.settings(repeat_mode='one')
        q = self.action('next', natural=True)
        self.assertEqual(q['current']['song_id'], b)
        self.assertEqual(q['navigation']['forward_song_id'], c)
        self.assertEqual(self.action('next')['current']['song_id'], c)

    def test_manual_next_last_and_stopped_restarts(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='C'); self.start(); self.action('next')
        q = self.action('next'); self.assertEqual(q['current']['song_id'], a); self.assertEqual(q['cycle']['id'], 2)
        self.action('next', natural=True); self.action('next', natural=True)
        self.assertIsNone(self.queue()['current'])
        q = self.action('next'); self.assertEqual(q['current']['song_id'], a); self.assertEqual(q['cycle']['id'], 3)

    def test_c_completed_selection_does_not_reset_cycle(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start(); self.action('next')
        cycle = self.queue()['cycle']['id']; self.choose(a)
        self.assertEqual(self.queue()['cycle']['id'], cycle)
        self.assertEqual(self.waiting(), [c]); self.assertEqual(self.queue()['completed_song_ids'], [b])
        self.assertEqual(self.action('next')['current']['song_id'], c)
        self.assertEqual(self.members(), [a,b,c])

    def test_c_mode_entry_reentry_and_archive_preserved(self):
        a,b,c,d = [self.make_song() for _ in range(4)]
        self.settings(); self.choose(b)
        row = next(r for r in self.queue()['waiting'] if r['song_id'] == d)
        self.api('DELETE', f"/api/playlist/songs/{row['playlist_item_id']}")
        before = self.queue()['current']
        q = self.settings(selected_mode='C', repeat_mode='one')
        self.assertEqual(q['current'], before)
        self.assertEqual(self.waiting(q), [c,a]); self.assertEqual(q['cycle']['id'], 1)
        # 현재 A곡 종료에 C 한 곡 반복을 적용하지 않는다.
        q = self.action('next', natural=True)
        self.assertEqual(q['current']['song_id'], c); self.assertEqual(q['current']['playback_mode'], 'C')
        q = self.settings(selected_mode='B')
        self.assertEqual(q['current']['playback_mode'], 'C')
        self.assertEqual(set(self.waiting(q)), {a,b})
        q = self.settings(selected_mode='C')
        self.assertEqual(q['cycle']['id'], 2); self.assertEqual(q['current']['song_id'], c)
        self.assertEqual(set(self.waiting(q)), {a,b}); self.assertEqual(self.members(), [a,b,c])
        self.assertEqual(self.api('GET', '/api/playlist/available')['songs'][0]['id'], d)

    def test_ab_ignores_c_settings_and_requeues(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='B', shuffle_enabled=True, repeat_mode='one'); self.start()
        q = self.action('next', natural=True)
        self.assertEqual(q['current']['song_id'], b); self.assertEqual(self.waiting(q), [a])
        q = self.action('next', natural=True)
        self.assertEqual(q['current']['song_id'], a); self.assertEqual(q['current']['playback_mode'], 'B')
        self.assertEqual(q['cycle']['status'], 'inactive')

    def test_c_shuffle_keeps_lock_and_is_not_repeated_on_sync(self):
        songs = [self.make_song() for _ in range(5)]
        self.settings(selected_mode='C')
        row = self.queue()['waiting'][3]
        q = self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/position", {'position': 2, 'created_at': row['created_at']})
        self.assertTrue(q['waiting'][1]['is_locked'])
        q = self.settings(shuffle_enabled=True)
        self.assertEqual(q['waiting'][1]['song_id'], row['song_id']); self.assertTrue(q['waiting'][1]['is_locked'])
        self.assertEqual(self.sync(), q)
        self.assertEqual(self.settings(shuffle_enabled=True), q)
        q = self.settings(shuffle_enabled=False)
        self.assertEqual(q['waiting'][1]['song_id'], row['song_id'])
        self.assertEqual([r['song_id'] for r in q['waiting'] if not r['is_locked']], [s for s in songs if s != row['song_id']])

    def test_c_shuffle_new_cycle_avoids_last_when_possible(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='C', shuffle_enabled=True, repeat_mode='all'); self.start(); self.action('next', natural=True)
        for _ in range(8):
            last = self.queue()['current']['song_id']; q = self.action('next', natural=True)
            self.assertNotEqual(q['current']['song_id'], last)
        self.assertEqual(set(self.members()), {a,b})

    def test_c_add_remove_restore_updates_current_cycle(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start(); self.action('next')
        pid = self.queue()['cycle']['id']
        item = next(r for r in self.api('GET', '/api/playlist')['playlist']['items'] if r['song_id'] == a)
        self.api('DELETE', f"/api/playlist/songs/{item['item_id']}")
        self.assertEqual(self.queue()['completed_song_ids'], [])
        self.assertNotIn(a, self.members())
        d = self.make_song()
        self.assertEqual(self.waiting(), [c,d])
        self.api('POST', '/api/playlist/restore-all')
        self.assertEqual(self.waiting(), [c,d,a]); self.assertEqual(self.queue()['cycle']['id'], pid)
        self.assertEqual(len(self.history()), 1)

    def test_remove_current_does_not_restore_it_on_mode_change(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='C', repeat_mode='one'); self.start()
        row = self.queue()['current']
        self.api('DELETE', f"/api/playlist/songs/{row['playlist_item_id']}")
        self.assertEqual(self.queue()['current']['song_id'], a)
        self.assertIsNone(self.queue()['current']['playlist_item_id'])
        self.settings(selected_mode='A'); self.settings(selected_mode='C')
        self.assertEqual(self.action('next', natural=True)['current']['song_id'], b)
        self.assertEqual(self.members(), [b])

    def test_state_persistence_and_previous_after_reopen(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='C', repeat_mode='all', shuffle_enabled=True)
        self.choose(a); self.choose(b); before = self.queue()
        dm.initialize_database(self.db)
        self.assertEqual(self.queue(), before)
        self.assertEqual(self.action('previous')['current']['song_id'], a)
        self.assertEqual(self.action('next')['current']['song_id'], b)

    def test_legacy_events_respect_managed_state(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); q = self.start(); current,target = q['current'],q['waiting'][0]
        q = self.api('POST', '/api/playback/advance', {**self.identity(current), 'next_playback_id': target['playback_id'], 'next_created_at': target['created_at']})
        self.assertEqual(q['current']['song_id'], b); self.assertEqual(self.waiting(q), [c])
        q = self.api('POST', '/api/playback/finish', self.identity(q['current']))
        self.assertIsNone(q['current']); self.assertEqual(self.waiting(q), [c])
        q = self.start(); self.assertEqual(q['current']['song_id'], c)
        q = self.api('POST', '/api/playback/finish', self.identity(q['current']))
        self.assertEqual(q['cycle']['status'], 'ended'); self.assertEqual(self.sync(), q)

    def test_stale_next_and_current_identity_rollback(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='C'); s = self.start(); target = s['waiting'][0]
        before = self.dump()
        self.action('next', natural=True, next_playback_id=target['playback_id'], next_created_at='stale', expected=409)
        self.api('POST', '/api/playback/next', {**self.payload(s), 'created_at':'stale'}, 409)
        self.assertEqual(self.dump(), before)
        self.action('next', natural=True, next_playback_id=target['playback_id'], next_created_at=target['created_at'])
        self.action('next', state=s, expected=409)

    def test_empty_single_and_error(self):
        self.settings(selected_mode='C')
        q = self.action('next'); self.assertIsNone(q['current'])
        self.action('next', natural=True, expected=409)
        a = self.make_song(); self.settings(repeat_mode='one'); self.start()
        q = self.action('next', natural=True, status='ERROR')
        self.assertIsNone(q['current']); self.assertEqual(self.history()[0]['status'], 'ERROR')
        q = self.action('restart'); self.assertEqual(q['current']['song_id'], a)
        q = self.action('next'); self.assertEqual(q['current']['song_id'], a)

    def test_snapshot_contains_new_fields_and_legacy_contract(self):
        a = self.make_song(); self.settings(selected_mode='C'); self.start()
        s = self.api('GET', '/api/playback/snapshot')
        self.assertEqual(s['schema_version'], 1)
        self.assertEqual(s['queue'], self.queue()); self.assertEqual(s['playlist']['song_ids'], [a])
        self.assertTrue(s['queue']['managed']); self.assertIn('navigation', s['queue'])
        self.assertEqual(s['songs'][0]['analysis']['structure']['beats'], [.2,.7])

    def test_restart_rejects_active_or_stale_request(self):
        self.make_song(); self.make_song(); self.settings(selected_mode='C')
        self.action('restart', expected=409); q = self.start()
        before = self.dump(); self.action('restart', expected=409)
        self.assertEqual(self.dump(), before)

    def test_queue_revision_guards_move_and_lock(self):
        self.make_song(); self.make_song(); self.make_song()
        q = self.settings(selected_mode='C'); row = q['waiting'][-1]
        rev = q['state_revision']
        moved = self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/position", {'position': 1, 'created_at': row['created_at'], 'expected_revision': rev})
        self.assertGreater(moved['state_revision'], rev)
        self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/lock", {'is_locked': False, 'created_at': row['created_at'], 'expected_revision': rev}, 409)
        self.assertEqual(self.queue(), moved)
        self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/lock", {'is_locked': False, 'created_at': row['created_at'], 'expected_revision': moved['state_revision']})
        self.assertFalse(self.queue()['waiting'][0]['is_locked'])

    def test_backup_includes_committed_data_and_does_not_migrate(self):
        from tools.backup_database import backup_database
        self.make_song(); self.make_song(); self.start()
        with dm.transaction(self.db) as db:
            db.execute('DROP TABLE playback_state'); db.execute('PRAGMA user_version=4')
        before = self.dump()
        backup = backup_database(self.db, self.root / 'backups')
        self.assertTrue(backup.is_file())
        with dm.transaction(backup, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 4)
            self.assertEqual(list(db.iterdump()), before)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.assertEqual(self.dump(), before)

    def test_backup_missing_db_does_not_create_source(self):
        from tools.backup_database import backup_database
        source = self.root / 'missing.db'
        with self.assertRaises(FileNotFoundError):
            backup_database(source, self.root / 'backups')
        self.assertFalse(source.exists())

    def test_c_entry_and_reentry_preserve_locked_waiting_slots(self):
        songs = [self.make_song() for _ in range(5)]
        self.settings(selected_mode='A'); self.start()
        row = self.queue()['waiting'][-1]
        self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/position", {'position': 2, 'created_at': row['created_at']})
        current = self.queue()['current']
        for mode in ['C', 'B', 'C']:
            q = self.settings(selected_mode=mode, shuffle_enabled=True)
            self.assertEqual(q['current'], current)
            locked = q['waiting'][1]
            self.assertEqual(locked['playback_id'], row['playback_id'])
            self.assertTrue(locked['is_locked'])
            self.assertEqual(set(self.waiting(q)), set(songs) - {current['song_id']})
        self.assertEqual(q['cycle']['id'], 2)

    def test_c_missing_member_rejected_and_later_returns_to_cycle(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start()
        q = self.queue(); path = self.audio / f'{b}_테스트.mp3'
        renamed = path.with_name(f'{b}_다른 이름.mp3')
        path.rename(renamed)
        self.choose(b, expected=409)
        self.assertEqual(self.queue()['unavailable_song_ids'], [b])
        self.assertEqual(self.sync()['waiting'][0]['song_id'], c)
        self.assertEqual(self.action('next')['current']['song_id'], c)
        renamed.rename(path)
        self.assertEqual(self.sync()['waiting'][0]['song_id'], b)
        self.assertEqual(self.action('next')['current']['song_id'], b)
        self.assertEqual(self.action('next', natural=True)['cycle']['status'], 'ended')
