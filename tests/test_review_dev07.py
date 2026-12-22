"""독립된 임시 DB에서 지문 대기, 재시작, 사용자 결정과 중복 신청을 검증한다."""
import asyncio
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main, database_manager as dm, audio_fingerprint as fp
from tools.verify_music_pipeline import call_api
from test_audio_fingerprint_dev07 import make_music


def check_demo_audio(path, expected_duration):
    # FFmpeg와 실제 등록 경로의 디코더에서 합성음 전체를 각각 읽는다.
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                    "-map", "0:a:0", "-f", "null", "-"], check=True, timeout=60)
    # 네이티브 디코더가 파이썬 예외 없이 표준 오류로만 알리는 경우도 확인한다.
    code = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from backend.audio_importer import validate_mp3
meta = validate_mp3(Path(sys.argv[2]))
if (meta['sample_rate'], meta['channels']) != (44100, 2) or abs(meta['duration'] - float(sys.argv[3])) > 0.05:
    raise RuntimeError('합성음의 형식 또는 길이가 예상과 다릅니다. ' + str(meta))
"""
    temp = path.with_suffix(".part")
    shutil.copyfile(path, temp)
    try:
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code,
                                 str(Path(__file__).resolve().parents[1]), str(temp), str(expected_duration)],
                                stderr=subprocess.PIPE, timeout=60)
    finally:
        temp.unlink(missing_ok=True)
    if result.stderr:
        print(result.stderr.decode("utf-8", errors="replace"), file=sys.stderr, flush=True)
    if result.returncode or any(token in result.stderr.lower() for token in
                                (b"part2_3_length", b"mpg123", b"error:")):
        raise RuntimeError(f"시험용 {path.name} 디코딩 검사 실패. 운영 적용을 중단하세요.")


def analysis(path):
    return dict(librosa=dict(duration=40,bpm=119,energy=0.52,highlight_candidates=[]),
                playback=dict(merged_segments=[],anchors=[],playback_modes={},playback_durations={}),
                ai_structure={},analysis_method="시험",ai_model="시험",duration_difference=0,
                review_required=False,warnings=[],elapsed_seconds=1)


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.source = Path(cls.tmp.name).resolve()
        try:
            for seed, key in ((12, 'a'), (35, 'c')):
                make_music(cls.source / (key + '.wav'), seed, 40)
            for key, source, opts in (('a', 'a', []), ('b', 'a', ['-af', 'volume=0.45,adelay=1200:all=1']),
                                      ('c', 'c', [])):
                out = cls.source / (key + '.mp3')
                # 시험 MP3만 44.1kHz 스테레오로 고정하고 프레임 간 비트 저장소를 끈다.
                subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(cls.source / (source + '.wav')),
                                *opts, '-c:a', 'libmp3lame', '-ar', '44100', '-ac', '2', '-b:a', '192k',
                                '-reservoir', '0', '-write_xing', '1', str(out)], check=True, timeout=60)
                check_demo_audio(out, 41.2 if key == 'b' else 40)
            print("합성 MP3 3개 디코딩 검사 통과 (44.1 kHz, 2채널)", flush=True)
        except BaseException:
            cls.tmp.cleanup()
            raise
    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = dm.initialize_database(self.root/"data/christmas.db")
        self.audio = self.root/"audio"
        self.audio.mkdir()
        self.downloads=[]
        self.analyses=[]
        self.use='a'
        def download(url,dest):
            self.downloads.append(url)
            shutil.copyfile(self.source/(self.use+'.mp3'),dest)
        def analyze(path):
            self.analyses.append(path)
            return analysis(path)
        changes=patch.multiple(main,DB_PATH=self.db,PROJECT_DIR=self.root,AUDIO_DIR=self.audio,
                               download_mp3=download,analyze_integrated=analyze,ensure_registered_cover=lambda s:None,
                               active_auto_requests=set(),reanalysis_jobs={},legacy_analysis_pins={})
        changes.start()
        self.addCleanup(changes.stop)
        self.add(1,'a')
        self.assertEqual(self.one("SELECT count(*) FROM songs"),1,self.rows("SELECT * FROM requests"))

    def rows(self,sql):
        with dm.transaction(self.db,immediate=False) as db:
            return [tuple(r) for r in db.execute(sql)]
    def one(self,sql):
        return self.rows(sql)[0][0]
    def api(self,method,url,body=None,code=200):
        result,data,_=asyncio.run(call_api(main.app,method,url,body))
        self.assertEqual(result,code,data)
        return data
    def add(self,i,file,code=201):
        self.use=file
        response=self.api('POST','/api/requests',dict(title='같은 제목',artist='가수'+str(i),
                          source_url=f'https://youtu.be/{i:011d}'),code)
        if code==201:
            return response['request']['request_id']
    def review(self,rid):
        return self.api('GET','/api/requests/'+rid+'/review')
    def decide(self,rid,info,choice,candidate=None,code=200):
        return self.api('POST','/api/requests/'+rid+'/review',
                        dict(revision=info['revision'],decision=choice,candidate_song_id=candidate),code)
    def restart(self):
        async def startup():
            async with main.lifespan(main.app):
                pass
        asyncio.run(startup())

    def test_exact_and_source_reuse(self):
        self.add(2,'a')
        self.assertEqual(len(self.analyses),1)
        self.assertEqual(self.one('SELECT count(*) FROM playlist_songs'),1)
        self.assertEqual(len(list(self.audio.glob('*.mp3'))),1)
        self.assertEqual(self.one("SELECT count(*) FROM song_sources WHERE method='exact_file'"),1)
        self.add(2,'a',409)
        item=self.one("SELECT item_id FROM playlist_songs")
        self.api('DELETE',f'/api/playlist/songs/{item}')
        self.add(2,'c')
        self.assertEqual(len(self.downloads),2)
        self.assertEqual(self.one('SELECT count(*) FROM playlist_songs'),1)

    def test_wait_restart_then_same(self):
        rid=self.add(2,'b')
        self.assertEqual(self.one('SELECT count(*) FROM songs'),1)
        self.add(2,'b',409)
        self.add(3,'c')
        self.assertEqual(self.one('SELECT count(*) FROM songs'),2)
        self.restart()
        self.assertEqual(main.pending_auto_requests()[0]['processing_state'],'awaiting_confirmation')
        info=self.review(rid)
        self.assertEqual(info['candidates'][0]['song_id'],'song_0001')
        self.assertEqual(self.api('GET',f'/api/requests/{rid}/preview'),(self.source/'b.mp3').read_bytes())
        self.decide(rid,info,'same','song_0003',409)
        self.decide(rid,info,'same','song_0001')
        self.decide(rid,info,'same','song_0001',409)
        self.api('GET',f'/api/requests/{rid}/preview',code=409)
        self.assertEqual(self.one('SELECT decision FROM duplicate_decisions'),'same')
        self.assertEqual(self.one("SELECT count(*) FROM song_sources WHERE method='confirmed'"),1)
        self.assertEqual(len(self.analyses),2)
        self.assertEqual(self.one('SELECT count(*) FROM playlist_songs'),2)
        self.assertEqual(self.rows('PRAGMA foreign_key_check'),[])

    def test_different(self):
        rid=self.add(2,'b')
        self.decide(rid,self.review(rid),'different')
        self.assertEqual(self.one('SELECT decision FROM duplicate_decisions'),'different')
        self.assertEqual(self.one('SELECT count(*) FROM audio_fingerprints'),2)
        self.assertEqual(self.one('SELECT count(*) FROM playlist_songs'),2)
        self.assertEqual(self.one('SELECT count(*) FROM song_sources'),2)
        self.assertFalse(main.pending_auto_requests())

    def test_cancel_and_resubmit(self):
        rid=self.add(2,'b')
        self.decide(rid,self.review(rid),'cancel')
        self.assertFalse(main.pending_auto_requests())
        self.assertEqual(len(list(self.audio.glob('*.mp3'))),1)
        self.assertEqual(self.one('SELECT decision FROM duplicate_decisions'),'cancel')
        self.assertNotEqual(self.add(2,'b'),rid)

    def test_stale_files(self):
        rid=self.add(2,'b')
        info=self.review(rid)
        file=next(self.audio.glob('song_0002*.mp3'))
        shutil.copyfile(self.source/'c.mp3',file)
        self.decide(rid,info,'same','song_0001',409)
        self.assertTrue(file.exists())
        self.assertEqual(self.one('SELECT count(*) FROM song_sources'),1)

    def test_failed_scan(self):
        with patch.object(fp,'extract',side_effect=fp.FingerprintError("시험")):
            rid=self.add(2,'c')
            info=self.review(rid)
            self.assertTrue(info['extraction_failed'])
            self.assertEqual(len(self.analyses),1)
            self.decide(rid,info,'different')
            self.assertEqual(self.one('SELECT count(*) FROM songs'),2)
            self.assertEqual(self.one('SELECT count(*) FROM audio_fingerprints'),1)

    def test_analysis_failure_then_retry(self):
        rid=self.add(2,'b')
        info=self.review(rid)
        with patch.object(main,'analyze_integrated',side_effect=ValueError('시험')):
            self.decide(rid,info,'different')
        self.assertEqual(self.one('SELECT count(*) FROM duplicate_decisions'),0)
        self.assertEqual(self.one("SELECT count(*) FROM requests WHERE status='awaiting_confirmation'"),1)
        self.decide(rid,self.review(rid),'different')
        self.assertEqual(self.one('SELECT count(*) FROM songs'),2)
        self.assertEqual(len(self.downloads),2)

    def test_manual_alias(self):
        from backend.fingerprint_scan import precheck
        self.add(2,'a')
        url='https://music.youtube.com/watch?v=00000000002'
        self.assertEqual(precheck(url,self.db,self.audio)['decision'],'known_video')
        data=asyncio.run(main.create_music_request(main.MusicRequest(title='수동',source_url=url),main.BackgroundTasks(),False))
        rid=data['request']['request_id']
        self.assertTrue(self.api('POST',f'/api/requests/{rid}/download')['reused'])
        self.assertEqual(len(self.downloads),2)

    def test_interrupted_comparison_and_missing_file(self):
        rid=self.add(2,'b')
        with dm.transaction(self.db) as db:
            db.execute("UPDATE requests SET status='fingerprinting' WHERE request_id=?",(rid,))
        self.restart()
        self.assertEqual(main.pending_auto_requests()[0]['processing_state'],'awaiting_confirmation')
        next(self.audio.glob('song_0002*.mp3')).unlink()
        info=self.review(rid)
        self.assertTrue(info['unavailable'])
        self.decide(rid,info,'different',code=409)
        self.decide(rid,info,'cancel')
        self.assertFalse(main.pending_auto_requests())

    def test_two_pending(self):
        first=self.add(2,'b')
        second=self.add(3,'b')
        self.restart()
        self.assertEqual(len(main.pending_auto_requests()),2)
        self.decide(first,self.review(first),'cancel')
        self.assertEqual(main.pending_auto_requests()[0]['request_id'],second)
        self.assertEqual(self.one('SELECT count(*) FROM songs'),1)

    def test_rollback_on_storage_error(self):
        rid=self.add(2,'b')
        info=self.review(rid)
        with patch.object(main.duplicate_review,'link',side_effect=ValueError('시험')):
            self.decide(rid,info,'same','song_0001',500)
        self.assertEqual(len(list(self.audio.glob('*.mp3'))),2)
        self.assertEqual(self.one("SELECT count(*) FROM duplicate_decisions"),0)
        self.assertEqual(main.pending_auto_requests()[0]['request_id'],rid)
