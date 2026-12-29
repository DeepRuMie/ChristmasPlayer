"""실제 개인 DB에 접근하지 않고 저장 목록과 대기열의 분리를 검사한다."""
import asyncio
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import BackgroundTasks
from backend import main, saved_playlists as lists, database_manager as dm, playlist_preview
import test_review_dev07 as review
from tools.verify_music_pipeline import call_api

BASE = '/api/saved-playlists'


class SavedPlaylistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 기존 합성 MP3 생성과 디코딩 검사를 그대로 사용한다.
        review.ReviewTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'ChristmasPlayer'
        self.audio = self.root / 'audio'
        self.audio.mkdir(parents=True)
        self.db = dm.initialize_database(self.root / 'data' / 'christmas.db')
        self.downloads = []
        self.samples = {1:'a', 2:'b', 3:'c', 4:'a'}

        def download(url, dest):
            number = int(main.source_key(url)[1])
            self.downloads.append(number)
            if number not in self.samples:
                raise OSError('시험 다운로드 실패')
            shutil.copyfile(self.source / (self.samples[number]+'.mp3'), dest)

        mocked = patch.multiple(main, DB_PATH=self.db, PROJECT_DIR=self.root, AUDIO_DIR=self.audio,
                                download_mp3=download, analyze_integrated=review.analysis,
                                ensure_registered_cover=lambda s: None, active_auto_requests=set(),
                                reanalysis_jobs={}, legacy_analysis_pins={})
        mocked.start()
        self.addCleanup(mocked.stop)
        self.api('POST','/api/requests',dict(title='첫 곡',artist='가수',source_url='https://youtu.be/00000000001'),201)
        self.assertEqual(self.rows('SELECT song_id FROM songs'), [('song_0001',)])
        self.downloads.clear()
        self.before = self.queue()

    def rows(self, sql):
        with dm.transaction(self.db, immediate=False) as db:
            return [tuple(r) for r in db.execute(sql)]

    def queue(self):
        return [self.rows('SELECT * FROM '+table) for table in
                ('playlists','playlist_songs','playback_items','playback_state')]

    def api(self, method, path, data=None, expected=200):
        status, result, _ = asyncio.run(call_api(main.app, method, path, data))
        self.assertEqual(status, expected, result)
        return result

    def preview(self, ids):
        entries = [dict(id=f'{i:011}',title='같은 제목',artist='가수') if i else None for i in ids]
        with patch.object(playlist_preview, '_fetch', return_value=(dict(title='겨울',entries=entries),False)):
            return self.api('POST','/api/music/playlist-preview',
                            {'source_url':'https://music.youtube.com/playlist?list=PL0123456789'})

    def choice(self, ids, positions, name='겨울'):
        return dict(token=self.preview(ids)['token'],positions=positions,name=name)

    def add(self, data):
        path = BASE + '/' + self.api('POST',BASE,data)['id']
        return path, self.api('GET',path)['items']

    def test_original_order_and_exclusion(self):
        data = self.preview([1,2,3,1,0])
        self.assertTrue(data['items'][0]['known_source'])
        self.assertFalse(data['items'][2]['known_source'])
        self.assertEqual(self.api('GET',BASE),[])
        body = dict(token=data['token'],positions=[4,3,1],name='겨울')
        path, rows = self.add(body)
        self.assertEqual([r['position'] for r in rows], [1,3])
        self.assertEqual([r['state'] for r in rows], ['reused','new'],rows)
        self.assertEqual(self.downloads, [3])
        self.assertTrue(self.api('POST',BASE,body)['existing'])
        self.assertEqual(self.before, self.queue())
        self.assertEqual(self.rows('PRAGMA foreign_key_check'),[])
        self.assertEqual(self.rows('PRAGMA user_version'),[(6,)])
        self.assertEqual(self.api('GET',BASE)[0]['ready'],2)
        backups = list(self.root.parent.glob('ChristmasPlayer_playlist_backups/*/christmas.db'))
        self.assertEqual(len(backups),1)
        with closing(sqlite3.connect(backups[0])) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM songs').fetchone()[0],1)
            self.assertFalse(lists.installed(db))
        self.assertEqual(self.api('POST',path+'/append')['added'],1)
        self.assertEqual(self.api('POST',path+'/append')['added'],0)
        self.assertEqual(len(self.rows('SELECT * FROM playlist_songs')),2)

    def test_unavailable_malformed_and_expired(self):
        data = self.choice([1,0],[1])
        for positions in ([2],[99],[1,1],[],[False]):
            self.api('POST',BASE,dict(data,positions=positions),422)
        self.api('POST',BASE,dict(data,token='a'*32),409)
        self.assertEqual(self.api('GET',BASE),[])
        self.assertEqual(self.downloads,[])
        self.assertEqual(self.queue(), self.before)

    def test_backup_failure_blocks_install(self):
        with patch.object(lists,'backup_before_install',side_effect=OSError()):
            self.api('POST',BASE,self.choice([1],[1]),503)
        self.assertFalse(self.rows("SELECT name FROM sqlite_master WHERE name LIKE 'saved_%'"))
        self.assertEqual(self.queue(),self.before)

    def test_review_does_not_block_and_duplicates_collapse(self):
        path,rows = self.add(self.choice([2,1,4,3],[1,2,3,4]))
        self.assertEqual([r['state'] for r in rows],['review','reused','duplicate','new'],rows)
        self.api('POST',path+'/append',None,409)
        rid = rows[0]['request_id']
        route = '/api/requests/'+rid+'/review'
        info = self.api('GET',route)
        self.api('POST',route,dict(decision='same',candidate_song_id='song_0001',revision=info['revision']))
        data = self.api('GET',path)['items']
        self.assertEqual([r['state'] for r in data],['reused','duplicate','duplicate','new'])
        self.assertEqual(self.queue(),self.before)
        self.assertTrue(self.preview([2])['items'][0]['known_source'])
        self.assertEqual(self.rows('SELECT COUNT(*) FROM songs'),[(2,)])

    def test_different_version_preserved(self):
        path,rows = self.add(self.choice([2],[1]))
        url = '/api/requests/'+rows[0]['request_id']+'/review'
        self.api('POST',url,dict(decision='different',revision=self.api('GET',url)['revision']))
        self.assertEqual(self.api('GET',path)['items'][0]['state'],'new')
        self.assertEqual(self.queue(),self.before)
        self.assertEqual(self.rows('SELECT COUNT(*) FROM audio_fingerprints'),[(2,)])

    def test_legacy_failure_display(self):
        path, rows = self.add(self.choice([9],[1]))
        with dm.transaction(self.db) as db:
            db.execute("UPDATE requests SET processing_error=? WHERE request_id=?",
                       ('음원 처리 실패 (HTTP 502). 이전 기록', rows[0]['request_id']))
        item = self.api('GET',path)['items'][0]
        self.assertEqual(item['error'], '다운로드·변환 실패 (HTTP 502)')
        self.assertNotIn('diagnostic', item)
        self.assertEqual(self.rows("SELECT error FROM saved_playlist_entries"), [('다운로드 또는 분석 실패',)])

    def test_safe_failure_display(self):
        problem = main.AudioDownloadError('yt-dlp 다운로드 실패 HTTP Error 429 SECRET')
        with patch.object(main, 'download_mp3', side_effect=problem):
            path, rows = self.add(self.choice([9],[1]))
        self.assertEqual(rows[0]['state'], 'cancelled')
        self.assertEqual(rows[0]['error'], '요청 제한(429) (HTTP 502)')
        self.assertNotIn('SECRET', str(self.rows("SELECT processing_error FROM requests")))

    def test_unknown_failure_display(self):
        self.assertEqual(lists.failure_summary(502, 'SECRET'), lists._GENERIC)
        self.assertEqual(lists.failure_summary(504, None), lists._TIMEOUT)
        self.assertIsNone(lists.failure_summary(500, None))
        self.assertEqual(lists.visible_failure('SECRET', '기타'), '기타')

    def test_failure_auto_cancel_and_continue(self):
        path,rows = self.add(self.choice([9,1,3],[1,2,3]))
        self.assertEqual([r['state'] for r in rows],['cancelled','reused','new'])
        self.assertEqual(rows[0]['phase'],'cancelled')
        self.api('POST',path+'/retry',None,410)
        self.api('POST',path+'/resume',None,409)
        self.assertEqual(self.downloads,[9,3])
        self.assertEqual(self.before,self.queue())
        self.assertEqual(self.api('GET',BASE)[0]['cancelled'],1)

    def test_existing_failures_backed_up_once(self):
        path, rows = self.add(self.choice([9,1],[1,2]))
        with dm.transaction(self.db) as db:
            db.execute("UPDATE requests SET status='waiting_audio',processing_error=? WHERE request_id=?",
                       ('영상 이용 불가 (HTTP 502)',rows[0]['request_id']))
            db.execute("UPDATE saved_playlist_entries SET state='failed',error='다운로드 또는 분석 실패' WHERE position=1")
        with patch.object(lists,'backup_before_install',side_effect=OSError('백업 실패')):
            with self.assertRaises(OSError), dm.transaction(self.db) as db:
                lists.recover(db)
        self.assertEqual(self.rows("SELECT state FROM saved_playlist_entries WHERE position=1"),[('failed',)])
        for _ in range(2):
            with dm.transaction(self.db) as db:
                lists.recover(db)
        files=list((self.root/'logs'/'DEV07_03E_backups').glob('*/christmas.db'))
        self.assertEqual(len(files),1)
        with closing(sqlite3.connect(files[0])) as backup:
            self.assertEqual(backup.execute("SELECT state FROM saved_playlist_entries WHERE position=1").fetchone(),('failed',))
        after=self.api('GET',path)['items']
        self.assertEqual([r['state'] for r in after],['cancelled','reused'])
        self.assertEqual(after[0]['phase'],'cancelled')
        self.assertEqual(after[0]['error'],'영상 이용 불가 (HTTP 502)')
        self.assertEqual(self.before,self.queue())

    def test_my_playlists_create_merge_edit_and_delete(self):
        from backend import my_playlists as own
        base='/api/my-playlists'
        path,rows=self.add(self.choice([1,9,3],[1,2,3]))
        source={'source':'import','source_id':path.rsplit('/',1)[1]}
        self.assertEqual(self.api('GET',base),[])
        self.assertFalse(self.rows("SELECT name FROM sqlite_master WHERE name='user_playlists'"))
        with patch.object(own,'backup_database',side_effect=OSError('백업 실패')):
            # API 예외는 내부 오류로 전달되므로 직접 DB 트랜잭션을 확인한다.
            with self.assertRaises(OSError):
                own.MyPlaylists(main).create(own.Create(name='실패',source='empty'))
        self.assertFalse(self.rows("SELECT name FROM sqlite_master WHERE name='user_playlists'"))
        a=self.api('POST',base,dict(source,name='겨울 저장'))
        self.assertEqual(a['count'],2)
        self.assertEqual([x['song_id'] for x in a['items']],[rows[0]['song_id'],rows[2]['song_id']])
        self.assertEqual(self.api('POST',base,dict(source,name='겨울 저장'),409)['detail'],'같은 이름의 재생목록이 있습니다.')
        b=self.api('POST',base,dict(name='새 목록',source='empty'))
        target=base+'/'+b['id']
        b=self.api('POST',target+'/merge',dict(source,revision=b['revision']))
        self.assertEqual(b['count'],2)
        b=self.api('POST',target+'/merge',dict(source,revision=b['revision']))
        self.assertEqual(b['added'],0)
        self.api('POST',target+'/rename',{'name':'정리','revision':1},409)
        b=self.api('POST',target+'/rename',{'name':'정리','revision':b['revision']})
        b=self.api('POST',target+'/edit',{'revision':b['revision'],'song_ids':[rows[2]['song_id'],rows[0]['song_id']]})
        self.assertEqual([x['song_id'] for x in b['items']],[rows[2]['song_id'],rows[0]['song_id']])
        b=self.api('POST',target+'/edit',{'revision':b['revision'],'song_ids':[rows[2]['song_id']]})
        self.api('POST',target+'/delete',{'revision':b['revision']})
        self.assertEqual(self.api('GET',base+'/'+a['id'])['count'],2)
        self.assertEqual(self.queue(),self.before)
        self.assertEqual(self.rows('SELECT COUNT(*) FROM songs'),[(2,)])
        self.assertEqual(len(list(self.root.glob('logs/DEV07_03F_backups/*/christmas.db'))),1)
        self.assertEqual(self.rows('PRAGMA user_version'),[(6,)])
        self.assertEqual(self.rows('PRAGMA foreign_key_check'),[])

    def test_my_playlists_queue_snapshot_and_transfer(self):
        from backend import playback_state as ps, playback_manager as pm
        base='/api/my-playlists'
        path,rows=self.add(self.choice([3,1,2],[1,2,3]))
        route='/api/requests/'+rows[2]['request_id']+'/review'
        self.api('POST',route,dict(decision='different',revision=self.api('GET',route)['revision']))
        source=dict(source='import',source_id=path.rsplit('/',1)[1])
        saved=self.api('POST',base,dict(source,name='겨울'))
        from_saved=dict(source='saved',source_id=saved['id'])
        before=self.api('POST',base,dict(name='현재',source='queue'))
        self.assertEqual(before['count'],1)
        result=self.api('POST',base+'/transfer',dict(from_saved,mode='append'))
        self.assertEqual(result['added'],2)
        self.assertEqual(self.api('POST',base+'/transfer',dict(from_saved,mode='append'))['added'],0)
        pid=main.default_playlist_id()
        for mode in ['C','A','B']:
            with dm.transaction(self.db) as db:
                eligible,_=main.playback_eligibility(db,pid)
                ps.configure(db,pid,None,eligible,selected_mode=mode)
                if not pm._current(db,pid):
                    state=ps.load(db,pid)
                    ps.start(db,pid,mode,eligible,None,None)
                old=pm._snapshot(db,pid)
                rev=ps.load(db,pid)['state_revision']
            self.api('POST',base+'/transfer',dict(from_saved,mode='replace',queue_revision=rev+1),409)
            replaced=self.api('POST',base+'/transfer',dict(from_saved,mode='replace',queue_revision=rev))
            self.assertEqual(replaced['count'],3)
            with dm.transaction(self.db,immediate=False) as db:
                new=pm._snapshot(db,pid)
                self.assertEqual(new['current'],old['current'])
                self.assertEqual(ps.load(db,pid)['selected_mode'],mode)
                self.assertEqual(len(new['waiting']),2)
        updated=self.api('POST',base+'/'+before['id']+'/overwrite',dict(source='queue',revision=before['revision']))
        self.assertEqual(updated['count'],3)
        self.assertEqual(self.api('GET',base+'/'+saved['id'])['items'],saved['items'])
        empty=self.api('POST',base,dict(name='빈 목록',source='empty'))
        self.api('POST',base+'/transfer',dict(source='saved',source_id=empty['id'],mode='replace',
                     queue_revision=self.rows("SELECT state_revision FROM playback_state")[0][0]),409)
        # 현재 재생곡을 제외한 목록으로 교체해도 기존 현재 항목을 보존하고 다음 곡으로 넘어간다.
        with dm.transaction(self.db) as db:
            eligible,_=main.playback_eligibility(db,pid)
            ps.configure(db,pid,None,eligible,selected_mode='C')
            current=pm._snapshot(db,pid)['current']
            history=[tuple(row) for row in pm._history(db,pid)]
            revision=ps.load(db,pid)['state_revision']
        subset=self.api('POST',base,dict(from_saved,name='교체용'))
        keep=[row['song_id'] for row in subset['items'] if row['song_id']!=current['song_id']]
        self.api('POST',base+'/'+subset['id']+'/edit',dict(revision=subset['revision'],song_ids=keep))
        self.api('POST',base+'/transfer',dict(source='saved',source_id=subset['id'],mode='replace',queue_revision=revision))
        with dm.transaction(self.db) as db:
            self.assertEqual(pm._snapshot(db,pid)['current'],current)
            self.assertEqual([tuple(row) for row in pm._history(db,pid)],history)
            eligible,_=main.playback_eligibility(db,pid)
            self.assertEqual(set(eligible),set(keep))
            state=ps.load(db,pid)
            ps.advance(db,pid,state['state_revision'],eligible,playback_id=current['playback_id'],
                       created_at=current['created_at'],natural=True)
            self.assertIn(pm._snapshot(db,pid)['current']['song_id'],keep)
        self.assertEqual(self.rows('SELECT COUNT(*) FROM playlists'),[(1,)])
        self.assertEqual(self.rows('PRAGMA foreign_key_check'),[])

    def test_paused_restart_and_multiple_lists(self):
        body = self.choice([1,3],[1,2])
        tasks = BackgroundTasks()
        key = main.saved_lists.save(lists.Selection(**body),tasks)['id']
        path = BASE+'/'+key
        try:
            self.api('POST',BASE,self.choice([1],[1],'둘째'),409)
            self.api('POST',path+'/pause')
        finally:
            asyncio.run(tasks())
        self.assertEqual(self.downloads,[])
        async def restart():
            async with main.lifespan(main.app):
                pass
        asyncio.run(restart())
        self.assertEqual(self.downloads,[])
        self.api('POST',path+'/resume')
        self.api('POST',BASE,self.choice([1],[1],'겨울'),409)
        self.add(self.choice([1,3],[1,2],'둘째'))
        self.assertEqual(len(self.api('GET',BASE)),2)
        self.assertEqual(self.downloads,[3])
        self.assertEqual(self.before,self.queue())
        self.api('GET','/api/playback/overview')
        self.api('GET','/api/playlist')

    def test_121_tracks_selection_includes_final_page(self):
        data = self.choice(list(range(1,122)),[1,121])
        self.samples[121]='c'
        _, rows = self.add(data)
        self.assertEqual([r['position'] for r in rows],[1,121])
        self.assertEqual(self.downloads,[121])
        self.assertEqual(self.queue(),self.before)

    def test_external_merge_keeps_order_and_prior_rows(self):
        path, original = self.add(self.choice([9,1],[2]))
        choice = self.choice([1,3,3],[3,2,1])
        choice.pop('name')
        result = self.api('POST',path+'/import',choice)
        self.assertEqual((result['added'],result['skipped']),(1,1))
        updated = self.api('GET',path)
        self.assertEqual(updated['name'],'겨울')
        self.assertEqual(updated['items'][:1],original)
        self.assertEqual([r['position'] for r in updated['items']],[2,3])
        self.assertEqual(self.api('POST',path+'/import',choice)['added'],0)
        self.assertEqual(self.downloads,[3])
        self.assertEqual(len(self.api('GET',BASE)),1)
        self.assertEqual(self.queue(),self.before)
        self.assertEqual(self.preview([1])['targets'][0]['ready'],2)

    def test_saved_merge_does_not_copy_requests_or_remove_source(self):
        source,rows = self.add(self.choice([3,1,9],[1,2,3]))
        dest,old = self.add(self.choice([1],[1],'캐럴'))
        target = dict(target_id=dest.split('/')[-1])
        state = [self.rows('SELECT * FROM '+n) for n in ('requests','songs','audio_analysis','audio_fingerprints')]
        self.downloads.clear()
        result = self.api('POST',source+'/merge',target)
        self.assertEqual((result['added'],result['skipped'],result['unresolved']),(1,1,1))
        self.assertEqual(self.api('GET',source)['items'],rows)
        entries = self.api('GET',dest)['items']
        self.assertEqual(entries[:1],old)
        self.assertEqual(entries[1]['song_id'],rows[0]['song_id'])
        self.assertIsNone(entries[1]['request_id'])
        self.assertEqual(self.api('POST',source+'/merge',target)['added'],0)
        self.assertEqual(self.downloads,[])
        self.assertEqual(state,[self.rows('SELECT * FROM '+n) for n in ('requests','songs','audio_analysis','audio_fingerprints')])
        self.assertEqual(self.queue(),self.before)
        self.assertEqual(self.rows('PRAGMA foreign_key_check'),[])
        self.assertEqual(self.rows('PRAGMA integrity_check'),[('ok',)])
        self.assertEqual(self.rows('PRAGMA user_version'),[(6,)])

    def test_invalid_merge_and_pending_decision_cannot_change_target(self):
        path,rows = self.add(self.choice([1],[1]))
        waiting,_ = self.add(self.choice([2],[1],'확인 대기'))
        target = dict(target_id=path.split('/')[-1])
        self.api('POST',path+'/merge',target,422)
        self.api('POST',path+'/merge',dict(target_id='d'*32),404)
        self.api('POST',waiting+'/merge',target,409)
        self.api('POST',path+'/merge',dict(target_id=waiting.split('/')[-1]),409)
        self.api('POST',path+'/import',dict(token='f'*32,positions=[1]),409)
        self.api('POST',path+'/import',self.choice([1,None],[2]),422)
        self.api('POST',waiting+'/import',self.choice([1],[1]),409)
        self.assertEqual(self.api('GET',path)['items'],rows)
        self.assertEqual(self.api('GET',BASE)[0]['review'],1)
        self.assertEqual(self.queue(),self.before)

    def test_same_song_other_video_and_paused_target(self):
        path,rows = self.add(self.choice([1],[1]))
        with dm.transaction(self.db) as db:
            db.execute("""INSERT INTO song_sources (video_id,song_id,source_url,method)
                VALUES ('00000000006','song_0001','https://youtu.be/00000000006','confirmed')""")
        self.assertEqual(self.api('POST',path+'/import',self.choice([6],[1]))['added'],0)
        tasks = BackgroundTasks()
        try:
            saved = main.saved_lists.save(lists.Selection(**self.choice([3],[1],'미완료')),tasks)
            other = BASE+'/'+saved['id']
            self.api('POST',path+'/import',self.choice([1],[1]),409)
            self.api('POST',other+'/pause')
        finally:
            asyncio.run(tasks())
        self.assertEqual(self.api('GET',BASE)[0]['pending'],1)
        self.api('POST',other+'/import',self.choice([1],[1]),409)
        self.api('POST',path+'/merge',dict(target_id=saved['id']),409)
        self.assertEqual(self.downloads,[])
        self.assertEqual(self.api('GET',path)['items'],rows)
        self.assertEqual(self.queue(),self.before)
