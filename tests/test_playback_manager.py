"""실제 운영 DB 및 음원과 분리된 재생 상태 관리 테스트."""
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from backend import database_manager as dm
from backend import playlist_manager as pm
from backend import playback_manager as m
from backend.playback_order import OrderPolicy


class PlaybackManagerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'test.db'
        dm.initialize_database(self.db)
        self.pid = pm.create_playlist('테스트', db_path=self.db)['id']
        self.songs = [self.make_song(i, energy, bpm) for i, (energy, bpm) in
                      enumerate(((.25, 120), (.40, 150), (.26, 122), (.27, 130)), 1)]
        for song_id in self.songs:
            pm.add_song(self.pid, song_id, db_path=self.db)

    def make_song(self, i, energy, bpm, analyzed=1):
        sid = dm.generate_id('song', self.db)
        with dm.transaction(self.db) as db:
            db.execute('INSERT INTO songs(song_id,title,audio_filename,duration) VALUES (?,?,?,?)',
                       (sid, f'곡 {i}', f'{sid}.mp3', 100))
            db.execute('INSERT INTO audio_analysis(song_id,analyzed,energy,bpm) VALUES (?,?,?,?)',
                       (sid, analyzed, energy, bpm))
        return sid

    def sync(self, mode='A', **kwargs):
        return m.sync_queue(self.pid, mode, db_path=self.db, **kwargs)

    def get(self):
        return m.get_queue(self.pid, db_path=self.db)

    def history(self):
        return m.get_history(self.pid, db_path=self.db)

    def start(self, mode='A', **kwargs):
        return m.start_next(self.pid, mode, db_path=self.db, **kwargs)

    def finish(self, current, status='PLAYED', **kwargs):
        return m.finish_playback(self.pid, current['playback_id'], status, db_path=self.db, **kwargs)

    def order(self, state):
        rows = state['waiting']
        self.assertEqual([row['position'] for row in rows], list(range(1, len(rows) + 1)))
        return [row['song_id'] for row in rows]

    def test_sync_idempotent_and_read_only(self):
        self.assertEqual(self.get()['waiting'], [])
        state = self.sync(auto_order=False)
        self.assertEqual(self.order(state), self.songs)
        self.assertEqual(self.sync(auto_order=False), state)
        self.assertEqual(self.get(), state)
        self.assertEqual(self.history(), [])

    def test_empty_playlist(self):
        pid = pm.create_playlist('빈 목록', db_path=self.db)['id']
        state = m.start_next(pid, db_path=self.db)
        self.assertEqual(state, {'playlist_id': pid, 'current': None, 'waiting': []})

    def test_start_and_finish_preserve_history(self):
        state = self.start()
        self.assertEqual(state['current']['song_id'], self.songs[0])
        self.assertEqual(state['current']['status'], 'PLAYING')
        self.assertIsNotNone(state['current']['started_at'])
        self.assertNotIn(self.songs[0], self.order(state))
        finished = self.finish(state['current'])
        self.assertIsNone(finished['current'])
        self.assertEqual(self.order(finished)[-1], self.songs[0])
        self.assertEqual(self.history()[0]['status'], 'PLAYED')
        self.assertIsNotNone(self.history()[0]['ended_at'])
        self.assertNotEqual(self.start()['current']['song_id'], self.songs[0])

    def test_sequential_recommendation(self):
        state = self.start()
        after = self.finish(state['current'])
        self.assertEqual(self.order(after)[0], self.songs[2])
        self.assertEqual(self.order(after)[-1], self.songs[0])

    def test_manual_move_locks_only_moved_item(self):
        state = self.sync(auto_order=False)
        row = state['waiting'][3]
        moved = m.move_waiting(self.pid, row['playback_id'], 1, db_path=self.db)
        self.assertEqual(self.order(moved)[0], row['song_id'])
        self.assertEqual([r['song_id'] for r in moved['waiting'] if r['is_locked']], [row['song_id']])
        self.assertEqual(self.order(self.sync())[0], row['song_id'])
        dm.initialize_database(self.db)
        self.assertTrue(self.get()['waiting'][0]['is_locked'])

    def test_noop_move_does_not_lock(self):
        before = self.sync()
        row = before['waiting'][0]
        after = m.move_waiting(self.pid, row['playback_id'], 1, db_path=self.db)
        self.assertEqual(after, before)

    def test_lock_released_when_consumed(self):
        row = self.sync()['waiting'][1]
        m.move_waiting(self.pid, row['playback_id'], 1, db_path=self.db)
        current = self.start()['current']
        self.assertEqual(current['playback_id'], row['playback_id'])
        self.assertFalse(current['is_locked'])
        state = self.finish(current)
        again = next(r for r in state['waiting'] if r['song_id'] == row['song_id'])
        self.assertNotEqual(again['playback_id'], row['playback_id'])
        self.assertFalse(again['is_locked'])

    def test_unlock(self):
        row = self.sync()['waiting'][2]
        m.set_locked(self.pid, row['playback_id'], True, db_path=self.db)
        after = m.set_locked(self.pid, row['playback_id'], False, db_path=self.db)
        self.assertFalse(next(r for r in after['waiting'] if r['playback_id'] == row['playback_id'])['is_locked'])

    def test_locked_slot_shifts_after_consumption(self):
        state = self.sync(auto_order=False)
        row = state['waiting'][3]
        m.set_locked(self.pid, row['playback_id'], True, db_path=self.db)
        after = self.start(auto_order=False)
        self.assertEqual(after['waiting'][2]['playback_id'], row['playback_id'])
        self.assertTrue(after['waiting'][2]['is_locked'])

    def test_mode_change_does_not_change_current(self):
        current = self.start('B')['current']
        state = self.sync('C')
        self.assertEqual(state['current']['playback_mode'], 'B')
        self.assertTrue(all(r['playback_mode'] == 'C' for r in state['waiting']))
        self.finish(current, next_mode='C')
        self.assertEqual(self.start('C')['current']['playback_mode'], 'C')
        self.assertEqual(self.history()[0]['playback_mode'], 'B')

    def test_mode_is_preserved_on_implicit_sync_and_finish(self):
        current = self.start('B')['current']
        self.sync('C')
        state = m.sync_queue(self.pid, db_path=self.db)
        self.assertTrue(all(r['playback_mode'] == 'C' for r in state['waiting']))
        after = self.finish(current)
        self.assertTrue(all(r['playback_mode'] == 'C' for r in after['waiting']))
        self.assertEqual(m.start_next(self.pid, db_path=self.db)['current']['playback_mode'], 'C')

    def test_membership_changes(self):
        state = self.start()
        current = state['current']
        drop = state['waiting'][0]['song_id']
        items = pm.get_playlist(self.pid, db_path=self.db)['items']
        for item in items:
            if item['song_id'] in (drop, current['song_id']):
                pm.remove_song(self.pid, item['item_id'], db_path=self.db)
        new = self.make_song(5, .25, 120)
        pm.add_song(self.pid, new, db_path=self.db)
        after = self.sync()
        self.assertEqual(after['current'], current)
        self.assertNotIn(drop, self.order(after))
        self.assertIn(new, self.order(after))
        after = self.finish(current)
        self.assertNotIn(current['song_id'], self.order(after))
        self.assertEqual(len(self.history()), 1)

    def test_removed_and_readded_no_duplicate(self):
        state = self.sync()
        sid = state['waiting'][0]['song_id']
        item = next(r for r in pm.get_playlist(self.pid, db_path=self.db)['items'] if r['song_id'] == sid)
        pm.remove_song(self.pid, item['item_id'], db_path=self.db)
        self.assertNotIn(sid, self.order(self.sync()))
        pm.add_song(self.pid, sid, db_path=self.db)
        self.assertEqual(self.order(self.sync()).count(sid), 1)

    def test_unanalyzed_is_excluded(self):
        self.sync()
        with dm.transaction(self.db) as db:
            db.execute('UPDATE audio_analysis SET analyzed=0 WHERE song_id=?', (self.songs[1],))
        self.assertNotIn(self.songs[1], self.order(self.sync()))

    def test_skip_and_error_are_distinct_history(self):
        first = self.start()['current']
        self.finish(first, 'SKIPPED')
        second = self.start()['current']
        self.finish(second, 'ERROR')
        self.assertEqual([r['status'] for r in self.history()], ['SKIPPED', 'ERROR'])

    def test_double_start_and_stale_finish_rejected(self):
        current = self.start()['current']
        before = self.get()
        with self.assertRaises(m.PlaybackConflictError):
            self.start()
        with self.assertRaises(m.PlaybackConflictError):
            m.finish_playback(self.pid, current['playback_id'] + 100, db_path=self.db)
        self.assertEqual(self.get(), before)
        self.finish(current)
        with self.assertRaises(m.PlaybackConflictError):
            self.finish(current)
        self.assertEqual(len(self.history()), 1)

    def test_stale_next_rolls_back(self):
        state = self.sync()
        with self.assertRaises(m.PlaybackConflictError):
            self.start(expected_playback_id=state['waiting'][-1]['playback_id'])
        self.assertEqual(self.get(), state)
        with self.assertRaises(m.PlaybackConflictError):
            self.start(expected_playback_id=state['waiting'][0]['playback_id'], expected_created_at='stale')
        self.assertEqual(self.get(), state)

    def test_advance_atomic_and_reorder(self):
        state = self.start()
        old = state['current']
        upcoming = state['waiting'][0]
        after = m.advance_playback(self.pid, old['playback_id'], upcoming['playback_id'],
                                   next_mode='B', next_created_at=upcoming['created_at'], db_path=self.db)
        self.assertEqual(after['current']['playback_id'], upcoming['playback_id'])
        self.assertEqual(after['current']['playback_mode'], 'B')
        self.assertEqual(self.history()[0]['playback_id'], old['playback_id'])
        self.assertIn(old['song_id'], self.order(after))

    def test_advance_conflict_rolls_back_finish(self):
        state = self.start()
        with self.assertRaises(m.PlaybackConflictError):
            m.advance_playback(self.pid, state['current']['playback_id'], state['waiting'][-1]['playback_id'], db_path=self.db)
        self.assertEqual(self.get(), state)
        self.assertEqual(self.history(), [])

    def test_recover_interrupted(self):
        old = self.start()['current']
        dm.initialize_database(self.db)
        self.assertEqual(self.get()['current'], old)
        state = m.recover_interrupted(self.pid, db_path=self.db)
        self.assertIsNone(state['current'])
        self.assertEqual(self.history()[0]['status'], 'ERROR')
        self.assertEqual(self.order(state)[-1], old['song_id'])
        self.assertEqual(m.recover_interrupted(self.pid, db_path=self.db), state)

    def test_transaction_sync_rollback(self):
        self.sync()
        before = self.get()
        with self.assertRaises(RuntimeError):
            with dm.transaction(self.db) as db:
                db.execute('DELETE FROM playlist_songs WHERE playlist_id=?', (self.pid,))
                m.sync_queue_in_transaction(db, self.pid)
                raise RuntimeError('의도적 실패')
        self.assertEqual(self.get(), before)
        self.assertEqual(pm.get_playlist(self.pid, db_path=self.db)['song_count'], 4)

    def test_concurrent_start_only_once(self):
        def run(_):
            try:
                return self.start()['current']['playback_id']
            except m.PlaybackConflictError:
                return None
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(run, range(4)))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertIsNotNone(self.get()['current'])

    def test_invalid_inputs_do_not_mutate(self):
        before = self.sync()
        row = before['waiting'][0]
        for operation in (
            lambda: self.sync('X'),
            lambda: m.move_waiting(self.pid, row['playback_id'], 99, db_path=self.db),
            lambda: m.set_locked(self.pid, row['playback_id'], 1, db_path=self.db),
            lambda: m.move_waiting(self.pid, row['playback_id'], 2, expected_created_at='old', db_path=self.db),
        ):
            with self.assertRaises(m.PlaybackError):
                operation()
            self.assertEqual(self.get(), before)
        with self.assertRaises(m.PlaybackNotFoundError):
            m.get_queue('playlist_9999', db_path=self.db)

    def test_single_song_repeats_only_after_finishing(self):
        pid = pm.create_playlist('한 곡', db_path=self.db)['id']
        pm.add_song(pid, self.songs[0], db_path=self.db)
        state = m.start_next(pid, db_path=self.db)
        self.assertEqual(state['waiting'], [])
        after = m.finish_playback(pid, state['current']['playback_id'], db_path=self.db)
        self.assertEqual(self.order(after), [self.songs[0]])
        self.assertEqual(m.start_next(pid, db_path=self.db)['current']['song_id'], self.songs[0])

    def test_auto_order_false_preserves_order(self):
        state = self.start(auto_order=False)
        after = self.finish(state['current'], auto_order=False)
        self.assertEqual(self.order(after), self.songs[1:] + self.songs[:1])

    def test_custom_policy_supported(self):
        self.start()
        self.sync(policy=OrderPolicy(recent_group_size=1, energy_threshold=0, bpm_threshold=0))
        self.assertEqual(len(self.get()['waiting']), 3)


if __name__ == '__main__':
    unittest.main()
