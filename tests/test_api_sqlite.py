"""기존 API의 SQLite 연동 검증 (별도 임시 DB 및 모의 음원 사용)."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main, database_manager, data_repository


async def call_api(method, path, body=b'', headers=(), on_send=None):
    # 외부 HTTP 테스트 패키지 설치 없이 실제 ASGI 요청·응답을 검증함
    messages = []
    delivered = False
    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {'type': 'http.request', 'body': body, 'more_body': False}
        await asyncio.Event().wait()
    async def send(message):
        messages.append(message)
        if on_send is not None:
            on_send(message)
    scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'},
             'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path.split('?', 1)[0],
             'raw_path': path.split('?', 1)[0].encode(), 'query_string': path.partition('?')[2].encode(), 'root_path': '',
             'headers': [(b'host', b'test'), *headers], 'client': ('127.0.0.1', 12345),
             'server': ('test', 80)}
    await main.app(scope, receive, send)
    start = next(m for m in messages if m['type'] == 'http.response.start')
    content = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    response_headers = dict(start['headers'])
    if b'application/json' in response_headers.get(b'content-type', b''):
        content = json.loads(content)
    return start['status'], content, response_headers


def integrated_result():
    return {'librosa': {'duration': 120.5, 'bpm': 120.0, 'energy': 0.25,
                        'highlight_candidates': [{'start': 10, 'end': 40}]},
            'playback': {'merged_segments': [], 'anchors': {},
                         'playback_modes': {'A': [{'start': 10, 'end': 40}], 'B': [], 'C': [{'start': 0, 'end': 120.5}]},
                         'playback_durations': {'A': 30, 'B': 0, 'C': 120.5}},
            'ai_structure': {'path': '제외할 경로', 'beats': [0.5, 1.0], 'segments': []},
            'analysis_method': 'integrated_analysis_probe_v1', 'ai_model': 'harmonix-all',
            'duration_difference': 0, 'review_required': True, 'warnings': [], 'elapsed_seconds': 1.0}


class ApiSQLiteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = self.root / 'audio'
        self.audio.mkdir()
        self.db = self.root / 'data' / 'christmas.db'
        database_manager.initialize_database(self.db)
        patcher = patch.multiple(main, PROJECT_DIR=self.root, AUDIO_DIR=self.audio, DB_PATH=self.db)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 기존 회귀 검증에서는 외부 이미지 다운로드를 실행하지 않음
        self.cover_mock = self.enterContext(patch.object(main, "ensure_registered_cover"))
        # 실제 원본 JSON에 접근하지 않음을 확인하기 위한 감시 파일
        self.legacy = self.db.parent / 'songs.json'
        self.legacy.write_bytes(b'legacy JSON must not be read or changed')

    def api(self, method, path, expected=200, body=b'', headers=()):
        status, result, response_headers = asyncio.run(call_api(method, path, body, headers))
        self.assertEqual(status, expected, result)
        return result, response_headers

    def request(self):
        result, _ = self.api('POST', '/api/requests?auto_process=false', 201,
            json.dumps({'title': '겨울: 노래', 'artist': '가수', 'source_url': 'https://www.youtube.com/watch?v=abcdefghijk'}).encode(),
            [(b'content-type', b'application/json')])
        return result['request']['request_id']

    def prepare(self, rid):
        result, _ = self.api('POST', f'/api/requests/{rid}/prepare')
        return result

    def reserved_file(self, rid):
        info = self.prepare(rid)
        path = self.audio / info['audio_filename']
        path.write_bytes(b'fake audio bytes')
        return info, path

    def registered(self):
        rid = self.request()
        info, path = self.reserved_file(rid)
        with patch.object(main, 'analyze_integrated', return_value=integrated_result()):
            result, _ = self.api('POST', f'/api/requests/{rid}/analyze')
        return rid, result['song'], path

    def row(self, rid):
        return next(r for r in data_repository.load_requests(self.db)['requests'] if r['request_id'] == rid)

    def test_request_and_prepare(self):
        self.assertEqual(self.api('GET', '/health')[0], {'status': 'healthy'})
        self.assertEqual(self.api('GET', '/')[0]['status'], 'running')
        rid = self.request()
        self.assertEqual(rid, 'request_0001')
        info = self.prepare(rid)
        self.assertEqual(info['audio_filename'], 'song_0001_겨울_ 노래 - 가수.mp3')
        self.assertEqual(self.prepare(rid), info)
        self.assertEqual(self.api('GET', '/api/requests')[0]['requests'][0], self.row(rid))
        self.assertEqual(data_repository.load_id_counters(self.db)['last_song_id'], 1)
        self.assertEqual(self.legacy.read_bytes(), b'legacy JSON must not be read or changed')

    def test_register_and_read_audio(self):
        rid, song, path = self.registered()
        sid = song['id']
        row = self.row(rid)
        self.assertEqual((row['status'], row['song_id'], row['reserved_song_id'], row['audio_filename']),
                         ('registered', sid, None, None))
        self.assertEqual(self.api('GET', '/api/songs')[0]['songs'], [song])
        self.assertEqual(self.api('GET', f'/api/songs/{sid}')[0]['song'], song)
        self.assertEqual(self.api('GET', f'/api/songs/{sid}/audio')[0], path.read_bytes())
        self.assertEqual(self.api('HEAD', f'/api/songs/{sid}/audio')[0], b'')
        self.assertEqual(self.api('GET', f'/api/songs/{sid}/audio', 206, headers=[(b'range', b'bytes=0-3')])[0], b'fake')
        self.api('POST', f'/api/requests/{rid}/analyze', 409)
        self.api('DELETE', f'/api/requests/{rid}', 409)

    def test_download_flow(self):
        rid = self.request()
        def download(url, path):
            self.assertEqual(self.row(rid)['status'], 'importing')
            path.write_bytes(b'fake audio bytes')
        def publish(partial, destination):
            destination.write_bytes(partial.read_bytes())
            return {'bytes': destination.stat().st_size}
        with patch.object(main, 'download_mp3', side_effect=download), patch.object(main, 'publish_mp3', side_effect=publish), patch.object(main, 'analyze_integrated', return_value=integrated_result()):
            result, _ = self.api('POST', f'/api/requests/{rid}/download')
        self.assertIn('download', result)
        self.assertIn('import', result)
        self.assertEqual(self.row(rid)['status'], 'registered')
        self.assertEqual(list(self.audio.glob('*.part')), [])

    def test_import_flow(self):
        rid = self.request()
        def publish(partial, destination):
            destination.write_bytes(partial.read_bytes())
            return {'bytes': destination.stat().st_size}
        with patch.object(main, 'publish_mp3', side_effect=publish), patch.object(main, 'analyze_integrated', return_value=integrated_result()):
            result, _ = self.api('POST', f'/api/requests/{rid}/import', body=b'fake audio bytes', headers=[(b'content-type', b'audio/mpeg')])
        self.assertIn('import', result)
        self.assertEqual(self.row(rid)['status'], 'registered')

    def test_download_failure_retains_reservation(self):
        rid = self.request()
        with patch.object(main, 'download_mp3', side_effect=main.AudioDownloadError('모의 오류')):
            self.api('POST', f'/api/requests/{rid}/download', 502)
        row = self.row(rid)
        self.assertEqual((row['status'], row['reserved_song_id']), ('waiting_audio', 'song_0001'))
        self.assertEqual(list(self.audio.iterdir()), [])
        self.assertEqual(self.prepare(rid)['song_id'], 'song_0001')

    def test_analysis_failure_retains_reservation(self):
        rid = self.request()
        info, path = self.reserved_file(rid)
        with patch.object(main, 'analyze_integrated', side_effect=RuntimeError('모의 오류')):
            self.api('POST', f'/api/requests/{rid}/analyze', 500)
        self.assertEqual(self.row(rid)['status'], 'waiting_audio')
        self.assertTrue(path.exists())
        self.assertEqual(self.prepare(rid)['song_id'], info['song_id'])

    def test_registration_rollback(self):
        rid = self.request()
        info, path = self.reserved_file(rid)
        with database_manager.transaction(self.db) as db:
            db.execute("CREATE TRIGGER reject_registration BEFORE UPDATE ON requests WHEN NEW.status = 'registered' BEGIN SELECT RAISE(ABORT, '모의 오류'); END")
        with patch.object(main, 'analyze_integrated', return_value=integrated_result()):
            self.api('POST', f'/api/requests/{rid}/analyze', 500)
        with database_manager.transaction(self.db) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM songs').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM audio_analysis').fetchone()[0], 0)
        self.assertEqual(self.row(rid)['status'], 'waiting_audio')
        self.assertEqual(self.row(rid)['reserved_song_id'], info['song_id'])
        self.assertTrue(path.exists())

    def test_delete_request(self):
        rid = self.request()
        _, path = self.reserved_file(rid)
        self.api('DELETE', f'/api/requests/{rid}')
        self.assertFalse(path.exists())
        self.assertEqual(self.api('GET', '/api/requests')[0]['total'], 0)
        self.assertEqual(self.request(), 'request_0002')
        self.assertEqual(self.prepare('request_0002')['song_id'], 'song_0002')

    def test_delete_song_cascade_and_order(self):
        rid, first, path = self.registered()
        _, second, _ = self.registered()
        _, third, _ = self.registered()
        pid = database_manager.generate_id('playlist', self.db)
        with database_manager.transaction(self.db) as db:
            db.execute('INSERT INTO playlists VALUES (?,?,?,?,?)', (pid, '목록', None, 't', 't'))
            for pos, sid in enumerate([second['id'], first['id'], third['id']], 1):
                db.execute('INSERT INTO playlist_songs(playlist_id,song_id,position,added_at) VALUES (?,?,?,?)', (pid, sid, pos, 't'))
        result, _ = self.api('DELETE', f"/api/songs/{first['id']}")
        self.assertEqual(result['deleted_request_ids'], [rid])
        self.assertEqual(result['updated_playlists'], [{'playlist_id': pid, 'removed_count': 1}])
        self.assertFalse(path.exists())
        with database_manager.transaction(self.db) as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT song_id,position FROM playlist_songs ORDER BY position')], [(second['id'], 1), (third['id'], 2)])
            self.assertEqual(db.execute('SELECT count(*) FROM audio_analysis').fetchone()[0], 2)
        self.assertEqual(self.api('GET', '/api/requests')[0]['total'], 2)
        self.assertEqual(data_repository.load_id_counters(self.db)['last_song_id'], 3)

    def test_delete_rollback(self):
        rid, song, path = self.registered()
        original = Path.unlink
        def fail(target, *args, **kwargs):
            if target == path:
                raise PermissionError('모의 파일 잠금')
            return original(target, *args, **kwargs)
        with patch.object(Path, 'unlink', fail):
            self.api('DELETE', f"/api/songs/{song['id']}", 500)
        self.assertTrue(path.exists())
        self.assertEqual(self.row(rid)['status'], 'registered')
        self.assertEqual(self.api('GET', '/api/songs')[0]['songs'], [song])

    def test_playback_reference_blocks_delete(self):
        _, song, path = self.registered()
        with database_manager.transaction(self.db) as db:
            db.execute("INSERT INTO playback_items(song_id,position,status,playback_mode,created_at) VALUES (?,1,'PLAYED','B','t')", (song['id'],))
        self.api('DELETE', f"/api/songs/{song['id']}", 409)
        self.assertTrue(path.exists())
        self.assertEqual(self.api('GET', '/api/songs')[0]['total'], 1)

    def test_startup_keeps_data(self):
        rid = self.request()
        async def startup():
            async with main.lifespan(main.app):
                self.assertEqual(self.row(rid)['status'], 'received')
        asyncio.run(startup())
        self.assertEqual(self.request(), 'request_0002')


if __name__ == '__main__':
    unittest.main()
