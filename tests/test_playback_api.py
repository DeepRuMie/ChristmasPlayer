"""재생 API와 기존 수록 API의 통합 검증. 실제 운영 데이터에는 접근하지 않음."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database_manager as dm, data_repository, main, playlist_manager
from test_api_sqlite import call_api, integrated_result


class PlaybackApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = self.root / 'audio'
        self.audio.mkdir()
        self.db = self.root / 'data' / 'christmas.db'
        dm.initialize_database(self.db)
        self.enterContext(patch.multiple(main, PROJECT_DIR=self.root, AUDIO_DIR=self.audio,
                                         DB_PATH=self.db, active_auto_requests=set()))
        self.enterContext(patch.object(main, 'ensure_registered_cover'))
        self.pid = playlist_manager.get_or_create_default_playlist(db_path=self.db)['id']

    def api(self, method, path, payload=None, expected=200):
        body = json.dumps(payload).encode() if payload is not None else b''
        headers = [(b'content-type', b'application/json')] if payload is not None else []
        status, data, response_headers = asyncio.run(call_api(method, path, body, headers))
        self.assertEqual(status, expected, data)
        if path.startswith('/api/playback/') and expected == 200:
            self.assertEqual(response_headers.get(b'cache-control'), b'no-store')
        return data

    def make_song(self, energy=.25, bpm=120, *, add=True, audio=True):
        sid = dm.generate_id('song', self.db)
        filename = f'{sid}_테스트.mp3'
        if audio:
            (self.audio / filename).write_bytes(b'fake audio')
        song = {'id': sid, 'title': sid, 'artist': '가수', 'source_url': None,
                'audio': {'filename': filename, 'duration': 100, 'format': 'mp3'},
                'analysis': {'analyzed': True, 'analyzed_at': 't', 'energy': energy, 'bpm': bpm,
                             'structure': {'beats': [.2, .7], 'downbeats': [.2], 'beat_positions': [1, 2]}},
                'highlight': None, 'review_status': 'pending',
                'playback_modes': {'A': [{'start': 1, 'end': 80}], 'B': [], 'C': [{'start': 0, 'end': 100}]},
                'playback_durations': {'A': 79, 'B': 0, 'C': 100}}
        with dm.transaction(self.db) as db:
            data_repository.insert_song(db, song)
        if add:
            self.api('POST', '/api/playlist/songs', {'song_id': sid}, 201)
        return sid

    def queue(self):
        return self.api('GET', '/api/playback/queue')

    def sync(self, mode=None):
        return self.api('POST', '/api/playback/sync', {'playback_mode': mode})

    @staticmethod
    def identity(row):
        return {'playback_id': row['playback_id'], 'created_at': row['created_at']}

    def start(self, row=None, **extra):
        row = row or self.queue()['waiting'][0]
        return self.api('POST', '/api/playback/start', {**self.identity(row), **extra})

    def history(self):
        return self.api('GET', '/api/playback/history')['history']

    def test_existing_members_sync_and_read_only_queue(self):
        sid = self.make_song(add=False)
        playlist_manager.add_song(self.pid, sid, db_path=self.db)
        self.assertEqual(self.queue()['waiting'], [])
        state = self.sync('B')
        self.assertEqual(state['waiting'][0]['song_id'], sid)
        self.assertEqual(state, self.queue())
        self.assertEqual(state, self.sync())
        self.assertEqual(state['waiting'][0]['playback_mode'], 'B')

    def test_add_remove_readd_synchronizes(self):
        first, second = self.make_song(), self.make_song()
        row = self.queue()['waiting'][0]
        self.assertEqual(row['song_id'], first)
        self.api('DELETE', f"/api/playlist/songs/{row['playlist_item_id']}")
        self.assertEqual([r['song_id'] for r in self.queue()['waiting']], [second])
        self.api('POST', '/api/playlist/songs', {'song_id': first}, 201)
        self.assertEqual({r['song_id'] for r in self.queue()['waiting']}, {first, second})
        self.assertEqual(len(self.queue()['waiting']), 2)
        self.assertEqual(self.history(), [])

    def test_move_and_lock_only_target(self):
        first, second, third = [self.make_song() for _ in range(3)]
        target = self.queue()['waiting'][-1]
        state = self.api('PATCH', f"/api/playback/queue/{target['playback_id']}/position",
                         {'position': 1, 'created_at': target['created_at']})
        self.assertEqual([r['song_id'] for r in state['waiting']], [third, first, second])
        self.assertEqual([r['song_id'] for r in state['waiting'] if r['is_locked']], [third])
        self.make_song()
        self.assertEqual(self.sync()['waiting'][0]['song_id'], third)
        state = self.api('PATCH', f"/api/playback/queue/{target['playback_id']}/lock",
                         {'is_locked': False, 'created_at': target['created_at']})
        self.assertFalse(state['waiting'][0]['is_locked'])

    def test_start_finish_mode_and_history(self):
        first, second = self.make_song(), self.make_song()
        current = self.start(playback_mode='B')['current']
        self.assertEqual(current['song_id'], first)
        state = self.sync('C')
        self.assertEqual(state['current']['playback_mode'], 'B')
        self.assertEqual(state['waiting'][0]['playback_mode'], 'C')
        state = self.api('POST', '/api/playback/finish', {**self.identity(current), 'status': 'PLAYED'})
        self.assertIsNone(state['current'])
        self.assertEqual([r['song_id'] for r in state['waiting']], [second, first])
        self.assertEqual(self.history()[0]['playback_mode'], 'B')
        self.assertEqual(self.start()['current']['playback_mode'], 'C')

    def test_advance_and_stale_identity_atomic(self):
        self.make_song()
        self.make_song()
        state = self.start()
        current, next_row = state['current'], state['waiting'][0]
        data = {**self.identity(current), 'next_playback_id': next_row['playback_id'],
                'next_created_at': 'stale'}
        self.api('POST', '/api/playback/advance', data, 409)
        self.assertEqual(self.queue(), state)
        self.assertEqual(self.history(), [])
        data['next_created_at'] = next_row['created_at']
        data['status'] = 'SKIPPED'
        after = self.api('POST', '/api/playback/advance', data)
        self.assertEqual(after['current']['song_id'], next_row['song_id'])
        self.assertEqual(self.history()[0]['status'], 'SKIPPED')
        self.api('POST', '/api/playback/advance', data, 409)
        self.assertEqual(self.queue(), after)

    def test_invalid_and_stale_mutations(self):
        self.make_song()
        state = self.queue()
        row = state['waiting'][0]
        base = f"/api/playback/queue/{row['playback_id']}"
        self.api('POST', '/api/playback/start', {'playback_id': row['playback_id']}, 422)
        self.api('POST', '/api/playback/start', {**self.identity(row), 'created_at': 'stale'}, 409)
        self.api('PATCH', base + '/position', {'created_at': row['created_at'], 'position': True}, 422)
        self.api('PATCH', base + '/position', {'created_at': 'stale', 'position': 1}, 409)
        self.api('PATCH', base + '/lock', {'created_at': row['created_at'], 'is_locked': 1}, 422)
        self.api('POST', '/api/playback/sync', {'playback_mode': 'D'}, 422)
        self.assertEqual(self.queue(), state)

    def test_missing_audio_removed_from_candidates(self):
        first, second = self.make_song(), self.make_song()
        state = self.queue()
        (self.audio / f'{first}_테스트.mp3').unlink()
        q = self.queue()
        self.assertEqual(q['unavailable_song_ids'], [])
        self.assertEqual([r['song_id'] for r in q['waiting']], [second])
        self.api('POST', '/api/playback/start', self.identity(state['waiting'][0]), 409)
        self.assertIsNone(self.queue()['current'])
        self.api('GET', f'/api/songs/{first}', expected=404)
        self.assertEqual(len(self.sync()['waiting']), 1)

    def test_remove_current_keeps_playing_and_history(self):
        first, second = self.make_song(), self.make_song()
        current = self.start()['current']
        self.api('DELETE', f"/api/playlist/songs/{current['playlist_item_id']}")
        state = self.queue()
        self.assertEqual(state['current']['song_id'], first)
        self.assertIsNone(state['current']['playlist_item_id'])
        self.api('DELETE', f'/api/songs/{first}', expected=409)
        self.api('POST', '/api/playback/finish', self.identity(current))
        self.assertEqual([r['song_id'] for r in self.queue()['waiting']], [second])
        self.api('DELETE', f'/api/songs/{first}', expected=409)
        self.assertEqual(self.history()[0]['song_id'], first)

    def test_permanent_delete_waiting_only(self):
        first, second = self.make_song(), self.make_song()
        self.api('DELETE', f'/api/songs/{first}')
        self.assertEqual([r['song_id'] for r in self.queue()['waiting']], [second])
        self.assertFalse((self.audio / f'{first}_테스트.mp3').exists())
        with dm.transaction(self.db) as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_snapshot_contract_and_analysis(self):
        sid = self.make_song()
        archive = self.make_song(add=False)
        snapshot = self.api('GET', '/api/playback/snapshot')
        self.assertEqual(snapshot['schema_version'], 1)
        self.assertEqual(snapshot['queue'], self.queue())
        self.assertEqual(snapshot['playlist']['song_ids'], [sid])
        self.assertEqual({s['id'] for s in snapshot['songs']}, {sid, archive})
        song = snapshot['songs'][0]
        self.assertEqual(song['analysis']['structure']['beats'], [.2, .7])
        self.assertEqual(song['analysis']['structure']['downbeats'], [.2])
        self.assertEqual(song['playback_modes']['A'], [{'start': 1, 'end': 80}])
        self.assertTrue(song['audio_available'])
        self.assertEqual(song['audio_url'], f'/api/songs/{sid}/audio')
        self.assertEqual(snapshot['order_policy']['energy_threshold'], .03)

    def test_auto_registration_and_queue_rollback(self):
        def download(url, path):
            path.write_bytes(b'fake audio')
        def publish(partial, destination):
            destination.write_bytes(partial.read_bytes())
            return {'bytes': destination.stat().st_size}
        payload = {'title': '신청곡', 'source_url': 'https://music.youtube.com/watch?v=abcdefghijk'}
        with patch.object(main, 'download_mp3', side_effect=download) as download_mock, \
             patch.object(main, 'publish_mp3', side_effect=publish), \
             patch.object(main, 'analyze_integrated', return_value=integrated_result()):
            with dm.transaction(self.db) as db:
                db.execute("CREATE TRIGGER reject_queue BEFORE INSERT ON playback_items BEGIN SELECT RAISE(ABORT,'모의 오류'); END")
            self.api('POST', '/api/requests', payload, 201)
            self.assertEqual(self.queue()['waiting'], [])
            self.assertEqual(self.api('GET', '/api/songs')['total'], 0)
            self.assertEqual(self.api('GET', '/api/playlist')['playlist']['song_count'], 0)
            with dm.transaction(self.db) as db:
                db.execute('DROP TRIGGER reject_queue')
            self.api('POST', '/api/requests', payload, 201)
            self.assertEqual(self.queue()['waiting'][0]['song_id'], 'song_0001')
            self.assertEqual(download_mock.call_count, 1)
            row = self.queue()['waiting'][0]
            self.api('DELETE', f"/api/playlist/songs/{row['playlist_item_id']}")
            result = self.api('POST', '/api/requests', payload, 201)
            self.assertTrue(result['reused'])
            self.assertEqual(self.queue()['waiting'][0]['song_id'], 'song_0001')
            self.assertEqual(download_mock.call_count, 1)

    def test_remove_rollback_if_queue_sync_fails(self):
        self.make_song()
        row = self.queue()['waiting'][0]
        with dm.transaction(self.db) as db:
            db.execute("CREATE TRIGGER reject_queue_delete BEFORE DELETE ON playback_items BEGIN SELECT RAISE(ABORT,'모의 오류'); END")
        self.api('DELETE', f"/api/playlist/songs/{row['playlist_item_id']}", expected=500)
        self.assertEqual(self.queue()['waiting'], [row])
        self.assertEqual(self.api('GET', '/api/playlist')['playlist']['song_count'], 1)

    def test_reused_row_id_does_not_accept_old_identity(self):
        sid = self.make_song()
        old = self.queue()['waiting'][0]
        self.api('DELETE', f"/api/playlist/songs/{old['playlist_item_id']}")
        self.api('POST', '/api/playlist/songs', {'song_id': sid}, 201)
        new = self.queue()['waiting'][0]
        self.assertEqual(new['playback_id'], old['playback_id'])
        self.assertNotEqual(new['created_at'], old['created_at'])
        self.api('POST', '/api/playback/start', self.identity(old), 409)
        self.assertEqual(self.queue()['waiting'], [new])

    def test_stale_next_after_playlist_removal(self):
        for _ in range(3):
            self.make_song()
        state = self.start()
        current, next_row = state['current'], state['waiting'][0]
        self.api('DELETE', f"/api/playlist/songs/{next_row['playlist_item_id']}")
        updated = self.queue()
        self.api('POST', '/api/playback/advance', {**self.identity(current),
                 'next_playback_id': next_row['playback_id'], 'next_created_at': next_row['created_at']}, 409)
        self.assertEqual(self.queue(), updated)
        self.assertEqual(self.history(), [])

    def test_restart_preserves_current_until_confirmed_error(self):
        self.make_song()
        current = self.start()['current']
        async def restart():
            async with main.lifespan(main.app):
                pass
        asyncio.run(restart())
        self.assertEqual(self.queue()['current'], current)
        self.api('POST', '/api/playback/finish', {**self.identity(current), 'status': 'ERROR'})
        self.assertEqual(self.history()[0]['status'], 'ERROR')


if __name__ == '__main__':
    unittest.main()
