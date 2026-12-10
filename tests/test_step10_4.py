"""STEP 10-4의 회귀 검증. 외부 다운로드 및 실제 GPU 호출은 모의 처리한다."""
import asyncio
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch
from backend import main, database_manager as dm, data_repository, playback_state as control
from test_api_sqlite import call_api, integrated_result
import test_playback_state as old_tests


class Step104Tests(unittest.TestCase):
    api = old_tests.PlaybackStateTests.api
    make_song = old_tests.PlaybackStateTests.make_song
    queue = old_tests.PlaybackStateTests.queue
    start = old_tests.PlaybackStateTests.start
    sync = old_tests.PlaybackStateTests.sync
    settings = old_tests.PlaybackStateTests.settings
    payload = old_tests.PlaybackStateTests.payload
    action = old_tests.PlaybackStateTests.action
    choose = old_tests.PlaybackStateTests.choose
    waiting = old_tests.PlaybackStateTests.waiting
    members = old_tests.PlaybackStateTests.members
    dump = old_tests.PlaybackStateTests.dump
    history = old_tests.PlaybackStateTests.history
    identity = staticmethod(old_tests.PlaybackStateTests.identity)

    def setUp(self):
        old_tests.PlaybackStateTests.setUp(self)
        self.enterContext(patch.multiple(main, reanalysis_jobs={}, legacy_analysis_pins={}))

    def rotation(self, q=None):
        return [row['song_id'] for row in (q or self.queue())['rotation']]

    def song(self, sid):
        return self.api('GET', f'/api/songs/{sid}')['song']

    def reanalyze(self, sid, result=None):
        with patch.object(main, 'analyze_integrated', return_value=result or integrated_result()) as analyzer:
            accepted = self.api('POST', f'/api/songs/{sid}/reanalyze', expected=202)
            analyzer.assert_called_once_with(self.audio / f'{sid}_테스트.mp3')
        self.assertEqual(accepted['status'], 'queued')
        status = self.api('GET', f'/api/songs/{sid}/reanalyze')
        self.assertEqual(status['job_id'], accepted['job_id'])
        self.assertEqual(status['status'], 'succeeded')
        return status

    def test_missing_rename_diagnose_restore_same_id_ab(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='A'); self.start()
        original = self.song(b)
        path = self.audio / original['audio']['filename']
        renamed = self.audio / f'{b}_다른 이름.mp3'
        path.rename(renamed)
        self.assertTrue(self.queue()['sync_required'])
        q = self.sync()
        self.assertEqual(q['unavailable_song_ids'], [b])
        self.assertEqual(q['unavailable_songs'][0]['song_id'], b)
        self.assertEqual(self.members(), [a,b]); self.assertEqual(self.song(b), original)
        self.assertEqual(self.api('GET','/api/playlist/available')['songs'], [])
        before = self.dump()
        diag = self.api('GET', f'/api/songs/{b}/audio-diagnosis')
        self.assertEqual(diag['status'], 'missing')
        self.assertEqual(diag['candidate_filenames'], [renamed.name])
        self.assertFalse(diag['candidate_identity_verified'])
        self.api('POST', f'/api/songs/{b}/recover', expected=404)
        self.assertEqual(self.dump(), before)
        renamed.rename(path)
        self.assertTrue(self.queue()['sync_required'])
        self.assertEqual(self.api('POST', f'/api/songs/{b}/recover')['synced_playlist_ids'], [self.pid])
        self.assertEqual(self.waiting(), [b]); self.assertFalse(self.queue()['sync_required'])
        self.assertEqual(self.song(b), original)

    def test_archived_missing_is_deleted(self):
        a = self.make_song(add=False)
        path = self.audio / f'{a}_테스트.mp3'; path.unlink()
        available = self.api('GET', '/api/playlist/available')
        self.assertEqual(available['songs'], [])
        self.assertEqual(available['unavailable_songs'], [])
        self.api('GET', f'/api/songs/{a}', expected=404)
        self.assertEqual(self.members(), [])
        self.assertEqual(data_repository.load_songs(self.db)['songs'], [])

    def test_c_rotation_no_repeat_and_restart(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start()
        self.assertEqual(self.rotation(), [b,c])
        self.action('next', natural=True)
        self.assertEqual(self.rotation(), [c,a]); self.assertEqual(self.waiting(), [c])
        self.action('next', natural=True)
        self.assertEqual(self.rotation(), [a,b]); self.assertEqual(self.waiting(), [])
        ended = self.action('next', natural=True)
        self.assertEqual(ended['cycle']['status'], 'ended'); self.assertIsNone(ended['current'])
        self.assertEqual(self.rotation(ended), [a,b,c]); self.assertEqual(self.members(), [a,b,c])
        self.assertEqual(self.action('restart')['current']['song_id'], a)
        self.assertEqual(self.rotation(), [b,c])

    def test_rotation_all_and_one_repeat_manual_next(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C',repeat_mode='one'); self.start()
        self.action('next', natural=True)
        self.assertEqual(self.rotation(), [b,c]); self.assertEqual(self.queue()['current']['song_id'], a)
        self.action('next')
        self.assertEqual(self.rotation(), [c,a]); self.assertEqual(self.queue()['current']['song_id'], b)
        self.settings(repeat_mode='all'); self.action('next', natural=True); self.action('next', natural=True)
        self.assertEqual(self.queue()['current']['song_id'], a); self.assertEqual(self.rotation(), [b,c])
        self.assertEqual(len(self.history()), 4)

    def test_completed_move_and_select_with_stale_revision(self):
        a,b,c,d = [self.make_song() for _ in range(4)]
        self.settings(selected_mode='C'); self.start(); self.action('next')
        q = self.queue(); self.assertEqual(self.rotation(q), [c,d,a])
        path = f'/api/playback/rotation/{a}/position'
        moved = self.api('PATCH', path, {'position':1,'expected_revision':q['state_revision']})
        self.assertEqual(self.rotation(moved), [a,c,d]); self.assertEqual(self.waiting(moved), [c,d])
        self.assertTrue(moved['rotation'][0]['is_locked']); self.assertIsNone(moved['rotation'][0]['playback_id'])
        self.api('PATCH', path, {'position':3,'expected_revision':q['state_revision']},409)
        unlocked = self.api('PATCH', f'/api/playback/rotation/{a}/lock', {'is_locked':False,'expected_revision':moved['state_revision']})
        self.assertFalse(unlocked['rotation'][0]['is_locked'])
        self.choose(a); self.assertEqual(self.queue()['current']['song_id'], a)
        self.assertEqual(self.rotation(), [c,d,b]); self.assertEqual(self.waiting(), [c,d])

    def test_rotation_move_waiting_and_shuffle_preserve_locked_slot(self):
        a,b,c,d,e = [self.make_song() for _ in range(5)]
        self.settings(selected_mode='C'); self.start(); self.action('next')
        q = self.queue()
        moved = self.api('PATCH', f'/api/playback/rotation/{e}/position', {'position':1,'expected_revision':q['state_revision']})
        self.assertEqual(self.rotation(moved), [e,c,d,a]); self.assertEqual(self.waiting(moved), [e,c,d])
        q = self.settings(shuffle_enabled=True)
        self.assertEqual(q['rotation'][0]['song_id'], e); self.assertTrue(q['rotation'][0]['is_locked'])
        self.assertEqual(q, self.sync())
        q = self.settings(shuffle_enabled=False)
        self.assertEqual(self.rotation(q), [e,c,d,a]); self.assertEqual(self.waiting(q), [e,c,d])

    def test_c_missing_consumed_and_unconsumed_recover(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start(); self.action('next')
        for sid in (a,c): (self.audio / f'{sid}_테스트.mp3').rename(self.audio / f'{sid}_다른 이름.mp3')
        q = self.sync(); self.assertEqual(self.rotation(q), [c,a]); self.assertTrue(all(not r['audio_available'] for r in q['rotation']))
        ended = self.action('next', natural=True); self.assertIsNone(ended['current'])
        for sid in (a,c): (self.audio / f'{sid}_다른 이름.mp3').rename(self.audio / f'{sid}_테스트.mp3')
        self.assertTrue(self.queue()['sync_required'])
        q = self.sync(); self.assertEqual(self.rotation(q), [c,a,b]); self.assertEqual(self.waiting(q), [c])
        self.assertTrue(all(r['audio_available'] for r in q['rotation']))
        self.start(); self.assertEqual(self.queue()['current']['song_id'], c)
        self.assertEqual(self.members(), [a,b,c])

    def test_previous_and_next_history_kept_in_rotation(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start(); self.action('next'); self.action('next')
        self.assertEqual(self.action('previous')['current']['song_id'], b)
        self.assertEqual(self.rotation(), [a,c])
        self.assertEqual(self.action('next')['current']['song_id'], c)
        self.assertEqual(self.rotation(), [a,b]); self.assertEqual(len(self.history()), 4)

    def test_old_v5_cycle_view_upgraded_without_reset(self):
        a,b,c = [self.make_song() for _ in range(3)]
        self.settings(selected_mode='C'); self.start(); self.action('next')
        with dm.transaction(self.db) as db:
            db.execute('UPDATE playback_state SET cycle_song_ids_json=?,settings_json=?', (json.dumps([a,b,c]),json.dumps({'shuffle_enabled':False,'repeat_mode':'none'})))
        before=self.dump(); q=self.queue()
        self.assertEqual(self.rotation(q), [c,a]); self.assertEqual(self.dump(),before)
        synced=self.sync(); self.assertEqual(self.rotation(synced), [c,a]); self.assertEqual(q['cycle']['id'],synced['cycle']['id'])
        self.assertEqual(self.members(),[a,b,c])

    def test_metadata_patch_preserves_all_except_two_columns(self):
        a,b = [self.make_song() for _ in range(2)]
        self.settings(selected_mode='C'); q=self.start(); original=self.song(a)
        with dm.transaction(self.db, immediate=False) as db:
            tables={name:[tuple(r) for r in db.execute(f'SELECT * FROM {name}')] for name in ('audio_analysis','playlist_songs','playback_items','requests','id_counters','playback_state')}
        result=self.api('PATCH', f'/api/songs/{a}', {'title':'새 제목','artist':'새 가수'})['song']
        self.assertEqual(result,{**original,'title':'새 제목','artist':'새 가수'})
        with dm.transaction(self.db, immediate=False) as db:
            for name,rows in tables.items(): self.assertEqual([tuple(r) for r in db.execute(f'SELECT * FROM {name}')],rows)
        snap=self.api('GET','/api/playback/snapshot')
        self.assertEqual(snap['queue']['current']['title'],'새 제목')
        self.assertEqual(snap['current_playback_song']['artist'],'새 가수')
        self.assertEqual(snap['queue']['current']['playback_id'],q['current']['playback_id'])
        self.assertEqual(snap['playlist']['items'][0]['title'],'새 제목')
        self.assertEqual((self.audio/original['audio']['filename']).read_bytes(),b'fake audio')

    def test_patch_validation_and_missing_song(self):
        a=self.make_song(); before=self.dump()
        for payload,expected in [({},400),({'title':' '},400),({'artist':None},400),({'title':123},422),({'title':'ok','audio_filename':'bad'},422)]:
            self.api('PATCH',f'/api/songs/{a}',payload,expected)
        self.api('PATCH','/api/songs/song_9999',{'title':'ok'},404)
        self.assertEqual(self.dump(),before)

    def test_reanalysis_atomic_and_current_session_pinned(self):
        a,b=[self.make_song() for _ in range(2)]
        self.settings(selected_mode='A'); q=self.start(); original=self.song(a)
        with dm.transaction(self.db, immediate=False) as db:
            before={name:[tuple(r) for r in db.execute(f'SELECT * FROM {name}')] for name in ('songs','playlist_songs','playback_items','requests','id_counters')}
        self.reanalyze(a); changed=self.song(a)
        self.assertNotEqual(changed['playback_modes'],original['playback_modes'])
        self.assertEqual(changed['audio'],original['audio'])
        snap=self.api('GET','/api/playback/snapshot'); self.assertEqual(snap['current_playback_song']['playback_modes'],original['playback_modes'])
        self.assertEqual(snap['queue']['current']['playback_id'],q['current']['playback_id'])
        # 같은 재생 세션에서 두 번째 재분석도 최초 구간을 유지한다.
        result=integrated_result(); result['playback']['playback_modes']['A']=[{'start':20,'end':50}]
        self.reanalyze(a,result)
        self.assertEqual(self.api('GET','/api/playback/snapshot')['current_playback_song']['playback_modes'],original['playback_modes'])
        with dm.transaction(self.db, immediate=False) as db:
            for name,rows in before.items(): self.assertEqual([tuple(r) for r in db.execute(f'SELECT * FROM {name}')],rows)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],5)
        self.action('next'); self.choose(a)
        self.assertEqual(self.api('GET','/api/playback/snapshot')['current_playback_song']['playback_modes'],result['playback']['playback_modes'])

    def test_reanalysis_failure_and_sql_rollback(self):
        a=self.make_song(); self.settings(); self.start(); before=self.dump()
        with patch.object(main,'analyze_integrated',side_effect=RuntimeError('모의 실패')):
            self.api('POST',f'/api/songs/{a}/reanalyze',expected=202)
        self.assertEqual(self.api('GET',f'/api/songs/{a}/reanalyze')['status'],'failed')
        self.assertEqual(self.dump(),before)
        with patch.object(main,'analyze_integrated',return_value=integrated_result()),patch.object(data_repository,'update_analysis',side_effect=sqlite3.OperationalError('모의 저장 실패')):
            self.api('POST',f'/api/songs/{a}/reanalyze',expected=202)
        self.assertEqual(self.api('GET',f'/api/songs/{a}/reanalyze')['status'],'failed')
        self.assertEqual(self.dump(),before)

    def test_reanalysis_detects_file_change_and_missing(self):
        a=self.make_song(); original=self.song(a); path=self.audio/original['audio']['filename']
        def analyze(_):
            path.write_bytes(b'changed audio'); return integrated_result()
        with patch.object(main,'analyze_integrated',side_effect=analyze):
            self.api('POST',f'/api/songs/{a}/reanalyze',expected=202)
        self.assertEqual(self.api('GET',f'/api/songs/{a}/reanalyze')['status'],'failed')
        self.assertEqual(self.song(a),original)
        path.unlink(); self.api('POST',f'/api/songs/{a}/reanalyze',expected=404)

    def test_reanalysis_duplicate_and_shared_gpu_lock(self):
        a=self.make_song(); entered=threading.Event(); release=threading.Event()
        def analyze(_):
            entered.set(); self.assertTrue(release.wait(5)); return integrated_result()
        def submit():
            return asyncio.run(call_api('POST',f'/api/songs/{a}/reanalyze'))
        with patch.object(main,'analyze_integrated',side_effect=analyze),ThreadPoolExecutor(max_workers=1) as pool:
            # 기존 등록 분석이 GPU 잠금을 점유한 상황을 재현한다.
            main.analysis_lock.acquire()
            try:
                future=pool.submit(submit)
                import time
                for _ in range(100):
                    if self.api('GET',f'/api/songs/{a}/reanalyze')['status']=='queued': break
                    time.sleep(.01)
                else: self.fail('재분석 대기 상태 미확인')
                self.assertFalse(entered.is_set())
                self.api('POST',f'/api/songs/{a}/reanalyze',expected=409)
                self.api('DELETE',f'/api/songs/{a}',expected=409)
            finally: main.analysis_lock.release()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.api('GET',f'/api/songs/{a}/reanalyze')['status'],'running')
                self.api('POST',f'/api/songs/{a}/reanalyze',expected=409)
            finally: release.set()
            self.assertEqual(future.result(timeout=5)[0],202)
        self.assertEqual(self.api('GET',f'/api/songs/{a}/reanalyze')['status'],'succeeded')

    def test_isolated_reanalysis_verifier_with_mock_analyzer(self):
        from tools.verify_step10_4_reanalysis import verify
        a=self.make_song(); before=self.dump()
        root=self.root/'isolated'; root.mkdir()
        report={}
        with patch.object(main,'analyze_integrated',return_value=integrated_result()) as mock:
            self.assertEqual(verify(a,root,report),0,report)
            self.assertEqual(mock.call_count,1)
            self.assertTrue(str(mock.call_args.args[0]).startswith(str(root)))
        self.assertEqual(report['result'],'reanalysis_passed')
        self.assertEqual(self.dump(),before)
        self.assertEqual((self.audio/f'{a}_테스트.mp3').read_bytes(),b'fake audio')
