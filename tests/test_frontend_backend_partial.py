"""STEP 10-3-1 독립 기능 검증: 외부 조회는 모의 응답, 파일/DB는 임시 경로를 사용한다."""
import asyncio
import json
import os
import sqlite3
import subprocess
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import requests
from backend import main, music_metadata, cover_manager, database_manager as dm, data_repository
from test_api_sqlite import call_api
import test_playback_api


class FrontendBackendTests(unittest.TestCase):
    # 기존 임시 DB 구성과 음원 생성 도우미만 재사용하며 테스트 자체는 변경하지 않는다.
    setUp = test_playback_api.PlaybackApiTests.setUp
    api = test_playback_api.PlaybackApiTests.api
    make_song = test_playback_api.PlaybackApiTests.make_song
    queue = test_playback_api.PlaybackApiTests.queue
    start = test_playback_api.PlaybackApiTests.start
    identity = staticmethod(test_playback_api.PlaybackApiTests.identity)
    history = test_playback_api.PlaybackApiTests.history

    def lookup(self, url='https://music.youtube.com/watch?v=abcdefghijk&si=test', expected=200):
        return self.api('POST', '/api/music/metadata', {'source_url': url}, expected)

    def response(self, items, status=200):
        response = Mock(status_code=status)
        response.json.return_value = {'items': items}
        return response

    def item(self, *, search=False):
        return {'id': {'videoId': 'abcdefghijk'} if search else 'abcdefghijk',
                'snippet': {'title': 'Snow &amp; Christmas (Official Audio)', 'channelTitle': 'Singer - Topic',
                            'thumbnails': {'high': {'url': 'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg'}}}}

    def dump(self):
        with dm.transaction(self.db, immediate=False) as db:
            return list(db.iterdump())

    def test_search_read_only(self):
        before = self.dump()
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER': 'official', 'YOUTUBE_API_KEY': 'test-secret'}), \
             patch.object(music_metadata.requests, 'get', return_value=self.response([self.item(search=True)])) as get, \
             patch.object(main, 'download_mp3') as download, patch.object(main, 'analyze_integrated') as analyze:
            result = self.api('GET', '/api/music/search?' + urlencode({'title': '겨울', 'artist': '가수', 'limit': 5}))
        self.assertEqual(result['query'], '겨울 가수')
        item = result['items'][0]
        self.assertEqual(item['video_id'], 'abcdefghijk')
        self.assertEqual(item['title'], 'Snow & Christmas (Official Audio)')
        self.assertEqual(item['artist'], 'Singer')
        self.assertFalse(item['official_verified'])
        self.assertEqual(item['metadata_status'], 'inferred')
        self.assertEqual(get.call_args.kwargs['params']['maxResults'], 5)
        self.assertEqual(get.call_args.kwargs['params']['videoCategoryId'], '10')
        self.assertNotIn('test-secret', json.dumps(result))
        self.assertEqual(self.dump(), before)
        self.assertEqual(list(self.audio.iterdir()), [])
        download.assert_not_called(); analyze.assert_not_called()

    def test_metadata_url_normalization(self):
        before = self.dump()
        metadata = {'id': 'abcdefghijk', 'track': '눈', 'artists': ['가수']}
        with patch.dict(os.environ, {'YOUTUBE_API_KEY': ''}), \
             patch.object(music_metadata.requests, 'get') as get, \
             patch.object(cover_manager.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(metadata), '')) as run:
            result = self.lookup()
            self.assertEqual(result['source_url'], 'https://music.youtube.com/watch?v=abcdefghijk')
            self.assertEqual(run.call_args.args[0][-1], result['source_url'])
            self.assertEqual(self.lookup('https://youtu.be/abcdefghijk')['video_id'], 'abcdefghijk')
        get.assert_not_called()
        self.assertEqual(before, self.dump())
        self.assertEqual(list(self.audio.iterdir()), [])

    def test_invalid_url_and_query_do_not_call_provider(self):
        with patch.object(music_metadata.requests, 'get') as get, patch.object(cover_manager, 'get_metadata') as extract:
            for url in ('https://youtube.com.evil.example/watch?v=abcdefghijk', 'http://127.0.0.1/', 'https://youtube.com/playlist?list=x'):
                self.lookup(url, 400)
            self.api('GET', '/api/music/search', expected=400)
            self.api('GET', '/api/music/search?q=x&limit=26', expected=422)
        get.assert_not_called()
        extract.assert_not_called()

    def test_missing_key(self):
        # 명시적으로 공식 검색을 선택하면 기존 키 정책이 적용되며 URL 조회는 독립적임
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER': 'official', 'YOUTUBE_API_KEY': ''}), patch.object(music_metadata.requests, 'get') as get, \
             patch.object(cover_manager, 'get_metadata', return_value={'id': 'abcdefghijk', 'track': '곡', 'artist': '가수'}):
            self.api('GET', '/api/music/search?q=x', expected=503)
            self.assertEqual(self.lookup()['title'], '곡')
        get.assert_not_called()

    def test_quota_and_secret_not_exposed(self):
        response = self.response([], 403)
        response.json.return_value = {'error': {'message': 'test-secret', 'errors': [{'reason': 'quotaExceeded'}]}}
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER': 'official', 'YOUTUBE_API_KEY': 'test-secret'}), patch.object(music_metadata.requests, 'get', return_value=response):
            data = self.api('GET', '/api/music/search?q=x', expected=429)
        self.assertNotIn('test-secret', json.dumps(data))

    def test_timeout_and_network_error(self):
        # 기존 검색 오류 규격과 새 URL 조회 오류 규격을 모두 검증함
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER': 'official', 'YOUTUBE_API_KEY': 'test-secret'}):
            for exc, code in ((requests.Timeout('test-secret'), 504), (requests.ConnectionError('test-secret'), 502)):
                with patch.object(music_metadata.requests, 'get', side_effect=exc):
                    data = self.api('GET', '/api/music/search?q=x', expected=code)
                    self.assertNotIn('test-secret', json.dumps(data))
            for exc, code in ((subprocess.TimeoutExpired('test-secret', 40), 504), (cover_manager.CoverError('test-secret'), 502)):
                with patch.object(cover_manager, 'get_metadata', side_effect=exc):
                    data = self.lookup(expected=code)
                    self.assertNotIn('test-secret', json.dumps(data))

    def test_empty_search_and_missing_video(self):
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER': 'official', 'YOUTUBE_API_KEY': 'key'}), patch.object(music_metadata.requests, 'get', return_value=self.response([])), \
             patch.object(cover_manager, 'get_metadata', side_effect=cover_manager.MetadataUnavailable('모의 오류')):
            self.assertEqual(self.api('GET', '/api/music/search?q=x')['items'], [])
            self.lookup(expected=404)

    def test_invalid_provider_payload(self):
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER': 'official', 'YOUTUBE_API_KEY': 'key'}), patch.object(music_metadata.requests, 'get', return_value=self.response([{'id': 'invalid'}])), \
             patch.object(cover_manager, 'get_metadata', return_value={'id': 'invalid'}):
            self.api('GET', '/api/music/search?q=x', expected=502)
            self.lookup(expected=502)

    def test_untrusted_thumbnail_and_missing_channel(self):
        item = {'id': 'abcdefghijk', 'title': '곡', 'channel': None,
                'thumbnails': [{'url': 'https://evil.example/x', 'width': 900, 'height': 900}]}
        with patch.object(cover_manager, 'get_metadata', return_value=item):
            result = self.lookup()
        self.assertIsNone(result['thumbnail_url'])
        self.assertEqual(result['metadata_status'], 'incomplete')
        self.assertEqual(result['artist'], '아티스트 미상')

    def test_restore_all_preserves_current_lock_and_history(self):
        first, second = self.make_song(), self.make_song()
        third, fourth = self.make_song(add=False), self.make_song(add=False)
        self.make_song(add=False, audio=False)
        current = self.start()['current']
        row = self.queue()['waiting'][0]
        self.api('PATCH', f"/api/playback/queue/{row['playback_id']}/lock", {'is_locked': True, 'created_at': row['created_at']})
        before_history = self.history()
        counters = data_repository.load_id_counters(self.db)
        available = self.api('GET', '/api/playlist/available')
        with patch.object(main, 'download_mp3') as download, patch.object(main, 'analyze_integrated') as analyze:
            restored = self.api('POST', '/api/playlist/restore-all')
        self.assertEqual(restored['restored_song_ids'], [s['id'] for s in available['songs']])
        self.assertEqual(restored['restored_song_ids'], [third, fourth])
        self.assertEqual(restored['playlist']['song_ids'], [first, second, third, fourth])
        state = self.queue()
        self.assertEqual(state['current'], current)
        self.assertEqual(state['waiting'][0]['song_id'], second)
        self.assertTrue(state['waiting'][0]['is_locked'])
        self.assertEqual(self.history(), before_history)
        self.assertEqual(data_repository.load_id_counters(self.db), counters)
        download.assert_not_called(); analyze.assert_not_called()
        before = self.dump()
        self.assertEqual(self.api('POST', '/api/playlist/restore-all')['restored_count'], 0)
        self.assertEqual(self.dump(), before)

    def test_restore_all_deduplicates_youtube_aliases(self):
        a, b, c = [self.make_song(add=False) for _ in range(3)]
        with dm.transaction(self.db) as db:
            for sid, url in zip((a,b,c), ('https://youtu.be/abcdefghijk', 'https://music.youtube.com/watch?v=abcdefghijk', 'https://www.youtube.com/watch?v=lmnopqrstuv')):
                db.execute('UPDATE songs SET source_url=? WHERE song_id=?', (url,sid))
        result = self.api('POST', '/api/playlist/restore-all')
        self.assertEqual(result['restored_song_ids'], [a,c])

    def test_restore_all_pending_and_unanalyzed_excluded(self):
        pending, unanalyzed, available = [self.make_song(add=False) for _ in range(3)]
        url = 'https://www.youtube.com/watch?v=abcdefghijk'
        with dm.transaction(self.db) as db:
            db.execute('UPDATE songs SET source_url=? WHERE song_id=?', (url, pending))
            db.execute('UPDATE audio_analysis SET analyzed=0 WHERE song_id=?', (unanalyzed,))
        with patch.object(main, 'pending_auto_requests', return_value=[{'source_url': url, 'processing_state': 'queued'}]):
            result = self.api('POST', '/api/playlist/restore-all')
        self.assertEqual(result['restored_song_ids'], [available])

    def test_mode_change_does_not_restore_removed_song(self):
        first, second = self.make_song(), self.make_song()
        current = self.start()['current']
        waiting = self.queue()['waiting'][0]
        self.api('DELETE', f"/api/playlist/songs/{waiting['playlist_item_id']}")
        for mode in ('C', 'A', 'B', 'C'):
            state = self.api('POST', '/api/playback/sync', {'playback_mode': mode})
            self.assertEqual(state['current'], current)
            self.assertEqual(state['waiting'], [])
            self.assertEqual(self.api('GET', '/api/playlist')['playlist']['song_ids'], [first])
            self.assertEqual(self.api('GET', '/api/playlist/available')['songs'][0]['id'], second)

    def test_restore_all_rollback(self):
        self.make_song(add=False); self.make_song(add=False)
        before = self.dump()
        with patch.object(main, 'sync_playback_membership', side_effect=sqlite3.OperationalError('모의 오류')):
            self.api('POST', '/api/playlist/restore-all', expected=500)
        self.assertEqual(self.dump(), before)

    def create_static(self):
        ui = self.root / 'frontend' / 'ui_preview'
        (ui / 'js').mkdir(parents=True)
        (ui / 'index.html').write_text('<html>test</html>', encoding='utf-8')
        (ui / 'js' / 'mock_provider.js').write_text('const x = 1;', encoding='utf-8')
        (self.root / 'fonts').mkdir()
        (self.root / 'fonts' / 'sample.otf').write_bytes(b'fake font')
        return ui

    def raw(self, path):
        return asyncio.run(call_api('GET', path))

    def test_static_files_and_root(self):
        self.create_static()
        self.assertEqual(self.raw('/player')[0], 307)
        status, data, headers = self.raw('/player/')
        self.assertEqual((status, data), (200, b'<html>test</html>'))
        self.assertEqual(headers[b'x-content-type-options'], b'nosniff')
        self.assertEqual(self.raw('/player/js/mock_provider.js')[:2], (200, b'const x = 1;'))
        self.assertEqual(self.raw('/fonts/sample.otf')[:2], (200, b'fake font'))
        self.assertEqual(self.raw('/player/fonts/sample.otf')[:2], (200, b'fake font'))
        self.assertEqual(self.raw('/')[1]['status'], 'running')

    def test_static_secret_and_path_traversal_blocked(self):
        ui = self.create_static()
        (ui / '.env').write_text('secret')
        (ui / 'test.db').write_bytes(b'db')
        (ui / 'secret.json').write_text('{}')
        for path in ('/player/.env', '/player/test.db', '/player/secret.json', '/player/../../data/christmas.db',
                     '/player/../index.html', '/data/christmas.db', '/backend/main.py', '/fonts/../data/christmas.db', '/.env'):
            self.assertEqual(self.raw(path)[0], 404, path)

    def test_static_symlink_and_missing_preview(self):
        self.assertEqual(self.raw('/player/')[0], 404)
        ui = self.create_static()
        outside = self.root / 'outside.js'
        outside.write_text('secret')
        try:
            (ui / 'link.js').symlink_to(outside)
        except OSError:
            self.skipTest('환경에서 심볼릭 링크 생성을 허용하지 않음')
        self.assertEqual(self.raw('/player/link.js')[0], 404)


if __name__ == '__main__':
    unittest.main()
