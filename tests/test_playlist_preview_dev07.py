"""외부 요청 없이 목록의 순서, 오류 처리와 운영 데이터 분리를 검사한다."""
import asyncio
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from threading import BoundedSemaphore
from unittest.mock import patch

from backend import database_manager, main, playlist_preview as preview
from backend.audio_downloader import normalize_youtube_url
from tools.verify_music_pipeline import call_api


KEY = 'PLtest_1234567890-abcdef'
URL = 'https://music.youtube.com/playlist?list=' + KEY
SONG = 'https://music.youtube.com/watch?v=Abcdefg_123'
ROUTE = '/api/music/playlist-preview'


def response(rows, code=0, warning='', **fields):
    data = {'_type': 'playlist', 'id': KEY, 'title': '겨울 &amp; 봄', 'entries': rows, **fields}
    return subprocess.CompletedProcess([], code, json.dumps(data, ensure_ascii=False), warning)


def post(url):
    return asyncio.run(call_api(main.app, 'POST', ROUTE, {'source_url': url}))


class PlaylistPreviewTests(unittest.TestCase):
    def test_supported_links(self):
        for link in (URL, URL + '&si=abc', SONG + '&list=' + KEY + '&index=3',
                     'https://youtu.be/Abcdefg_123?list=' + KEY,
                     'https://m.youtube.com/playlist?list=' + KEY,
                     'https://www.youtube.com/playlist?list=' + KEY):
            self.assertEqual(preview.playlist_id(link), KEY)
        self.assertEqual(normalize_youtube_url(SONG + '&list=' + KEY), SONG)
        for key in ('OLAK5uy_album_123', 'RDCLAK5uy_mix_123'):
            self.assertEqual(preview.playlist_id(URL.replace(KEY, key)), key)

    def test_invalid_or_personal_links_do_not_start_extractor(self):
        with patch.object(preview.subprocess, 'run') as run:
            for link in (SONG, URL + '&list=', URL + '&list=' + KEY, URL + '%23',
                         URL.replace('music.youtube.com', 'music.youtube.com.example.org'),
                         URL.replace('music.', 'x@music.'), URL.replace('.com', '.com:80'),
                         URL.replace('https:', 'ftp:'), URL.replace('/playlist', '/other'),
                         URL.replace(KEY, 'WL'), URL.replace(KEY, 'RDAbcdefg_123'),
                         URL.replace(KEY, 'x'), URL + '%0A', URL + '\nhello'):
                with self.subTest(link=link):
                    self.assertEqual(post(link)[0], 400)
            for link in (None, '', URL + 'a' * 2048):
                self.assertEqual(post(link)[0], 422)
            run.assert_not_called()

    def test_metadata_only(self):
        with patch.object(preview.subprocess, 'run', return_value=response([])) as run:
            data = preview.preview(SONG + '&index=8&list=' + KEY + '&si=discard')
        args = run.call_args.args[0]
        self.assertEqual(args[-2:], ['--', 'https://www.youtube.com/playlist?list=' + KEY])
        for option in ('--ignore-config', '--flat-playlist', '--yes-playlist', '--simulate',
                       '--skip-download', '--no-cache-dir', '--dump-single-json'):
            self.assertIn(option, args)
        for option in ('--playlist-end', '--playlist-items', '--no-playlist'):
            self.assertNotIn(option, args)
        self.assertFalse(run.call_args.kwargs.get('shell'))
        self.assertGreater(run.call_args.kwargs['timeout'], 0)
        self.assertEqual(data['source_url'], URL)
        self.assertEqual(data['items'], [])
        self.assertFalse(data['partial'])

    def test_preserve_repeats_and_distinguish_channel_from_artist(self):
        first = dict(id='Abcdefg_123', title='동영상', track='실제 곡명', duration_string='3:07',
                     artists=[{'name': '가수 A'}, '가수 B'], channel='다른 채널')
        second = dict(id='Abcdefg_124', title='[MV] 같은 제목', uploader='채널 - Topic')
        with patch.object(preview.subprocess, 'run', return_value=response(
                [first, second, first], uploader='제작자', playlist_count=3)):
            data = preview.preview(URL)
        self.assertEqual((data['title'], data['owner']), ('겨울 & 봄', '제작자'))
        self.assertEqual(data['unavailable_count'], 0)
        self.assertFalse(data['partial'])
        a, b, c = data['items']
        self.assertEqual((a['title'], a['artist'], a['duration']), ('실제 곡명', '가수 A, 가수 B', 187))
        self.assertEqual((b['title'], b['artist'], b['artist_source']), ('[MV] 같은 제목', '채널', 'channel'))
        self.assertEqual([x['position'] for x in (a, b, c)], [1, 2, 3])
        self.assertEqual(a['video_id'], c['video_id'])
        self.assertEqual(c['source_url'], SONG)

    def test_private_deleted_and_unavailable_positions(self):
        rows = [None, {'id': 'bad'}, {'title': '[Private video]'}, {'title': '[Deleted video]'},
                {'availability': 'needs_auth'}, {'is_playable': False}, {'live_status': 'is_upcoming'},
                {'title': '이후 곡', 'id': 'Abcdefg_123'}]
        with patch.object(preview.subprocess, 'run', return_value=response(rows)):
            data = preview.preview(URL)
        self.assertEqual(data['unavailable_count'], 7)
        self.assertEqual([x['unavailable_reason'] for x in data['items']],
                         ['정보 없음', '정보 없음', '비공개', '삭제됨', '로그인 필요', '접근 불가', '라이브 또는 예정', None])
        self.assertEqual(data['items'][-1]['position'], 8)
        self.assertIsNone(data['items'][1]['source_url'])

    def test_no_hundred_song_cutoff(self):
        rows = [dict(id=f'{i:011d}', title=str(i), playlist_index=i) for i in range(1, 206)]
        with patch.object(preview.subprocess, 'run', return_value=response(rows, playlist_count='205')):
            data = post(URL)[1]
        self.assertEqual(data['count'], 205)
        self.assertFalse(data['partial'])
        self.assertEqual([x['position'] for x in data['items']], list(range(1, 206)))
        self.assertEqual([x['video_id'] for x in data['items']], [x['id'] for x in rows])

    def test_partial_page_and_gaps_are_not_silent(self):
        rows = [dict(id='Abcdefg_123')]
        for reply in (response(rows, 1), response(rows, playlist_count=10),
                      response(rows, warning='WARNING: Incomplete data received')):
            with patch.object(preview.subprocess, 'run', return_value=reply):
                data = preview.preview(URL)
                self.assertTrue(data['partial'])
                self.assertEqual(data['count'], 1)
        with patch.object(preview.subprocess, 'run', return_value=response(rows + [{'playlist_index': 4}])):
            data = preview.preview(URL)
            self.assertTrue(data['partial'])
            self.assertEqual([x['position'] for x in data['items']], [1, 4])

    def test_service_errors(self):
        for error, expected in (('ERROR: Private playlist', 403), ('HTTP Error 429', 429),
                                ('No module named yt_dlp', 503), ('Unknown', 502),
                                ('CERTIFICATE_VERIFY_FAILED', 502)):
            reply = subprocess.CompletedProcess([], 1, 'invalid', error + ' internal details')
            with patch.object(preview.subprocess, 'run', return_value=reply):
                status, data, _ = post(URL)
                self.assertEqual(status, expected)
                self.assertNotIn('internal details', data['detail'])
        for exc, expected in ((subprocess.TimeoutExpired('yt-dlp', 65), 504), (OSError(), 503)):
            with patch.object(preview.subprocess, 'run', side_effect=exc):
                self.assertEqual(post(URL)[0], expected)

    def test_unexpected_response(self):
        for reply in (response([], id='WRONG'), response([], _type='video'), response(None)):
            with patch.object(preview.subprocess, 'run', return_value=reply):
                self.assertEqual(post(URL)[0], 502)
        with patch.object(preview.subprocess, 'run', return_value=response([], availability='private')):
            self.assertEqual(post(URL)[0], 403)

    def test_slot_released_after_failure(self):
        gate = BoundedSemaphore(1)
        with patch.object(preview, '_SLOTS', gate), patch.object(preview.subprocess, 'run') as run:
            with gate:
                self.assertEqual(post(URL)[0], 429)
                run.assert_not_called()
            run.side_effect = [OSError(), response([])]
            self.assertEqual(post(URL)[0], 503)
            self.assertEqual(post(URL)[0], 200)

    def test_preview_never_registers_downloads_or_analyzes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.sqlite3'
            database_manager.initialize_database(path)
            before = {f.name: f.read_bytes() for f in path.parent.iterdir() if f.is_file()}
            with (patch.object(main, 'DB_PATH', path), patch.object(main, 'download_mp3') as download,
                  patch.object(main, 'analyze_integrated') as analyze,
                  patch.object(database_manager, 'transaction') as transaction,
                  patch.object(preview.subprocess, 'run', return_value=response([dict(id='Abcdefg_123')]))):
                status, data, headers = post(URL)
                self.assertEqual(status, 200)
                self.assertEqual(data['count'], 1)
                self.assertEqual(headers[b'cache-control'], b'no-store')
                download.assert_not_called()
                analyze.assert_not_called()
                transaction.assert_not_called()
            self.assertEqual(before, {f.name: f.read_bytes() for f in path.parent.iterdir() if f.is_file()})

    def test_frontend_resources(self):
        status, html, _ = asyncio.run(call_api(main.app, 'GET', '/player/'))
        self.assertEqual(status, 200)
        for relative in ('css/playlist_preview.css', 'js/playlist_preview.js', 'js/audio_rank_search.js'):
            self.assertIn(relative.encode(), html)
            self.assertEqual(asyncio.run(call_api(main.app, 'GET', '/player/' + relative))[0], 200)
        self.assertLess(html.index(b'js/playlist_preview.js'), html.index(b'js/audio_rank_search.js'))
        self.assertIn(b'id="reviewBadge"', html)
        self.assertIn(b'safari=S2', html)


if __name__ == '__main__':
    unittest.main()
