"""커버 이미지 추출·변환·저장·API 연동 검증."""
import asyncio
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import cover_manager, main, database_manager
from tools.fetch_covers import fetch_registered_covers
from test_api_sqlite import call_api, integrated_result

# 외부 이미지 요청 없이 실제 디코딩 가능한 작은 PNG 생성에 사용하는 표준 PPM 데이터
JPEG_BYTES = b'\xff\xd8mock-jpeg\xff\xd9'


def fake_prepare(source, work):
    path = Path(work) / 'cover.jpg'
    path.write_bytes(JPEG_BYTES)
    return path


class CoverManagerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_square_priority_and_allowed_hosts(self):
        square = 'https://lh3.googleusercontent.com/test'
        wide = 'https://i.ytimg.com/vi/abcdefghijk/maxresdefault.jpg'
        meta = {'thumbnails': [{'url': wide, 'width': 1280, 'height': 720},
                               {'url': square, 'width': 512, 'height': 512},
                               {'url': 'https://evil.invalid/test', 'width': 900, 'height': 900}]}
        urls = cover_manager.thumbnail_candidates(meta, 'abcdefghijk')
        self.assertEqual(urls[:2], [square, wide])
        self.assertIn('https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg', urls)
        for url in ('http://i.ytimg.com/abc', 'https://i.ytimg.com.evil.com/a',
                    'https://i.ytimg.com:444/a', 'https://user@i.ytimg.com/a'):
            self.assertFalse(cover_manager.allowed_thumbnail_url(url))

    def test_music_link_and_metadata_only(self):
        meta = {'id': 'abcdefghijk'}
        with patch.object(cover_manager.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(meta), '')) as run:
            self.assertEqual(cover_manager.get_metadata('https://music.youtube.com/watch?v=abcdefghijk'), meta)
            cmd = run.call_args.args[0]
            self.assertIn('--skip-download', cmd)
            self.assertIn('--dump-single-json', cmd)
            self.assertNotIn('--extract-audio', cmd)
            self.assertEqual(cmd[-1], 'https://music.youtube.com/watch?v=abcdefghijk')

    def test_metadata_failure_fallback(self):
        def download(url, path):
            self.assertEqual(url, 'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg')
            path.write_bytes(b'image')
        with patch.object(cover_manager, 'get_metadata', side_effect=cover_manager.CoverError('모의 오류')), \
             patch.object(cover_manager, 'download_image', side_effect=download), \
             patch.object(cover_manager, 'convert_image', side_effect=lambda a, b: b.write_bytes(JPEG_BYTES)):
            out = cover_manager.prepare_cover('https://music.youtube.com/watch?v=abcdefghijk&si=abc', self.root)
            self.assertEqual(out.read_bytes(), JPEG_BYTES)

    def test_path_safety_and_invalid_cover(self):
        for song_id in ('../song_0001', 'song_0001.jpg', 'song_1'):
            with self.assertRaises(cover_manager.CoverError):
                cover_manager.cover_path(self.root, song_id)
        path = cover_manager.cover_path(self.root, 'song_0001')
        path.parent.mkdir()
        path.write_bytes(b'not jpeg')
        self.assertIsNone(cover_manager.read_cover(path))

    def test_fetch_existing_skips_network(self):
        with patch.object(cover_manager, 'prepare_cover', side_effect=fake_prepare) as prepare:
            self.assertEqual(cover_manager.fetch_cover(self.root, 'song_0001', 'url'), 'saved')
            self.assertEqual(cover_manager.fetch_cover(self.root, 'song_0001', 'url'), 'existing')
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual(cover_manager.cover_path(self.root, 'song_0001').read_bytes(), JPEG_BYTES)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg 실행 파일 필요')
    def test_real_ffmpeg_square_conversion(self):
        # 가로형 PNG를 실제 FFmpeg로 생성하고 512x512 JPG 변환을 검증함
        ppm = self.root / 'source.ppm'
        ppm.write_bytes(b'P6\n8 4\n255\n' + bytes([20, 100, 200]) * 32)
        source = self.root / 'source.png'
        subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-i', str(ppm), '-frames:v', '1', '-threads', '1', str(source)], check=True, capture_output=True)
        out = self.root / 'cover.jpg'
        cover_manager.convert_image(source, out)
        info = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,codec_name', '-of', 'json', str(out)], check=True, capture_output=True)
        self.assertEqual(json.loads(info.stdout)['streams'][0], {'codec_name': 'mjpeg', 'width': 512, 'height': 512})
        self.assertIsNotNone(cover_manager.read_cover(out))


class CoverApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.audio = self.root / 'audio'
        self.audio.mkdir()
        self.db = self.root / 'data' / 'christmas.db'
        database_manager.initialize_database(self.db)
        self.enterContext(patch.multiple(main, PROJECT_DIR=self.root, AUDIO_DIR=self.audio, DB_PATH=self.db, active_auto_requests=set()))
        self.download = self.enterContext(patch.object(main, 'download_mp3', side_effect=lambda u, p: p.write_bytes(b'audio')))
        self.enterContext(patch.object(main, 'publish_mp3', side_effect=lambda a, b: {'bytes': b.write_bytes(a.read_bytes())}))
        self.analyze = self.enterContext(patch.object(main, 'analyze_integrated', return_value=integrated_result()))
        self.prepare = self.enterContext(patch.object(cover_manager, 'prepare_cover', side_effect=fake_prepare))

    def api(self, method, path, expected=200, payload=None):
        body = json.dumps(payload).encode() if payload is not None else b''
        status, result, headers = asyncio.run(call_api(method, path, body, [(b'content-type', b'application/json')] if payload is not None else []))
        self.assertEqual(status, expected, result)
        return result, headers

    def register(self):
        return self.api('POST', '/api/requests', 201, {'title': '겨울 노래', 'source_url': 'https://music.youtube.com/watch?v=abcdefghijk'})

    def playlist(self):
        return self.api('GET', '/api/playlist')[0]['playlist']

    def test_registration_cover_and_api(self):
        self.register()
        path = cover_manager.cover_path(self.root, 'song_0001')
        self.assertEqual(path.read_bytes(), JPEG_BYTES)
        url = '/api/songs/song_0001/cover'
        self.assertEqual(self.playlist()['items'][0]['cover_url'], url)
        self.assertEqual(self.api('GET', '/api/songs')[0]['songs'][0]['cover_url'], url)
        self.assertEqual(self.api('GET', '/api/songs/song_0001')[0]['song']['cover_url'], url)
        data, headers = self.api('GET', url)
        self.assertEqual(data, JPEG_BYTES)
        self.assertEqual(headers[b'content-type'], b'image/jpeg')
        self.assertEqual(headers[b'cache-control'], b'no-store')
        self.api('GET', '/api/songs/song_9999/cover', 404)

    def test_failure_does_not_undo_registration(self):
        self.prepare.side_effect = cover_manager.CoverError('모의 실패')
        self.register()
        self.assertEqual(self.playlist()['song_count'], 1)
        self.assertEqual(self.api('GET', '/api/requests')[0]['requests'][0]['status'], 'registered')
        data, headers = self.api('GET', '/api/songs/song_0001/cover')
        self.assertEqual(data, cover_manager.DEFAULT_COVER)
        self.assertIn(b'image/svg+xml', headers[b'content-type'])
        self.assertFalse(cover_manager.cover_path(self.root, 'song_0001').exists())

    def test_remove_readd_and_permanent_delete(self):
        self.register()
        path = cover_manager.cover_path(self.root, 'song_0001')
        self.api('DELETE', f"/api/playlist/songs/{self.playlist()['items'][0]['item_id']}")
        self.assertEqual(path.read_bytes(), JPEG_BYTES)
        self.assertEqual(self.api('GET', '/api/playlist/available')[0]['songs'][0]['cover_url'], '/api/songs/song_0001/cover')
        self.api('POST', '/api/playlist/songs', 201, {'song_id': 'song_0001'})
        self.assertEqual(self.prepare.call_count, 1)
        self.assertEqual(self.analyze.call_count, 1)
        result, _ = self.api('DELETE', '/api/songs/song_0001')
        self.assertFalse(path.exists())
        self.assertEqual(result['deleted_cover_files'], ['covers/song_0001.jpg'])
        self.api('GET', '/api/songs/song_0001/cover', 404)

    def test_delete_cover_failure_restores_audio(self):
        self.register()
        path = cover_manager.cover_path(self.root, 'song_0001')
        audio = next(self.audio.glob('*.mp3'))
        original = Path.unlink
        def unlink(target, *args, **kwargs):
            if target == path:
                raise PermissionError('모의 파일 잠금')
            return original(target, *args, **kwargs)
        with patch.object(Path, 'unlink', unlink):
            self.api('DELETE', '/api/songs/song_0001', 500)
        self.assertEqual(audio.read_bytes(), b'audio')
        self.assertEqual(path.read_bytes(), JPEG_BYTES)
        self.assertEqual(self.playlist()['song_count'], 1)

    def test_delete_during_cover_fetch_does_not_recreate_file(self):
        # 이미지 준비 중 음원 영구 삭제가 완료된 경우 고아 파일을 만들지 않음
        def prepare(source, work):
            result = fake_prepare(source, work)
            self.api('DELETE', '/api/songs/song_0001')
            return result
        self.prepare.side_effect = prepare
        self.register()
        self.assertEqual(self.playlist()['song_count'], 0)
        self.assertFalse(cover_manager.cover_path(self.root, 'song_0001').exists())
        self.api('GET', '/api/songs/song_0001/cover', 404)

    def test_batch_existing_data_read_only(self):
        self.register()
        path = cover_manager.cover_path(self.root, 'song_0001')
        path.unlink()
        with database_manager.transaction(self.db, immediate=False) as db:
            before = [tuple(row) for row in db.execute('SELECT * FROM songs')]
            counters = [tuple(row) for row in db.execute('SELECT * FROM id_counters')]
        self.assertEqual(fetch_registered_covers(self.root, self.db), {'saved': 1, 'existing': 0, 'failed': 0})
        self.assertEqual(fetch_registered_covers(self.root, self.db), {'saved': 0, 'existing': 1, 'failed': 0})
        with database_manager.transaction(self.db, immediate=False) as db:
            self.assertEqual(before, [tuple(row) for row in db.execute('SELECT * FROM songs')])
            self.assertEqual(counters, [tuple(row) for row in db.execute('SELECT * FROM id_counters')])
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
        self.assertEqual(self.analyze.call_count, 1)
        self.assertEqual(self.download.call_count, 1)


if __name__ == '__main__':
    unittest.main()
