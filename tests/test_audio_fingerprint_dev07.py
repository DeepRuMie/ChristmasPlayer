"""개발 07-01A 지문 추출·비교·저장소 회귀 테스트."""
import shutil
import os
import sqlite3
from contextlib import closing
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from backend import database_manager, fingerprint_repository as repo
from backend.audio_fingerprint import Fingerprint, check_tools, compare, extract, file_signature
from backend.fingerprint_scan import scan_library, match_library, precheck, FingerprintError


def make_music(path, seed, seconds=56):
    # 인터넷 음원 없이 서로 다른 화성·음색·리듬의 테스트용 합성 음원을 생성한다.
    rng = np.random.default_rng(seed)
    rate = 22050
    time = np.arange(rate * seconds) / rate
    rhythm = 0.45 + 0.30 * np.sin(2 * np.pi * (1.4 + seed * 0.1) * time) ** 2
    signal = np.zeros_like(time)
    for start in range(0, seconds, 2):
        sl = slice(start * rate, min(start + 2, seconds) * rate)
        local = time[sl] - start
        notes = rng.choice(np.arange(48, 85), 4, replace=False)
        envelope = np.minimum(local * 25, 1) * np.minimum((2 - local) * 20, 1)
        for idx, note in enumerate(notes):
            hz = 440 * 2 ** ((note - 69) / 12)
            signal[sl] += envelope * (0.10 * np.sin(2 * np.pi * hz * local)
                                      + 0.04 * np.sin(2 * np.pi * hz * (idx + 2) * local))
    signal = np.clip((signal * rhythm + rng.normal(0, 0.003, len(time))), -0.9, 0.9)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((signal * 32767).astype("<i2").tobytes())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg 실행 파일 필요")
class FingerprintIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.tools = check_tools()
        make_music(cls.root / "source.wav", 12)
        make_music(cls.root / "other.wav", 35)
        for src, dst, opts in [
            ("source.wav", "a.mp3", []),
            ("source.wav", "b.mp3", ["-af", "volume=0.45,adelay=1200"]),
            ("other.wav", "c.mp3", []),
            ("source.wav", "eq.mp3", ["-af", "equalizer=f=1000:t=q:w=1:g=3"]),
            ("source.wav", "short.mp3", ["-t", "1"]),
            ("source.wav", "low.mp3", ["-af", "aresample=44100"]),
        ]:
            subprocess.run([cls.tools[0], "-hide_banner", "-loglevel", "error", "-y",
                            "-i", str(cls.root / src), *opts, "-b:a", "64k" if dst=="low.mp3" else "96k", str(cls.root / dst)],
                           check=True, capture_output=True)
        # 동일한 시작·종료점을 유지하되 중간 16초를 다른 음원으로 바꾼다.
        subprocess.run([cls.tools[0], "-hide_banner", "-loglevel", "error", "-y",
                        "-i", str(cls.root / "source.wav"), "-i", str(cls.root / "other.wav"),
                        "-filter_complex", "[0:a]atrim=0:20,asetpts=PTS-STARTPTS[a];[1:a]atrim=20:36,asetpts=PTS-STARTPTS[b];[0:a]atrim=36:56,asetpts=PTS-STARTPTS[c];[a][b][c]concat=n=3:v=0:a=1[out]",
                        "-map", "[out]", "-b:a", "96k", str(cls.root / "edit.mp3")], check=True, capture_output=True)
        cls.a = extract(cls.root / "a.mp3", tools=cls.tools)
        cls.b = extract(cls.root / "b.mp3", tools=cls.tools)
        cls.c = extract(cls.root / "c.mp3", tools=cls.tools)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_same_file(self):
        self.assertEqual(compare(self.a, self.a).classification, "identical_file")

    def test_different_encoding_volume_and_offset(self):
        result = compare(self.a, self.b)
        print("\n동일 합성 음원 비교:", result)
        self.assertNotEqual(self.a.sha256, self.b.sha256)
        self.assertEqual(result.classification, "strong_candidate")
        self.assertGreater(result.score, 0.92)

    def test_distinct_music(self):
        result = compare(self.a, self.c)
        print("\n별개 합성 음원 비교:", result)
        self.assertEqual(result.classification, "different")

    def test_internal_edit_is_not_strong_candidate(self):
        changed = extract(self.root / "edit.mp3", tools=self.tools)
        result = compare(self.a, changed)
        print("\n중간 편곡 차이 비교:", result)
        self.assertNotEqual(result.classification, "strong_candidate")
        self.assertNotEqual(result.classification, "identical_file")

    def test_low_information(self):
        dull = Fingerprint("0" * 64, 30.0, b"\x00" * 800)
        self.assertEqual(compare(self.a, dull).classification, "insufficient")

    def test_version_mismatch(self):
        other = Fingerprint("1" * 64, self.a.duration, self.a.raw, "other")
        self.assertEqual(compare(self.a, other).classification, "insufficient")

    def test_short_file_is_not_merge(self):
        from backend.audio_fingerprint import FingerprintError
        try:
            short = extract(self.root / "short.mp3", tools=self.tools)
        except FingerprintError:
            return
        self.assertEqual(compare(self.a, short).classification, "insufficient")

    def test_source_normalization(self):
        self.assertEqual(repo.youtube_video_id("https://music.youtube.com/watch?v=ABCDEFGHIJK&si=x"), "ABCDEFGHIJK")
        self.assertEqual(repo.youtube_video_id("https://youtu.be/ABCDEFGHIJK?t=42"), "ABCDEFGHIJK")
        self.assertIsNone(repo.youtube_video_id("https://music.youtube.com/playlist?list=ABC"))
        self.assertIsNone(repo.youtube_video_id("https://www.youtube.com/watch?v=ABCDEFGHIJK&v=LMNOPQRSTUV"))
        self.assertIsNone(repo.youtube_video_id("https://evil.example/watch?v=ABCDEFGHIJK"))

    def test_different_bitrate(self):
        result = compare(self.a, extract(self.root / "low.mp3", tools=self.tools))
        print("비트레이트·샘플링 변경:", result)
        self.assertEqual(result.classification, "strong_candidate")

    def test_equalization_only_is_not_exact(self):
        # 단순 음색 보정은 실제 리마스터의 대체 자료가 아니다. 강한 후보의 오판 가능성을 본다.
        result = compare(self.a, extract(self.root / "eq.mp3", tools=self.tools))
        print("음색 보정:", result)
        self.assertNotEqual(result.classification, "identical_file")
        self.scan()
        self.assertNotEqual(self.match("eq.mp3")["decision"], "exact_reuse_candidate")

    def test_short_local_edit(self):
        # 지문 2,000개 중 40개만 정반대로 바꿔 하위 10% 검사에서 놓치는 편집을 재현한다.
        raw = np.random.default_rng(40).integers(0, 2**32, size=2000, dtype="<u4")
        left = Fingerprint("a"*64, 250, raw.tobytes())
        raw[901:941] ^= 0xffffffff
        r = compare(left, Fingerprint("b"*64, 250, raw.tobytes()))
        self.assertGreater(r.window_score, 0.86)
        self.assertEqual(r.weakest_window, 0)
        self.assertEqual(r.classification, "review_candidate")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "음악" / "data" / "christmas.db"
        self.audio = self.db.parent.parent / "audio"
        self.audio.mkdir(parents=True)
        # 외부 캐시 회귀 검사는 기존 버전 5로 고정한다.
        database_manager.initialize_database(self.db, new_version=5)
        self.url = "https://music.youtube.com/watch?v=ABCDEFGHIJK"
        self.add_song(1, "a", self.url)

    def add_song(self, i, file, url):
        sid = f"song_{i:04d}"
        name = sid + "_노래.mp3"
        shutil.copyfile(self.root / (file + ".mp3"), self.audio / name)
        with database_manager.transaction(self.db) as db:
            db.execute("INSERT INTO songs(song_id,title,artist,source_url,audio_filename) VALUES(?,?,?,?,?)",
                       (sid, file, str(i), url, name))
            db.execute("INSERT INTO audio_analysis(song_id,analyzed,bpm,energy) VALUES(?,1,120,0.6)", (sid,))
            db.execute("UPDATE id_counters SET last_id=? WHERE entity_type='song'", (i,))

    def scan(self):
        return scan_library(self.db, self.audio, tools=self.tools, progress=lambda *_: None)

    def match(self, name):
        return match_library(self.root / name, self.db, self.audio, tools=self.tools)

    def test_reuse_without_production_writes(self):
        self.add_song(2, "b", "https://youtu.be/LMNOPQRSTUV")
        with database_manager.transaction(self.db) as db:
            db.execute("INSERT INTO playlists VALUES('playlist_0001','기존',NULL,'1','1')")
            db.execute("INSERT INTO playlist_songs VALUES(1,'playlist_0001','song_0001',1,'1')")
            db.execute("UPDATE id_counters SET last_id=1 WHERE entity_type='playlist'")
        original = self.db.read_bytes()
        files = {p:p.read_bytes() for p in self.audio.iterdir()}
        initial = self.scan()
        self.assertEqual(initial["generated"], 2)
        self.assertEqual(initial["matches"][0]["classification"], "strong_candidate")
        self.assertEqual(self.scan()["cached"], 2)
        self.assertEqual(self.match("b.mp3")["decision"], "exact_reuse_candidate")
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(files, {p:p.read_bytes() for p in self.audio.iterdir()})
        with database_manager.transaction(self.db) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
            self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0], 8)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_precheck(self):
        def check(url):
            return precheck(url, self.db, self.audio)["decision"]
        self.assertEqual(check("https://youtu.be/ABCDEFGHIJK"), "known_video")
        self.assertEqual(check("https://youtu.be/ABCDEFGHIJX"), "need_audio")
        (self.audio / "song_0001_노래.mp3").unlink()
        self.assertEqual(check(self.url), "unavailable")
        self.assertFalse(repo.cache_file(self.db).exists())

    def test_source_conflict(self):
        self.add_song(2, "c", "https://youtu.be/ABCDEFGHIJK")
        self.assertEqual(precheck(self.url, self.db, self.audio)["decision"], "conflict")
        self.assertEqual(len(self.scan()["source_conflicts"]), 1)

    def test_uncertain_is_review_only(self):
        self.scan()
        self.assertEqual(self.match("b.mp3")["decision"], "review")
        self.assertEqual(self.match("c.mp3")["decision"], "no_match")
        self.add_song(2, "a", None)
        self.assertEqual(self.match("a.mp3")["decision"], "review")
        self.scan()
        self.assertEqual(self.match("a.mp3")["decision"], "review")

    def test_cache_invalidation_even_when_size_time_match(self):
        self.scan()
        path = self.audio / "song_0001_노래.mp3"
        st = path.stat()
        data = bytearray(path.read_bytes())
        data[15] ^= 1
        path.write_bytes(data)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(self.match("a.mp3")["decision"], "incomplete")
        self.assertEqual(self.scan()["generated"], 1)

    def test_removal(self):
        self.scan()
        with database_manager.transaction(self.db) as db:
            db.execute("DELETE FROM songs")
        self.assertEqual(self.scan()["total_songs"], 0)
        with repo.cache(self.db) as db:
            self.assertIsNone(repo.load(db, "song_0001"))

    def test_missing_audio_does_not_stop_scan(self):
        self.add_song(2, "c", None)
        (self.audio / "song_0001_노래.mp3").unlink()
        result = self.scan()
        self.assertEqual((result["generated"], len(result["failed"])), (1,1))
        self.assertEqual(self.match("b.mp3")["decision"], "incomplete")

    def test_unrelated_cache_preserved(self):
        path = repo.cache_file(self.db)
        path.parent.mkdir()
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE unrelated (id INTEGER)")
        before = path.read_bytes()
        with self.assertRaises(FingerprintError):
            self.scan()
        self.assertEqual(path.read_bytes(), before)

    def test_wrong_schema(self):
        with database_manager.transaction(self.db) as db:
            db.execute("PRAGMA user_version=4")
        with self.assertRaises(FingerprintError):
            self.scan()
        self.assertFalse(repo.cache_file(self.db).exists())

    def test_uncommitted_and_wal(self):
        with database_manager.transaction(self.db) as db:
            db.execute("UPDATE songs SET title='커밋 완료'")
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE songs SET title='미완료'")
            self.assertEqual(repo.catalog(self.db)[0]["title"], "커밋 완료")
            db.rollback()


    def new_catalog(self):
        self.db = self.db.parent / "통합.db"
        database_manager.initialize_database(self.db)
        self.add_song(1, "a", self.url)

    def test_v5_reopen(self):
        database_manager.initialize_database(self.db)
        with database_manager.transaction(self.db) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)

    def test_v6_scan_and_match(self):
        self.new_catalog()
        self.assertEqual(self.scan()["generated"], 1)
        self.assertEqual(self.scan()["cached"], 1)
        self.assertEqual(self.match("a.mp3")["decision"], "exact_reuse_candidate")
        self.assertFalse(repo.cache_file(self.db).exists())
        database_manager.initialize_database(self.db)
        with database_manager.transaction(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audio_fingerprints").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM duplicate_decisions").fetchone()[0], 0)
            db.execute("DELETE FROM songs")
            self.assertEqual(db.execute("SELECT count(*) FROM audio_fingerprints").fetchone()[0], 0)

    def test_v6_missing_extension(self):
        self.new_catalog()
        with database_manager.transaction(self.db) as db:
            db.execute("DROP TABLE duplicate_decisions")
        with self.assertRaises(RuntimeError):
            database_manager.initialize_database(self.db)

    def test_v6_new_states(self):
        self.new_catalog()
        with database_manager.transaction(self.db) as db:
            db.execute("INSERT INTO requests(request_id,title,source_url,requested_at) VALUES('request_0001','곡','주소','1')")
            for status in ("fingerprinting","awaiting_confirmation","failed","cancelled"):
                db.execute("UPDATE requests SET status=?", (status,))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE requests SET status='invalid'")

if __name__ == "__main__":
    unittest.main()
