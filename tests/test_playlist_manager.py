"""실제 운영 DB와 분리된 임시 SQLite를 사용하는 플레이리스트 자동화 테스트."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from backend import database_manager as db_manager
from backend import data_repository
from backend import playlist_manager as pm


class PlaylistManagerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'test.db'
        db_manager.initialize_database(self.db)
        self.s1 = self.make_song('겨울 노래', 120.5, {'A': 100.5, 'B': 60.25, 'C': 120.51})
        self.s2 = self.make_song('두 번째 곡', 90, {'A': 80, 'B': None, 'C': 90})
        self.legacy = self.make_song('기존 분석 곡', 75, None)
        self.playlist = pm.create_playlist('크리스마스', '테스트', db_path=self.db)['id']

    def make_song(self, title, duration, modes):
        song_id = db_manager.generate_id('song', self.db)
        with db_manager.transaction(self.db) as db:
            db.execute('INSERT INTO songs(song_id,title,artist,audio_filename,duration) VALUES (?,?,?,?,?)',
                       (song_id, title, '가수', f'{song_id}.mp3', duration))
            db.execute('INSERT INTO audio_analysis(song_id,analyzed,playback_durations_json) VALUES (?,?,?)',
                       (song_id, 1, json.dumps(modes) if modes is not None else None))
        return song_id

    def get(self, playlist_id=None):
        return pm.get_playlist(playlist_id or self.playlist, db_path=self.db)

    def add(self, song_id=None, position=None, playlist_id=None):
        return pm.add_song(playlist_id or self.playlist, song_id or self.s1, position, db_path=self.db)

    def assert_order(self, result, song_ids):
        self.assertEqual(result['song_ids'], song_ids)
        self.assertEqual(result['song_count'], len(song_ids))
        self.assertEqual([item['position'] for item in result['items']], list(range(1, len(song_ids) + 1)))

    def test_create_list_and_empty(self):
        self.assertEqual(self.playlist, 'playlist_0001')
        second = pm.create_playlist('  두 번째  ', db_path=self.db)
        self.assertEqual(second['id'], 'playlist_0002')
        self.assertEqual(second['name'], '두 번째')
        self.assertIsNone(second['description'])
        self.assert_order(second, [])
        self.assertEqual(second['playback_durations'], {'A': 0, 'B': 0, 'C': 0})
        listing = pm.get_playlists(db_path=self.db)
        self.assertEqual(listing['total'], 2)
        self.assertEqual([p['id'] for p in listing['playlists']], [self.playlist, second['id']])
        self.assertNotIn('items', listing['playlists'][0])
        self.assertEqual(second['created_at'], second['updated_at'])

    def test_partial_update_and_clear_description(self):
        before = self.get()
        with patch.object(pm, '_now', return_value='2026-12-25T20:00:00'):
            changed = pm.update_playlist(self.playlist, name=' 새 이름 ', db_path=self.db)
        self.assertEqual(changed['name'], '새 이름')
        self.assertEqual(changed['description'], '테스트')
        self.assertEqual(changed['created_at'], before['created_at'])
        self.assertEqual(changed['updated_at'], '2026-12-25T20:00:00')
        cleared = pm.update_playlist(self.playlist, description=None, db_path=self.db)
        self.assertIsNone(cleared['description'])
        self.assertEqual(cleared['name'], '새 이름')
        self.assertEqual(pm.update_playlist(self.playlist, db_path=self.db), cleared)

    def test_delete_playlist_keeps_songs_and_history(self):
        self.add()
        self.add(self.s2)
        with db_manager.transaction(self.db) as db:
            db.execute('INSERT INTO playback_items(song_id,playlist_id,position,playback_mode,created_at) VALUES (?,?,?,?,?)',
                       (self.s1, self.playlist, 1, 'C', '2026-12-25T19:00:00'))
        result = pm.delete_playlist(self.playlist, db_path=self.db)
        self.assertEqual(result['deleted_item_count'], 2)
        with self.assertRaises(pm.PlaylistNotFoundError):
            self.get()
        with db_manager.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM songs').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audio_analysis').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM playlist_songs').fetchone()[0], 0)
            row = db.execute('SELECT song_id,playlist_id,status FROM playback_items').fetchone()
            self.assertEqual(tuple(row), (self.s1, None, 'WAITING'))
        self.assertEqual(pm.create_playlist('다음', db_path=self.db)['id'], 'playlist_0002')

    def test_append_and_insert(self):
        first = self.add()
        second = self.add(self.s2)
        with patch.object(pm, '_now', return_value='2026-12-25T21:00:00'):
            third = self.add(self.legacy, 2)
        self.assert_order(third, [self.s1, self.legacy, self.s2])
        self.assertEqual(third['items'][0], first['items'][0])
        self.assertEqual(third['items'][2]['item_id'], second['items'][1]['item_id'])
        self.assertEqual(third['items'][1]['added_at'], '2026-12-25T21:00:00')
        self.assertEqual(third['updated_at'], '2026-12-25T21:00:00')
        with self.assertRaises(pm.PlaylistDuplicateError):
            self.add(self.s2, 1)
        self.assertEqual(self.get(), third)

    def test_remove_and_readd_preserves_analysis(self):
        self.add()
        before = self.add(self.s2)
        first = before['items'][0]['item_id']
        with db_manager.transaction(self.db, immediate=False) as db:
            original = tuple(db.execute('SELECT * FROM audio_analysis WHERE song_id = ?', (self.s1,)).fetchone())
        after = pm.remove_song(self.playlist, first, db_path=self.db)
        self.assert_order(after, [self.s2])
        self.assert_order(self.add(), [self.s2, self.s1])
        with db_manager.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM songs').fetchone()[0], 3)
            self.assertEqual(tuple(db.execute('SELECT * FROM audio_analysis WHERE song_id = ?', (self.s1,)).fetchone()), original)

    def test_available_songs_excludes_playlist_and_unanalyzed(self):
        self.add()
        self.add(self.legacy)
        with db_manager.transaction(self.db) as db:
            db.execute("INSERT INTO songs(song_id,title,audio_filename) VALUES ('song_9999','미분석','미분석.mp3')")
            db.execute("INSERT INTO audio_analysis(song_id,analyzed) VALUES ('song_9999',0)")
        def available():
            result = pm.get_available_songs(self.playlist, db_path=self.db)
            self.assertEqual(result['total'], len(result['songs']))
            return [s['id'] for s in result['songs']]
        self.assertEqual(available(), [self.s2])
        pm.remove_song(self.playlist, self.get()['items'][0]['item_id'], db_path=self.db)
        self.assertEqual(available(), [self.s1, self.s2])
        self.add(self.s2)
        self.assertEqual(available(), [self.s1])

    def test_default_playlist_creation_and_reuse(self):
        self.assertEqual(pm.get_or_create_default_playlist(db_path=self.db), self.get())
        pm.delete_playlist(self.playlist, db_path=self.db)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: pm.get_or_create_default_playlist(db_path=self.db), range(8)))
        self.assertEqual(len({r['id'] for r in results}), 1)
        self.assertEqual(results[0]['name'], pm.DEFAULT_PLAYLIST_NAME)
        self.assertEqual(pm.get_playlists(db_path=self.db)['total'], 1)
        pm.create_playlist('다른 목록', db_path=self.db)
        with self.assertRaises(pm.PlaylistDataError):
            pm.get_or_create_default_playlist(db_path=self.db)

    def test_move_both_directions(self):
        self.add()
        self.add(self.s2)
        before = self.add(self.legacy)
        first, _, last = [item['item_id'] for item in before['items']]
        moved = pm.move_song(self.playlist, first, 3, db_path=self.db)
        self.assert_order(moved, [self.s2, self.legacy, self.s1])
        moved = pm.move_song(self.playlist, last, 1, db_path=self.db)
        self.assert_order(moved, [self.legacy, self.s2, self.s1])
        self.assertEqual(pm.move_song(self.playlist, last, 1, db_path=self.db), moved)
        self.assertEqual({i['item_id']: i['added_at'] for i in before['items']},
                         {i['item_id']: i['added_at'] for i in moved['items']})

    def test_reorder_exact_items(self):
        self.add()
        self.add(self.s2)
        old = self.add(self.legacy)
        a, b, c = [i['item_id'] for i in old['items']]
        new = pm.reorder_songs(self.playlist, [c, a, b], db_path=self.db)
        self.assert_order(new, [self.legacy, self.s1, self.s2])
        self.assertEqual([i['item_id'] for i in new['items']], [c, a, b])
        self.assertEqual(pm.reorder_songs(self.playlist, [c, a, b], db_path=self.db), new)
        for ids in ([a,b], [a,a,c], [a,b,999], [], [True,b,c], 'abc'):
            with self.subTest(ids=ids), self.assertRaises(pm.PlaylistError):
                pm.reorder_songs(self.playlist, ids, db_path=self.db)
            self.assertEqual(self.get(), new)
        empty = pm.create_playlist('빈 목록', db_path=self.db)
        self.assertEqual(pm.reorder_songs(empty['id'], [], db_path=self.db), empty)

    def test_duration_complete_and_duplicate_rejected(self):
        self.add()
        other = self.make_song('완전 분석 곡', 50, {'A': 45, 'B': 30, 'C': 50})
        result = self.add(other)
        with self.assertRaises(pm.PlaylistDuplicateError):
            self.add()
        self.assertEqual(self.get(), result)
        self.assertEqual(result['playback_durations'], {'A': 145.5, 'B': 90.25, 'C': 170.51})
        self.assertEqual(result['missing_duration_counts'], {'A': 0, 'B': 0, 'C': 0})
        self.assertEqual(result['playback_durations'], result['known_playback_durations'])
        summary = pm.get_playback_durations(self.playlist, db_path=self.db)
        self.assertEqual(summary['playback_durations'], result['playback_durations'])
        self.assertEqual(pm.get_playlists(db_path=self.db)['playlists'][0]['playback_durations'], summary['playback_durations'])

    def test_duration_missing_and_legacy(self):
        self.add()
        result = self.add(self.s2)
        self.assertEqual(result['playback_durations'], {'A': 180.5, 'B': None, 'C': 210.51})
        result = self.add(self.legacy)
        self.assertEqual(result['playback_durations'], {'A': None, 'B': None, 'C': 285.51})
        self.assertEqual(result['known_playback_durations'], {'A': 180.5, 'B': 60.25, 'C': 285.51})
        self.assertEqual(result['missing_duration_counts'], {'A': 1, 'B': 2, 'C': 0})
        self.assertEqual(result['items'][-1]['playback_durations'], {'A': None, 'B': None, 'C': 75})
        unknown = self.make_song('길이 미확정', None, None)
        result = self.add(unknown)
        self.assertIsNone(result['playback_durations']['C'])
        self.assertEqual(result['missing_duration_counts']['C'], 1)
        zero = self.make_song('0초', 0, {'A': 0, 'B': 0, 'C': 0})
        result = self.add(zero)
        self.assertEqual(result['missing_duration_counts'], {'A': 2, 'B': 3, 'C': 1})

    def test_invalid_input_and_missing_ids(self):
        for name in ('', '  ', None, 12):
            with self.assertRaises(pm.PlaylistError):
                pm.create_playlist(name, db_path=self.db)
        with self.assertRaises(pm.PlaylistError):
            pm.create_playlist('이름', 2, db_path=self.db)
        self.assertEqual(db_manager.generate_id('playlist', self.db), 'playlist_0002')
        for fn in (lambda: pm.get_playlist('missing', db_path=self.db),
                   lambda: pm.update_playlist('missing', name='이름', db_path=self.db),
                   lambda: pm.delete_playlist('missing', db_path=self.db),
                   lambda: self.add('missing'),
                   lambda: self.add(playlist_id='missing'),
                   lambda: pm.remove_song(self.playlist, 999, db_path=self.db),
                   lambda: pm.move_song(self.playlist, 999, 1, db_path=self.db),
                   lambda: pm.get_playback_durations('missing', db_path=self.db)):
            with self.assertRaises(pm.PlaylistNotFoundError):
                fn()
        for pos in (0, -1, 2, 1.5, True, 2**63):
            with self.assertRaises(pm.PlaylistError):
                self.add(position=pos)
        self.assert_order(self.get(), [])

    def test_cross_playlist_isolation(self):
        first = self.add()
        other = pm.create_playlist('다른 목록', db_path=self.db)['id']
        second = self.add(self.s2, playlist_id=other)
        foreign = second['items'][0]['item_id']
        with self.assertRaises(pm.PlaylistNotFoundError):
            pm.remove_song(self.playlist, foreign, db_path=self.db)
        with self.assertRaises(pm.PlaylistNotFoundError):
            pm.move_song(self.playlist, foreign, 1, db_path=self.db)
        with self.assertRaises(pm.PlaylistError):
            pm.reorder_songs(self.playlist, [foreign], db_path=self.db)
        self.assertEqual(first, self.get())
        self.assertEqual(second, self.get(other))

    def test_reorder_rollback(self):
        self.add()
        before = self.add(self.s2)
        # 임시 순서 적용 후 오류를 강제하여 전체 변경이 롤백되는지 검증함
        original = pm._set_order
        def fail(db, playlist_id, ids):
            original(db, playlist_id, ids)
            raise RuntimeError('테스트용 저장 실패')
        with patch.object(pm, '_set_order', side_effect=fail), self.assertRaises(RuntimeError):
            pm.move_song(self.playlist, before['items'][0]['item_id'], 2, db_path=self.db)
        self.assertEqual(self.get(), before)
        with patch.object(pm, '_set_order', side_effect=fail), self.assertRaises(RuntimeError):
            self.add(self.legacy, 1)
        self.assertEqual(self.get(), before)

    def test_create_failure_keeps_id(self):
        with db_manager.transaction(self.db) as db:
            db.execute("CREATE TRIGGER reject_playlist BEFORE INSERT ON playlists BEGIN SELECT RAISE(ABORT, 'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            pm.create_playlist('실패', db_path=self.db)
        with db_manager.transaction(self.db) as db:
            db.execute('DROP TRIGGER reject_playlist')
        self.assertEqual(pm.create_playlist('성공', db_path=self.db)['id'], 'playlist_0003')
        self.assertEqual(pm.get_playlists(db_path=self.db)['total'], 2)

    def test_concurrent_append(self):
        def attempt(_):
            try:
                self.add()
                return True
            except pm.PlaylistDuplicateError:
                return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(attempt, range(12)))
        self.assertEqual(sum(results), 1)
        self.assert_order(self.get(), [self.s1])

    def test_existing_repository_compatibility(self):
        self.add()
        self.add(self.s2)
        self.add(self.legacy)
        previous = data_repository.load_playlists(self.db)['playlists'][0]
        self.assertEqual(previous['song_ids'], self.get()['song_ids'])
        # STEP 05에서 사용하는 기존 음원 삭제와 순서 압축 로직을 그대로 실행함
        with db_manager.transaction(self.db) as db:
            data_repository.delete_song(db, self.s1)
            data_repository.compact_playlist(db, self.playlist, '2026-12-25T22:00:00')
        result = self.get()
        self.assert_order(result, [self.s2, self.legacy])
        self.assertEqual(result['updated_at'], '2026-12-25T22:00:00')
        db_manager.initialize_database(self.db)
        self.assertEqual(self.get(), result)
        with db_manager.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_corrupt_data_fails_without_mutation(self):
        self.add()
        with db_manager.transaction(self.db) as db:
            db.execute('UPDATE audio_analysis SET playback_durations_json = ? WHERE song_id = ?',
                       ('{"A": -1}', self.s1))
        with self.assertRaises(pm.PlaylistDataError):
            self.get()
        with self.assertRaises(pm.PlaylistDataError):
            self.add(self.s2)
        with db_manager.transaction(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM playlist_songs').fetchone()[0], 1)
            db.execute('UPDATE audio_analysis SET playback_durations_json = NULL WHERE song_id = ?', (self.s1,))
            db.execute('UPDATE playlist_songs SET position = 4 WHERE playlist_id = ?', (self.playlist,))
        with self.assertRaises(pm.PlaylistDataError):
            self.add(self.s2)
        with self.assertRaises(pm.PlaylistDataError):
            self.get()
        with db_manager.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('SELECT position FROM playlist_songs').fetchone()[0], 4)


if __name__ == '__main__':
    unittest.main()
