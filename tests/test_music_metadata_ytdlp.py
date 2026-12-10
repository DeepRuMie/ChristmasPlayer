"""URL 조회는 모의 외부 응답, 신청 통합은 격리 DB/실제 로컬 FFmpeg 파일로 검증한다."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from backend import audio_downloader, audio_importer, cover_manager, main, music_metadata
from backend import database_manager as dm
from test_api_sqlite import call_api, integrated_result


URL = 'https://music.youtube.com/watch?v=abcdefghijk'
SQUARE = 'https://lh3.googleusercontent.com/test'
WIDE = 'https://i.ytimg.com/vi/abcdefghijk/maxresdefault.jpg'
META = {'id': 'abcdefghijk', 'track': '겨울 노래', 'title': '영상 제목 (Official Audio)',
        'artists': ['가수 A', '가수 B'], 'artist': '다른 이름', 'channel': '채널 - Topic',
        'album': '겨울 앨범', 'thumbnails': [{'url': WIDE, 'width': 1280, 'height': 720},
                                            {'url': SQUARE, 'width': 512, 'height': 512}]}


class MetadataTests(unittest.TestCase):
    def lookup(self, metadata):
        with patch.object(cover_manager, 'get_metadata', return_value=metadata):
            return music_metadata.lookup_metadata(URL)

    def test_structured_fields_and_square_priority(self):
        result = self.lookup(META)
        self.assertEqual((result['title'], result['artist'], result['album']), ('겨울 노래', '가수 A, 가수 B', '겨울 앨범'))
        self.assertEqual(result['metadata_sources'], {'title': 'track', 'artist': 'artists', 'album': 'album'})
        self.assertEqual(result['thumbnail_url'], SQUARE)
        self.assertEqual(result['video_title'], META['title'])
        self.assertEqual(result['channel_name'], META['channel'])
        self.assertEqual(result['provider'], 'youtube')
        self.assertFalse(result['official_verified'])

    def test_field_fallbacks(self):
        for artists, artist, channel, expected, source in (
                ([' ', None], '가수', '채널', '가수', 'artist'),
                ('잘못된 형식', '', '채널 - Topic', '채널', 'channel'),
                ([], None, None, '아티스트 미상', 'unknown')):
            result = self.lookup({'id': 'abcdefghijk', 'track': '', 'title': '영상',
                                  'artists': artists, 'artist': artist, 'channel': channel, 'thumbnail': WIDE})
            self.assertEqual((result['title'], result['artist'], result['album']), ('영상', expected, '앨범 미상'))
            self.assertEqual(result['metadata_sources']['artist'], source)
            self.assertEqual(result['metadata_sources']['title'], 'title')
            self.assertEqual(result['thumbnail_url'], WIDE)
        result = self.lookup({'id': 'abcdefghijk', 'thumbnails': 42})
        self.assertEqual((result['title'], result['artist'], result['album']), ('제목 미상', '아티스트 미상', '앨범 미상'))
        self.assertEqual(result['metadata_status'], 'incomplete')
        self.assertIsNone(result['thumbnail_url'])

    def test_reject_non_video_payload(self):
        for metadata in ({}, {'id': 'lmnopqrstuv'}, {'id': 'abcdefghijk', '_type': 'playlist'},
                         {'id': 'abcdefghijk', 'entries': []}, [], None):
            with self.assertRaises(music_metadata.MusicLookupError) as caught:
                self.lookup(metadata)
            self.assertEqual(caught.exception.status, 502)

    def test_extractor_errors_and_safe_messages(self):
        cases = [(1, '', 'No module named yt_dlp SECRET', 503), (1, '', 'ERROR: Video unavailable SECRET', 404),
                 (1, '', 'network error SECRET', 502), (0, 'not json SECRET', '', 502)]
        for rc, out, err, status in cases:
            with patch.object(cover_manager.subprocess, 'run', return_value=subprocess.CompletedProcess([], rc, out, err)):
                with self.assertRaises(music_metadata.MusicLookupError) as caught:
                    music_metadata.lookup_metadata(URL)
            self.assertEqual(caught.exception.status, status)
            self.assertNotIn('SECRET', str(caught.exception))

    def test_read_only_command(self):
        with patch.object(cover_manager.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(META), '')) as run:
            music_metadata.lookup_metadata(URL + '&si=test&list=not-used')
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[-1], URL)
        for option in ('--ignore-config', '--simulate', '--skip-download', '--no-cache-dir', '--no-playlist', '--dump-single-json'):
            self.assertIn(option, cmd)
        self.assertNotIn('--extract-audio', cmd)
        self.assertEqual(run.call_args.kwargs['timeout'], 40)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parent / 'temp'
        base.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(prefix='pipeline_', dir=base)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'data' / 'christmas.db'
        self.audio = self.root / 'audio'
        self.audio.mkdir()
        dm.initialize_database(self.db)
        self.enterContext(patch.multiple(main, PROJECT_DIR=self.root, DB_PATH=self.db, AUDIO_DIR=self.audio, active_auto_requests=set()))
        self.enterContext(patch.dict(os.environ, {'YOUTUBE_API_KEY': ''}))

    def api(self, method, path, payload=None, expected=200):
        body = json.dumps(payload).encode() if payload is not None else b''
        status, data, headers = asyncio.run(call_api(method, path, body, [(b'content-type', b'application/json')] if body else []))
        self.assertEqual(status, expected, data)
        return data, headers

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), '실제 FFmpeg 실행 파일 필요')
    def test_local_media_full_registration(self):
        # 네트워크/yt-dlp 실행과 GPU 분석만 모의 처리하고 실제 변환, 파일 검사, 커버 변환, DB/API는 수행함
        real_run = subprocess.run
        source = self.root / 'sample.webm'
        real_run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3',
                  '-c:a', 'libopus', str(source)], check=True, capture_output=True)
        png = self.root / 'cover.png'
        ppm = self.root / 'cover.ppm'
        ppm.write_bytes(b'P6\n8 4\n255\n' + bytes([30, 100, 180]) * 32)
        real_run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(ppm), '-frames:v', '1', str(png)], check=True, capture_output=True)
        calls = []
        real_which = shutil.which

        def simulate_external(cmd, *args, **kwargs):
            if cmd[1:3] == ['-m', 'yt_dlp']:
                if '--dump-single-json' in cmd:
                    calls.append('metadata')
                    return subprocess.CompletedProcess(cmd, 0, json.dumps(META), '')
                calls.append('download')
                # 사용자의 실제 다운로드 명령과 출력 위치를 검증한 뒤 로컬 WebM을 실제 MP3로 변환함
                self.assertIn('--extract-audio', cmd)
                self.assertEqual(cmd[cmd.index('--audio-format') + 1], 'mp3')
                self.assertIn('--no-playlist', cmd)
                output = cmd[cmd.index('--output') + 1].replace('%(ext)s', 'mp3')
                real_run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(source), '-c:a', 'libmp3lame', output], check=True, capture_output=True)
                return subprocess.CompletedProcess(cmd, 0, '', '')
            return real_run(cmd, *args, **kwargs)

        def fake_image(url, path):
            self.assertEqual(url, SQUARE)
            shutil.copyfile(png, path)
            calls.append('cover')

        def fake_analysis(path):
            calls.append('analysis')
            actual = audio_importer.validate_mp3(path)
            result = integrated_result()
            duration = actual['duration']
            result['librosa']['duration'] = duration
            result['librosa']['highlight_candidates'] = [{'start': 0, 'end': duration}]
            result['playback']['playback_modes'] = {mode: [{'start': 0, 'end': duration}] for mode in ('A', 'B', 'C')}
            result['playback']['playback_durations'] = {mode: duration for mode in ('A', 'B', 'C')}
            return result

        with patch.object(subprocess, 'run', side_effect=simulate_external), \
             patch.object(audio_downloader.shutil, 'which', side_effect=lambda program: 'mock-deno' if program == 'deno' else real_which(program)), \
             patch.object(cover_manager, 'download_image', side_effect=fake_image), \
             patch.object(main, 'analyze_integrated', side_effect=fake_analysis), \
             patch.object(music_metadata.requests, 'get') as official_api:
            metadata, _ = self.api('POST', '/api/music/metadata', {'source_url': URL})
            self.assertEqual(list(self.audio.iterdir()), [])
            with dm.transaction(self.db, immediate=False) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0], 0)
            # 사용자 확인 단계에서 수정한 제목과 가수가 최종 등록에 반영되어야 함
            self.api('POST', '/api/requests', {'source_url': metadata['source_url'], 'title': '수정 제목', 'artist': '수정 가수'}, 201)
            official_api.assert_not_called()
        self.assertEqual(calls, ['metadata', 'download', 'analysis', 'metadata', 'cover'])
        requests, _ = self.api('GET', '/api/requests')
        self.assertEqual(requests['requests'][0]['status'], 'registered')
        songs, _ = self.api('GET', '/api/songs')
        song = songs['songs'][0]
        self.assertEqual((song['title'], song['artist']), ('수정 제목', '수정 가수'))
        self.assertTrue(song['analysis']['analyzed'])
        self.assertEqual(audio_importer.validate_mp3(self.audio / song['audio']['filename'])['format'], 'MP3')
        cover, headers = self.api('GET', f"/api/songs/{song['id']}/cover")
        self.assertEqual(headers[b'content-type'], b'image/jpeg')
        self.assertTrue(cover.startswith(b'\xff\xd8'))
        playlist, _ = self.api('GET', '/api/playlist')
        self.assertEqual(playlist['playlist']['song_ids'], [song['id']])
        self.assertEqual(playlist['pending_requests'], [])
        queue, _ = self.api('GET', '/api/playback/queue')
        self.assertEqual([row['song_id'] for row in queue['waiting']], [song['id']])
        self.assertEqual(len(list(self.audio.iterdir())), 1)
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), '실제 FFmpeg 실행 파일 필요')
    def test_live_verifier_local_fixture(self):
        # 사용자용 검증 도구의 전체 제어 흐름을 로컬 자료로 검증함. 실제 외부 연동은 아님.
        from tools import verify_music_pipeline as verifier
        from analyzer import analysis_pipeline
        source = self.root / 'fixture.mp3'
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3',
                        '-c:a', 'libmp3lame', str(source)], check=True, capture_output=True)
        png = self.root / 'fixture.png'
        ppm = self.root / 'fixture.ppm'
        ppm.write_bytes(b'P6\n8 4\n255\n' + bytes([30, 100, 180]) * 32)
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(ppm), '-frames:v', '1', str(png)], check=True, capture_output=True)
        live_root = self.root / 'live'
        live_root.mkdir()
        args = SimpleNamespace(url=URL, metadata_only=False)
        report = {'stages': {}}
        with patch.object(cover_manager, 'get_metadata', return_value=META), patch.object(cover_manager, 'download_image', side_effect=lambda url, dest: shutil.copyfile(png, dest)), \
             patch.object(main, 'download_mp3', side_effect=lambda url, dest: shutil.copyfile(source, dest)), \
             patch.object(main, 'analyze_integrated', side_effect=lambda path, work_parent: integrated_result()), \
             patch.object(analysis_pipeline, 'AI_PYTHON', source), patch.object(verifier.shutil, 'which', return_value='mock'), \
             patch('builtins.input', side_effect=['', '', 'y']):
            self.assertEqual(verifier.run_verification(args, live_root, report), 0, report)
        self.assertEqual(report['result'], 'full_pipeline_passed')
        self.assertTrue(all(report['checks'].values()))
        self.assertEqual(list(self.audio.iterdir()), [])
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM songs').fetchone()[0], 0)

    def test_failed_download_keeps_retryable_request(self):
        with patch.object(main, 'download_mp3', side_effect=audio_downloader.AudioDownloadError('모의 다운로드 실패')), \
             patch.object(main, 'analyze_integrated') as analyze, patch.object(main, 'ensure_registered_cover') as cover:
            self.api('POST', '/api/requests', {'source_url': URL, 'title': '곡', 'artist': '가수'}, 201)
        analyze.assert_not_called(); cover.assert_not_called()
        result, _ = self.api('GET', '/api/playlist')
        self.assertEqual(result['playlist']['song_ids'], [])
        self.assertEqual(result['pending_requests'][0]['processing_state'], 'failed')
        self.assertEqual(list(self.audio.iterdir()), [])
        with dm.transaction(self.db, immediate=False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM songs').fetchone()[0], 0)
            row = db.execute('SELECT status, reserved_song_id, processing_error FROM requests').fetchone()
            self.assertEqual(row['status'], 'waiting_audio')
            self.assertTrue(row['reserved_song_id'] and row['processing_error'])


if __name__ == '__main__':
    unittest.main()
