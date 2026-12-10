"""임시 DB와 가상 JSON을 이용한 데이터 이전 검증."""
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.database_manager import generate_id, initialize_database, transaction
from tools.migrate_json_to_sqlite import FILES, MigrationError, migrate


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / 'data'
        self.data.mkdir()
        self.path = self.data / 'christmas.db'
        self.backup = self.root / 'backup'
        initialize_database(self.path)
        date = '2026-12-06T10:00:00'
        first = {'id': 'song_0001', 'title': '겨울', 'artist': '가수', 'source_url': 'https://example.invalid/a',
                 'audio': {'filename': 'song_0001_겨울 - 가수.mp3', 'duration': 120.5, 'format': 'mp3'},
                 'analysis': {'analyzed': True, 'analyzed_at': date, 'bpm': 120.0, 'energy': 0.25,
                              'highlight_candidates': [{'start': 10, 'end': 40}]},
                 'highlight': {'start': 10, 'end': 40}, 'review_status': 'pending'}
        second = copy.deepcopy(first)
        second['id'] = 'song_0003'
        second['audio']['filename'] = 'song_0003_겨울 - 가수.mp3'
        second['analysis'].update({'structure': {'beats': [0.1, 0.4], 'segments': [{'label': 'verse'}]},
                                   'warnings': ['검수 필요'], 'method': '통합 분석'})
        second['playback_modes'] = {'A': [{'start': 10, 'end': 40}], 'B': [], 'C': []}
        second['playback_durations'] = {'A': 30, 'B': 0, 'C': 0}
        request = {'request_id': 'request_0001', 'title': '겨울', 'artist': '가수', 'source_url': first['source_url'],
                   'status': 'registered', 'requested_at': date, 'completed_at': date, 'song_id': 'song_0001'}
        received = dict(request, request_id='request_0002', status='received', completed_at=None, song_id=None)
        reserved = dict(received, request_id='request_0003', status='waiting_audio', reserved_song_id='song_0004',
                        audio_filename='song_0004_겨울 - 가수.mp3')
        self.docs = {'songs.json': {'version': 1, 'songs': [first, second]},
                     'requests.json': {'version': 1, 'requests': [request, received, reserved]},
                     'playlists.json': {'version': 1, 'playlists': [{'id': 'playlist_0001', 'name': '행사',
                       'created_at': date, 'updated_at': date, 'song_ids': ['song_0003', 'song_0001']}]},
                     'id_counters.json': {'version': 1, 'last_request_id': 8, 'last_song_id': 9, 'last_playlist_id': 3}}
        self.write_sources()

    def write_sources(self):
        for name, doc in self.docs.items():
            (self.data / name).write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')

    def run_migration(self, dry_run=False):
        return migrate(self.data, self.path, dry_run=dry_run, backup_root=self.backup)

    def assert_empty(self):
        with transaction(self.path, immediate=False) as db:
            for table in ('songs', 'audio_analysis', 'requests', 'playlists', 'playlist_songs', 'playback_items'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
            self.assertEqual(dict(db.execute('SELECT entity_type,last_id FROM id_counters')),
                             {'request': 0, 'song': 0, 'playlist': 0})

    def test_dry_run(self):
        self.assertEqual(self.run_migration(True)['counts']['songs'], 2)
        self.assert_empty()
        self.assertFalse(self.backup.exists())

    def test_apply_and_roundtrip(self):
        before = {name: (self.data / name).read_bytes() for name in FILES}
        result = self.run_migration()
        self.assertEqual(result['counts'], {'songs': 2, 'audio_analysis': 2, 'requests': 3, 'playlists': 1,
                                            'playlist_songs': 2, 'playback_items': 0, 'id_counters': 3})
        for name, raw in before.items():
            self.assertEqual((self.data / name).read_bytes(), raw)
            self.assertEqual((result['backup'] / name).read_bytes(), raw)
        with transaction(self.path, immediate=False) as db:
            for source in self.docs['songs.json']['songs']:
                song = db.execute('SELECT * FROM songs WHERE song_id=?', (source['id'],)).fetchone()
                analysis = db.execute('SELECT * FROM audio_analysis WHERE song_id=?', (source['id'],)).fetchone()
                restored = {'id': song['song_id'], 'title': song['title'], 'artist': song['artist'],
                            'source_url': song['source_url'], 'review_status': song['review_status'],
                            'audio': {'filename': song['audio_filename'], 'duration': song['duration'], 'format': song['audio_format']},
                            'analysis': {**json.loads(analysis['analysis_json']), 'analyzed': bool(analysis['analyzed']),
                                         'analyzed_at': analysis['analyzed_at'], 'bpm': analysis['bpm'], 'energy': analysis['energy']},
                            'highlight': json.loads(analysis['highlight_json'])}
                for key in ('playback_modes', 'playback_durations'):
                    if analysis[key + '_json'] is not None:
                        restored[key] = json.loads(analysis[key + '_json'])
                self.assertEqual(restored, source)
            for source in self.docs['requests.json']['requests']:
                req = dict(db.execute('SELECT * FROM requests WHERE request_id=?', (source['request_id'],)).fetchone())
                self.assertEqual(req, {'reserved_song_id': None, 'audio_filename': None, 'auto_process': 0, 'processing_error': None, **source})
            self.assertEqual([r[0] for r in db.execute('SELECT song_id FROM playlist_songs ORDER BY position')],
                             self.docs['playlists.json']['playlists'][0]['song_ids'])
        self.assertEqual(generate_id('request', self.path), 'request_0009')
        self.assertEqual(generate_id('song', self.path), 'song_0010')
        self.assertEqual(generate_id('playlist', self.path), 'playlist_0004')

    def test_duplicate_migration(self):
        self.run_migration()
        with self.assertRaises(MigrationError):
            self.run_migration()
        with transaction(self.path, immediate=False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM songs').fetchone()[0], 2)

    def test_duplicate_playlist_song_rejected(self):
        self.docs['playlists.json']['playlists'][0]['song_ids'].append('song_0003')
        self.write_sources()
        with self.assertRaises(MigrationError):
            self.run_migration()
        self.assert_empty()

    def test_nonzero_target_counter(self):
        generate_id('request', self.path)
        with self.assertRaises(MigrationError):
            self.run_migration()
        with transaction(self.path, immediate=False) as db:
            self.assertEqual(db.execute("SELECT last_id FROM id_counters WHERE entity_type='request'").fetchone()[0], 1)

    def test_invalid_source_counter(self):
        self.docs['id_counters.json']['last_song_id'] = 3
        self.write_sources()
        with self.assertRaises(MigrationError):
            self.run_migration()
        self.assert_empty()

    def test_missing_reference(self):
        self.docs['playlists.json']['playlists'][0]['song_ids'].append('song_0008')
        self.write_sources()
        with self.assertRaises(MigrationError):
            self.run_migration()
        self.assert_empty()

    def test_unknown_field(self):
        self.docs['songs.json']['songs'][0]['unknown'] = '보존 필요'
        self.write_sources()
        with self.assertRaises(MigrationError):
            self.run_migration()
        self.assert_empty()

    def test_sql_failure_rolls_back(self):
        # 두 번째 음원의 저장 오류가 첫 번째 음원의 저장까지 취소하는지 검증함
        self.docs['songs.json']['songs'][1]['audio']['duration'] = -1
        self.write_sources()
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_migration()
        self.assert_empty()

    def test_backup_failure_rolls_back(self):
        with patch('tools.migrate_json_to_sqlite.tempfile.mkdtemp', side_effect=OSError('백업 실패')):
            with self.assertRaises(OSError):
                self.run_migration()
        self.assert_empty()

    def test_source_change_rolls_back(self):
        # 이전 도중 원본이 바뀌면 DB에 반영하지 않음
        with patch('tools.migrate_json_to_sqlite.ensure_sources_unchanged', side_effect=MigrationError('원본 변경')):
            with self.assertRaises(MigrationError):
                self.run_migration()
        self.assert_empty()

    def test_in_progress_request(self):
        self.docs['requests.json']['requests'][2]['status'] = 'analyzing'
        self.write_sources()
        with self.assertRaises(MigrationError):
            self.run_migration()
        self.assert_empty()


if __name__ == '__main__':
    unittest.main()
