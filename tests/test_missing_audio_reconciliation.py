"""실제 누락 음원 완전 정리 및 정상 음원·복구 후보 보호 검증."""
import asyncio
import unittest
from unittest.mock import patch
from backend import main, database_manager as dm, data_repository
import test_playback_api
import test_playback_state


class MissingAudioReconciliationTests(unittest.TestCase):
    setUp = test_playback_api.PlaybackApiTests.setUp
    api = test_playback_api.PlaybackApiTests.api
    make_song = test_playback_api.PlaybackApiTests.make_song
    queue = test_playback_api.PlaybackApiTests.queue
    start = test_playback_api.PlaybackApiTests.start
    identity = staticmethod(test_playback_api.PlaybackApiTests.identity)
    history = test_playback_api.PlaybackApiTests.history
    settings = test_playback_state.PlaybackStateTests.settings
    payload = test_playback_state.PlaybackStateTests.payload
    action = test_playback_state.PlaybackStateTests.action
    choose = test_playback_state.PlaybackStateTests.choose

    def ids(self):
        return [song['id'] for song in data_repository.load_songs(self.db)['songs']]

    def test_waiting_deleted_and_queue_compacted(self):
        a, b, c = [self.make_song() for _ in range(3)]
        (self.audio / f'{b}_테스트.mp3').unlink()
        self.api('GET', '/api/playback/snapshot')
        self.assertEqual(self.ids(), [a, c])
        self.assertEqual([r['song_id'] for r in self.queue()['waiting']], [a,c])
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audio_analysis WHERE song_id=?',(b,)).fetchone()[0], 0)
        self.assertEqual(data_repository.load_id_counters(self.db)['last_song_id'], 3)

    def test_folder_missing_preserves_database(self):
        a = self.make_song(add=False)
        self.audio.rename(self.root / 'audio_offline')
        self.api('GET', '/api/songs')
        self.assertEqual(self.ids(), [a])

    def test_renamed_candidate_preserved(self):
        a = self.make_song(add=False)
        (self.audio / f'{a}_테스트.mp3').rename(self.audio / f'{a}_새이름.mp3')
        self.api('GET','/api/songs')
        self.assertEqual(self.ids(), [a])

    def test_active_reanalysis_preserved(self):
        a = self.make_song(add=False)
        (self.audio / f'{a}_테스트.mp3').unlink()
        with patch.object(main, 'reanalysis_active', return_value=True):
            self.api('GET','/api/songs')
        self.assertEqual(self.ids(), [a])

    def test_current_is_removed_and_queue_survives(self):
        a,b = [self.make_song() for _ in range(2)]
        self.start()
        (self.audio / f'{a}_테스트.mp3').unlink()
        snapshot = self.api('GET', '/api/playback/snapshot')
        self.assertEqual(self.ids(), [b])
        self.assertIsNone(snapshot['queue']['current'])
        self.assertEqual([row['song_id'] for row in snapshot['queue']['waiting']], [b])
        self.assertEqual(snapshot['history'], [])
        self.api('GET', f'/api/songs/{a}', expected=404)
        self.assertEqual(self.start()['current']['song_id'], b)

    def test_previously_played_song_deleted_from_history(self):
        a,b = [self.make_song() for _ in range(2)]
        current = self.start()['current']
        self.api('POST','/api/playback/finish',self.identity(current))
        self.assertEqual(self.history()[0]['song_id'], a)
        (self.audio / f'{a}_테스트.mp3').unlink()
        self.assertEqual(self.history(), [])
        self.assertEqual(self.ids(), [b])
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM playback_items WHERE song_id=?',(a,)).fetchone()[0], 0)

    def test_managed_history_and_current_removal(self):
        a,b,c,d = [self.make_song() for _ in range(4)]
        self.settings(selected_mode='C')
        self.choose(a); self.choose(b); self.choose(c)
        self.assertEqual([row['song_id'] for row in self.history()], [a,b])
        for sid in (a,c):
            (self.audio / f'{sid}_테스트.mp3').unlink()
        snapshot = self.api('GET', '/api/playback/snapshot')
        q = snapshot['queue']
        self.assertEqual(self.ids(), [b,d])
        self.assertEqual(snapshot['playlist']['song_ids'], [b,d])
        self.assertEqual([row['song_id'] for row in snapshot['history']], [b])
        self.assertIsNone(q['current'])
        self.assertEqual([row['song_id'] for row in q['waiting']], [d])
        self.assertEqual(q['unavailable_song_ids'], [])
        with dm.transaction(self.db, immediate=False) as db:
            state = main.playback_state.load(db, self.pid)
            self.assertEqual(state['navigation'], [b])
            self.assertEqual(state['navigation_cursor'], 0)
            self.assertEqual(set(state['cycle_song_ids']), {b,d})
            self.assertEqual(state['cycle_consumed'], [b])
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(self.action('next')['current']['song_id'], d)

    def test_registered_request_and_cover_removed(self):
        a = self.make_song(add=False)
        rid = dm.generate_id('request', self.db)
        with dm.transaction(self.db) as db:
            db.execute("INSERT INTO requests(request_id,title,artist,source_url,status,requested_at,song_id) VALUES (?,?,?,?,?,?,?)",
                       (rid, '테스트', '가수', 'https://example.com/audio', 'registered', 't', a))
        cover = self.root / 'covers' / (a + '.jpg')
        cover.parent.mkdir()
        cover.write_bytes(b'test cover')
        (self.audio / f'{a}_테스트.mp3').unlink()
        self.assertEqual(self.api('GET', '/api/requests')['requests'], [])
        self.assertEqual(self.api('GET', '/api/songs')['songs'], [])
        self.assertEqual(self.api('GET', '/api/playlist/available')['unavailable_songs'], [])
        self.assertFalse(cover.exists())
        self.assertEqual(data_repository.load_id_counters(self.db)['last_request_id'], 1)

    def test_direct_detail_removes_missing_without_list_refresh(self):
        a = self.make_song(add=False)
        (self.audio / f'{a}_테스트.mp3').unlink()
        self.api('GET', f'/api/songs/{a}', expected=404)
        self.assertEqual(self.ids(), [])

    def test_startup_reconciliation(self):
        a = self.make_song(add=False)
        (self.audio / f'{a}_테스트.mp3').unlink()
        async def run():
            async with main.lifespan(main.app):
                self.assertEqual(self.ids(), [])
        asyncio.run(run())

    def test_access_failure_preserved(self):
        a = self.make_song(add=False)
        (self.audio / f'{a}_테스트.mp3').unlink()
        with patch('pathlib.Path.iterdir', side_effect=PermissionError('모의 접근 실패')):
            self.api('GET','/api/songs')
        self.assertEqual(self.ids(), [a])

    def test_restored_file_not_deleted(self):
        a = self.make_song(add=False)
        path = self.audio / f'{a}_테스트.mp3'
        path.unlink()
        original = main.confirmed_missing_audio
        count = 0
        def check(song):
            nonlocal count
            count += 1
            if count == 2:
                path.write_bytes(b'restored')
            return original(song)
        with patch.object(main, 'confirmed_missing_audio', side_effect=check):
            self.api('GET','/api/songs')
        self.assertEqual(self.ids(), [a])
        self.assertEqual(path.read_bytes(), b'restored')
