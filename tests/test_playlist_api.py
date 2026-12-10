"""단일 플레이리스트 API 및 자동 음원 신청의 통합 검증."""
import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main, database_manager, data_repository
from test_api_sqlite import call_api, integrated_result


class PlaylistApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = self.root / 'audio'
        self.audio.mkdir()
        self.db = self.root / 'data' / 'christmas.db'
        database_manager.initialize_database(self.db)
        patcher = patch.multiple(main, PROJECT_DIR=self.root, AUDIO_DIR=self.audio, DB_PATH=self.db,
                                 active_auto_requests=set())
        patcher.start()
        self.addCleanup(patcher.stop)
        # 기존 회귀 검증에서는 외부 이미지 다운로드를 실행하지 않음
        self.cover_mock = self.enterContext(patch.object(main, "ensure_registered_cover"))
        self.download = self.enterContext(patch.object(main, 'download_mp3', side_effect=self.fake_download))
        self.publish = self.enterContext(patch.object(main, 'publish_mp3', side_effect=self.fake_publish))
        self.analyze = self.enterContext(patch.object(main, 'analyze_integrated', return_value=integrated_result()))

    @staticmethod
    def fake_download(url, path):
        path.write_bytes(b'fake audio bytes')

    @staticmethod
    def fake_publish(partial, destination):
        destination.write_bytes(partial.read_bytes())
        return {'bytes': destination.stat().st_size}

    @staticmethod
    def payload(video='abcdefghijk', url=None, title='겨울 노래'):
        return {'title': title, 'artist': '가수', 'source_url': url or f'https://music.youtube.com/watch?v={video}&si=abc'}

    async def async_api(self, method, path, expected=200, payload=None):
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else b''
        headers = [(b'content-type', b'application/json')] if payload is not None else []
        status, data, _ = await call_api(method, path, body, headers)
        self.assertEqual(status, expected, data)
        return data

    def api(self, method, path, expected=200, payload=None):
        return asyncio.run(self.async_api(method, path, expected, payload))

    def submit(self, video='abcdefghijk', url=None, title='겨울 노래', expected=201, manual=False):
        return self.api('POST', '/api/requests' + ('?auto_process=false' if manual else ''), expected,
                        self.payload(video, url, title))

    def playlist(self):
        return self.api('GET', '/api/playlist')['playlist']

    def available(self):
        return self.api('GET', '/api/playlist/available')['songs']

    def records(self):
        return self.api('GET', '/api/requests')['requests']

    def test_auto_registration_and_playlist(self):
        result = self.submit()
        self.assertTrue(result['processing'])
        self.assertEqual(result['request']['status'], 'received')
        self.assertEqual(self.records()[0]['status'], 'registered')
        self.assertEqual(self.playlist()['song_ids'], ['song_0001'])
        self.assertEqual(self.available(), [])
        self.assertEqual(self.api('GET', '/api/playlist')['pending_requests'], [])
        self.assertEqual(self.api('GET', '/api/songs')['total'], 1)
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.analyze.call_count, 1)

    def test_duplicate_video_aliases(self):
        self.submit()
        for url in ('https://youtu.be/abcdefghijk?si=other', 'https://www.youtube.com/watch?v=abcdefghijk',
                    'https://www.youtube.com/shorts/abcdefghijk'):
            self.submit(url=url, title='다른 제목', expected=409)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.download.call_count, 1)
        self.api('POST', '/api/playlist/songs', 409, {'song_id': 'song_0001'})

    def test_remove_readd_library(self):
        self.submit()
        item = self.playlist()['items'][0]
        before = self.api('GET', '/api/songs/song_0001')['song']
        self.api('DELETE', f"/api/playlist/songs/{item['item_id']}")
        self.assertEqual(self.playlist()['song_count'], 0)
        self.assertEqual([s['id'] for s in self.available()], ['song_0001'])
        self.assertTrue((self.audio / before['audio']['filename']).is_file())
        self.api('POST', '/api/playlist/songs', 201, {'song_id': 'song_0001'})
        self.assertEqual(self.available(), [])
        self.assertEqual(self.api('GET', '/api/songs/song_0001')['song'], before)
        self.assertEqual(self.analyze.call_count, 1)
        self.assertEqual(len(self.records()), 1)

    def test_resubmit_reuses_song_and_request_link(self):
        self.submit()
        item = self.playlist()['items'][0]
        self.api('DELETE', f"/api/playlist/songs/{item['item_id']}")
        result = self.submit(url='https://youtu.be/abcdefghijk', title='다른 제목')
        self.assertTrue(result['reused'])
        self.assertFalse(result['processing'])
        self.assertEqual(result['request']['song_id'], 'song_0001')
        self.assertEqual(result['request']['status'], 'registered')
        self.assertEqual(len(self.records()), 2)
        self.assertEqual(self.playlist()['song_ids'], ['song_0001'])
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.analyze.call_count, 1)
        self.assertEqual(data_repository.load_id_counters(self.db)['last_song_id'], 1)

    def test_missing_audio_deleted_and_can_be_requested_again(self):
        self.submit()
        item = self.playlist()['items'][0]
        self.api('DELETE', f"/api/playlist/songs/{item['item_id']}")
        next(self.audio.glob('*.mp3')).unlink()
        self.assertEqual(self.available(), [])
        self.api('POST', '/api/playlist/songs', 404, {'song_id': 'song_0001'})
        self.assertEqual(self.records(), [])
        self.submit()
        self.assertEqual(self.download.call_count, 2)
        self.assertEqual(self.playlist()['song_ids'], ['song_0002'])

    def test_order_and_remove(self):
        self.submit('abcdefghijk')
        self.submit('abcdefghijl')
        self.submit('abcdefghijm')
        ids = [x['item_id'] for x in self.playlist()['items']]
        self.api('PATCH', f'/api/playlist/songs/{ids[2]}/position', payload={'position': 1})
        self.assertEqual(self.playlist()['song_ids'], ['song_0003', 'song_0001', 'song_0002'])
        self.api('PUT', '/api/playlist/order', payload={'item_ids': ids})
        self.assertEqual(self.playlist()['song_ids'], ['song_0001', 'song_0002', 'song_0003'])
        self.api('PUT', '/api/playlist/order', 400, {'item_ids': ids[:2]})
        self.api('PATCH', f'/api/playlist/songs/{ids[0]}/position', 422, {'position': True})
        self.api('DELETE', '/api/playlist/songs/999', 404)
        self.api('DELETE', f'/api/playlist/songs/{ids[1]}')
        self.assertEqual([x['position'] for x in self.playlist()['items']], [1, 2])

    def test_download_failure_and_retry(self):
        self.download.side_effect = main.AudioDownloadError('모의 실패')
        self.submit()
        pending = self.api('GET', '/api/playlist')['pending_requests'][0]
        self.assertEqual(pending['processing_state'], 'failed')
        self.assertIn('HTTP 502', pending['processing_error'])
        self.assertEqual(self.records()[0]['reserved_song_id'], 'song_0001')
        self.download.side_effect = self.fake_download
        retry = self.submit(url='https://youtu.be/abcdefghijk')
        self.assertEqual(retry['request']['request_id'], 'request_0001')
        self.assertEqual(self.playlist()['song_ids'], ['song_0001'])
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.analyze.call_count, 1)

    def test_analysis_failure_retry_skips_download(self):
        self.analyze.side_effect = RuntimeError('모의 실패')
        self.submit()
        self.assertEqual(self.records()[0]['status'], 'waiting_audio')
        self.assertTrue(next(self.audio.glob('*.mp3')).is_file())
        self.analyze.side_effect = None
        self.submit()
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.analyze.call_count, 2)
        self.assertEqual(self.playlist()['song_count'], 1)

    def test_auto_registration_atomic_with_playlist(self):
        with database_manager.transaction(self.db) as db:
            db.execute("CREATE TRIGGER reject_item BEFORE INSERT ON playlist_songs BEGIN SELECT RAISE(ABORT, '모의 오류'); END")
        self.submit()
        self.assertEqual(self.api('GET', '/api/songs')['total'], 0)
        self.assertEqual(self.playlist()['song_count'], 0)
        self.assertEqual(self.records()[0]['status'], 'waiting_audio')
        self.assertEqual(self.records()[0]['reserved_song_id'], 'song_0001')
        with database_manager.transaction(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audio_analysis').fetchone()[0], 0)
            db.execute('DROP TRIGGER reject_item')
        self.submit()
        self.assertEqual(self.playlist()['song_count'], 1)
        self.assertEqual(self.download.call_count, 1)

    def test_concurrent_duplicate_and_manual_guard(self):
        started, finish = threading.Event(), threading.Event()
        def slow_download(url, path):
            started.set()
            if not finish.wait(5):
                raise RuntimeError('테스트 제한 시간 초과')
            self.fake_download(url, path)
        self.download.side_effect = slow_download
        async def flow():
            # HTTP 응답이 실제 다운로드 종료 전에 전송되는지 직접 확인함
            sent = []
            legacy = await self.async_api('POST', '/api/requests?auto_process=false', 201, self.payload())
            legacy_id = legacy['request']['request_id']
            first = asyncio.create_task(call_api('POST', '/api/requests', json.dumps(self.payload()).encode(),
                                                 [(b'content-type', b'application/json')], sent.append))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                self.assertEqual(next(m for m in sent if m['type'] == 'http.response.start')['status'], 201)
                self.assertTrue(any(m['type'] == 'http.response.body' and not m.get('more_body') for m in sent))
                pending = (await self.async_api('GET', '/api/playlist'))['pending_requests'][0]
                self.assertEqual(pending['processing_state'], 'downloading')
                await self.async_api('POST', '/api/requests', 409, self.payload(url='https://youtu.be/abcdefghijk'))
                await self.async_api('POST', '/api/requests/request_0002/prepare', 409)
                await self.async_api('DELETE', '/api/requests/request_0002', 409)
                await self.async_api('POST', f'/api/requests/{legacy_id}/download', 409)
            finally:
                finish.set()
                self.assertEqual((await first)[0], 201)
        asyncio.run(flow())
        self.assertEqual(self.playlist()['song_count'], 1)
        self.assertEqual(self.download.call_count, 1)

    def test_restart_recovers_interrupted_auto_request(self):
        rid = self.submit(manual=True)['request']['request_id']
        self.api('POST', f'/api/requests/{rid}/prepare')
        with database_manager.transaction(self.db) as db:
            db.execute("UPDATE requests SET auto_process=1,status='importing' WHERE request_id=?", (rid,))
        async def restart():
            async with main.lifespan(main.app):
                pass
        asyncio.run(restart())
        self.assertEqual(self.records()[0]['status'], 'waiting_audio')
        self.assertEqual(self.api('GET', '/api/playlist')['pending_requests'][0]['processing_state'], 'failed')
        self.submit()
        self.assertEqual(self.records()[0]['song_id'], 'song_0001')
        self.assertEqual(len(self.records()), 1)

    def test_legacy_requests_not_auto_processed_and_alias_library(self):
        first = self.submit(manual=True)['request']['request_id']
        second = self.submit(manual=True, url='https://youtu.be/abcdefghijk')['request']['request_id']
        self.assertEqual(self.api('GET', '/api/playlist')['pending_requests'], [])
        self.assertEqual(self.download.call_count, 0)
        for rid in (first, second):
            self.api('POST', f'/api/requests/{rid}/download')
        self.assertEqual(self.playlist()['song_count'], 0)
        self.assertEqual([x['id'] for x in self.available()], ['song_0001'])
        self.api('POST', '/api/playlist/songs', 201, {'song_id': 'song_0001'})
        self.assertEqual(self.available(), [])
        self.api('POST', '/api/playlist/songs', 409, {'song_id': 'song_0002'})

    def test_permanent_delete_compatible(self):
        self.submit()
        self.submit('abcdefghijl')
        self.api('DELETE', '/api/songs/song_0001')
        self.assertEqual(self.playlist()['song_ids'], ['song_0002'])
        self.assertEqual(self.playlist()['items'][0]['position'], 1)
        self.assertEqual(len(self.records()), 1)
        with database_manager.transaction(self.db) as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_invalid_source_no_request(self):
        self.submit(url='https://example.com/a.mp3', expected=422)
        self.assertEqual(self.records(), [])
        self.assertEqual(self.download.call_count, 0)


if __name__ == '__main__':
    unittest.main()
