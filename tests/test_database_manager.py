"""임시 DB를 사용한 스키마 및 트랜잭션 검증."""
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from backend.database_manager import initialize_database, transaction, generate_id, SCHEMA, PLAYLIST_UNIQUE_INDEX


class DatabaseManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.db'
        initialize_database(self.path)

    def test_schema(self):
        with transaction(self.path, immediate=False) as db:
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(names, {'songs', 'audio_analysis', 'requests', 'playlists', 'playlist_songs', 'playback_items', 'id_counters', 'playback_state'})
            self.assertEqual(db.execute('SELECT sum(last_id) FROM id_counters').fetchone()[0], 0)
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0], 1)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)

    def make_v1(self, duplicate=False):
        path = self.path.with_name('old.db')
        with transaction(path) as db:
            for statement in SCHEMA:
                if statement != PLAYLIST_UNIQUE_INDEX:
                    db.execute(statement)
            db.executemany('INSERT INTO id_counters VALUES (?,?)', [('request', 23), ('song', 13), ('playlist', 2)])
            db.execute("INSERT INTO songs(song_id,title,audio_filename) VALUES ('song_0001','곡','곡.mp3')")
            db.execute("INSERT INTO playlists VALUES ('playlist_0002','목록',NULL,'t','t')")
            db.execute("INSERT INTO playlist_songs VALUES (1,'playlist_0002','song_0001',1,'t')")
            if duplicate:
                db.execute("INSERT INTO playlist_songs VALUES (2,'playlist_0002','song_0001',2,'t')")
            db.execute('PRAGMA user_version = 1')
        return path

    def test_v1_upgrade_preserves_data(self):
        path = self.make_v1()
        initialize_database(path)
        initialize_database(path)
        with transaction(path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
            self.assertEqual(tuple(db.execute('SELECT * FROM playlist_songs').fetchone()),
                             (1, 'playlist_0002', 'song_0001', 1, 't'))
            self.assertEqual(dict(db.execute('SELECT * FROM id_counters')), {'request': 23, 'song': 13, 'playlist': 2})
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO playlist_songs VALUES (2,'playlist_0002','song_0001',2,'t')")
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_v2_upgrade_preserves_requests(self):
        path = self.path.with_name('v2.db')
        with transaction(path) as db:
            for statement in SCHEMA:
                db.execute(statement)
            db.executemany('INSERT INTO id_counters VALUES (?,?)', [('request', 23), ('song', 13), ('playlist', 1)])
            db.execute("INSERT INTO requests(request_id,title,source_url,requested_at) VALUES ('request_0023','곡','https://example.com','t')")
            db.execute('PRAGMA user_version = 2')
            before = tuple(db.execute('SELECT * FROM requests').fetchone())
        initialize_database(path)
        initialize_database(path)
        with transaction(path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
            self.assertEqual(tuple(db.execute('SELECT * FROM requests').fetchone()), before + (0, None))
            self.assertEqual(dict(db.execute('SELECT * FROM id_counters')), {'request': 23, 'song': 13, 'playlist': 1})
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_v3_upgrade_preserves_playback_data(self):
        path = self.path.with_name('v3.db')
        with transaction(path) as db:
            for statement in SCHEMA:
                db.execute(statement)
            db.execute('ALTER TABLE requests ADD COLUMN auto_process INTEGER NOT NULL DEFAULT 0 CHECK(auto_process IN (0, 1))')
            db.execute('ALTER TABLE requests ADD COLUMN processing_error TEXT')
            db.executemany('INSERT INTO id_counters VALUES (?,?)', [('request', 24), ('song', 14), ('playlist', 2)])
            db.execute("INSERT INTO songs(song_id,title,audio_filename) VALUES ('song_0014','곡','곡.mp3')")
            db.execute("INSERT INTO playlists VALUES ('playlist_0002','목록',NULL,'t','t')")
            db.execute("INSERT INTO playlist_songs VALUES (1,'playlist_0002','song_0014',1,'t')")
            db.execute("INSERT INTO playback_items(song_id,playlist_id,position,status,playback_mode,created_at,started_at,ended_at) VALUES ('song_0014','playlist_0002',1,'PLAYED','B','t','t','t')")
            db.execute('PRAGMA user_version=3')
            before = tuple(db.execute('SELECT * FROM playback_items').fetchone())
            preserved = {name: [tuple(r) for r in db.execute(f'SELECT * FROM {name}')] for name in
                         ('songs', 'audio_analysis', 'requests', 'playlists', 'playlist_songs', 'id_counters')}
        initialize_database(path)
        initialize_database(path)
        with transaction(path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
            self.assertEqual(tuple(db.execute('SELECT * FROM playback_items').fetchone()), before + (0,))
            for name, rows in preserved.items():
                self.assertEqual([tuple(r) for r in db.execute(f'SELECT * FROM {name}')], rows)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('UPDATE playback_items SET is_locked=2')
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_v1_duplicate_upgrade_rolls_back(self):
        path = self.make_v1(duplicate=True)
        with self.assertRaises(RuntimeError):
            initialize_database(path)
        with transaction(path, immediate=False) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM playlist_songs').fetchone()[0], 2)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='idx_playlist_songs_unique'").fetchone())

    def test_id_persistence(self):
        self.assertEqual(generate_id('request', self.path), 'request_0001')
        initialize_database(self.path)
        self.assertEqual(generate_id('request', self.path), 'request_0002')
        self.assertEqual(generate_id('song', self.path), 'song_0001')

    def test_concurrent_ids(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(lambda _: generate_id('song', self.path), range(12)))
        self.assertEqual(set(ids), {f'song_{i:04d}' for i in range(1, 13)})

    def test_rollback_and_reserved_id(self):
        song_id = generate_id('song', self.path)
        with self.assertRaises(RuntimeError):
            with transaction(self.path) as db:
                db.execute('INSERT INTO songs(song_id,title,audio_filename) VALUES (?,?,?)', (song_id, '곡', 'song_0001_곡.mp3'))
                raise RuntimeError('등록 실패')
        with transaction(self.path, immediate=False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM songs').fetchone()[0], 0)
        self.assertEqual(generate_id('song', self.path), 'song_0002')

    def test_foreign_key(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with transaction(self.path) as db:
                db.execute("INSERT INTO audio_analysis(song_id) VALUES ('song_9999')")

    def test_counter_corruption(self):
        with transaction(self.path) as db:
            db.execute("INSERT INTO requests(request_id,title,source_url,requested_at,reserved_song_id) VALUES ('request_0001','곡','url','2026-12-25T19:00:00','song_0002')")
        with self.assertRaises(RuntimeError):
            generate_id('song', self.path)

    def test_delete_policy(self):
        with transaction(self.path) as db:
            db.execute("INSERT INTO songs(song_id,title,audio_filename) VALUES ('song_0001','곡','song_0001_곡.mp3')")
            db.execute("INSERT INTO audio_analysis(song_id) VALUES ('song_0001')")
            db.execute("INSERT INTO requests(request_id,title,source_url,requested_at,song_id) VALUES ('request_0001','곡','url','2026-12-25T19:00:00','song_0001')")
            db.execute("INSERT INTO playback_items(song_id,position,playback_mode,created_at) VALUES ('song_0001',1,'B','2026-12-25T19:00:00')")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM songs WHERE song_id='song_0001'")
            db.execute('DELETE FROM playback_items')
            db.execute("DELETE FROM songs WHERE song_id='song_0001'")
            self.assertEqual(db.execute('SELECT count(*) FROM audio_analysis').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
