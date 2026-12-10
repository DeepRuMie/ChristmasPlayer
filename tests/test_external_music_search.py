"""외부 검색의 공급자·순위·호환성 검증. 실제 외부 호출은 모의 처리한다."""
import json
import os
import subprocess
import unittest
from unittest.mock import patch, Mock
from urllib.parse import urlencode

from backend import external_music_search as search, music_metadata, main, cover_manager
import test_frontend_backend_partial as old
from tools import probe_ytmusic_albums, verify_external_music_search as verifier


def entry(vid='abcdefghijk', title='TWICE Merry & Happy', channel='TWICE - Topic', **kw):
    return {'id': vid, 'title': title, 'channel': channel, 'duration': 193,
            'ie_key': 'Youtube', 'thumbnails': [{'url': 'https://i.ytimg.com/vi/'+vid+'/hqdefault.jpg','width':480,'height':360}], **kw}


def response(entries, code=0, error=''):
    return subprocess.CompletedProcess([], code, json.dumps({'entries': entries}), error)


class SearchTests(unittest.TestCase):
    def test_priority_and_distinct_versions(self):
        rows = [entry('aaaaaaaaaaa', 'TWICE Merry & Happy Dance Practice','TWICE'),
                entry('bbbbbbbbbbb', 'TWICE Merry & Happy Official MV','TWICE'),
                entry('ccccccccccc', 'Merry & Happy','TWICE - Topic'),
                entry('ddddddddddd', 'TWICE Merry & Happy Cover','Singer'),
                entry('ccccccccccc', 'Merry & Happy','TWICE - Topic')]
        ranked = search.rank('TWICE Merry & Happy', map(search.video_candidate, rows), 10)
        self.assertEqual([x['video_id'] for x in ranked], ['ccccccccccc','bbbbbbbbbbb','ddddddddddd','aaaaaaaaaaa'])
        self.assertFalse(any(x['official_verified'] for x in ranked))
        self.assertEqual(search.rank('TWICE Merry & Happy Cover', ranked, 1)[0]['video_id'], 'ddddddddddd')

    def test_mixed_language_and_metadata_preserved(self):
        track = search.album_candidate({'videoId':'aaaaaaaaaaa','title':'밤편지 (Through the Night)', 'artists':[{'name':'아이유'}, {'name':'IU'}], 'duration_seconds':253}, {'title':'Palette'})
        wrong = search.album_candidate({'videoId':'bbbbbbbbbbb','title':'다른 곡','artists':[{'name':'아이유'}]}, {'title':'밤편지'})
        self.assertEqual(search.rank('아이유 Through the Night', [wrong,track], 10)[0], track)
        self.assertEqual(search.rank('밤편지', [wrong,track], 10)[0], track)
        self.assertEqual(search.rank('아이유', [track], 10)[0], track)
        self.assertEqual(track['artist'], '아이유, IU')
        self.assertEqual(track['album'], 'Palette')
        self.assertEqual(track['duration'], 253)
        self.assertEqual(track['source_url'], 'https://music.youtube.com/watch?v=aaaaaaaaaaa')

    def test_invalid_and_unavailable_candidates(self):
        for row in (None, {}, entry('bad'), entry(ie_key='Other'), entry(is_live=True), entry(_type='playlist')):
            self.assertIsNone(search.video_candidate(row))
        self.assertIsNone(search.album_candidate({'videoId':'aaaaaaaaaaa','title':'곡','isAvailable':False}, {}))
        self.assertIsNone(search.video_candidate(entry(thumbnails=[{'url':'https://evil.example/a'}]))['thumbnail_url'])
        self.assertIsNone(search.seconds(True)); self.assertIsNone(search.seconds(float('inf')))
        self.assertEqual(search.seconds('4:12'), 252)

    def test_read_only_bounded_command(self):
        with patch.object(search.subprocess, 'run', return_value=response([entry()])) as run:
            result = search.fetch_ytdlp('성시경 & Winter', 25)
        self.assertEqual(len(result),1)
        args=run.call_args.args[0]
        self.assertEqual(args[-1], 'ytsearch50:성시경 & Winter')
        for flag in ('--ignore-config','--flat-playlist','--skip-download','--simulate','--no-cache-dir'):
            self.assertIn(flag,args)
        self.assertEqual(run.call_args.kwargs['timeout'],12)
        self.assertNotIn('shell',run.call_args.kwargs)

    def test_failure_mapping_and_no_secret(self):
        for fake, status in [(response([],1,'No module named yt_dlp'),503), (response([],1,'HTTP Error 429 secret'),429), (response([],1,'secret'),502), (response([{'id':'bad'}]),502), (subprocess.CompletedProcess([],0,'bad json',''),502)]:
            with patch.object(search.subprocess,'run',return_value=fake), self.assertRaises(search.SearchError) as caught:
                search.fetch_ytdlp('x',10)
            self.assertEqual(caught.exception.status,status)
            self.assertNotIn('secret',str(caught.exception))
        with patch.object(search.subprocess,'run',side_effect=subprocess.TimeoutExpired('secret',12)), self.assertRaises(search.SearchError) as caught:
            search.fetch_ytdlp('x',10)
        self.assertEqual(caught.exception.status,504)

    def test_empty_result(self):
        with patch.object(search.subprocess,'run',return_value=response([])):
            self.assertEqual(search.fetch_ytdlp('x',10),[])

    def test_album_probe_bounded_and_partial(self):
        import sys
        client = Mock()
        client.search.return_value=[{'browseId':'MPREa'},{'browseId':'MPREa'},{'browseId':'MPREb'},{'browseId':'MPREc'}]
        client.get_album.side_effect=[{'title':'앨범','tracks':[{'videoId':'aaaaaaaaaaa','title':'곡'}]}, RuntimeError('secret')]
        with patch.dict(sys.modules, {'ytmusicapi':Mock(YTMusic=Mock(return_value=client))}):
            result=probe_ytmusic_albums.probe('곡',2)
        self.assertEqual(client.get_album.call_count,2)
        self.assertEqual(result['albums'][1]['error_type'],'RuntimeError')
        self.assertNotIn('secret',json.dumps(result))
        self.assertEqual(result['albums'][0]['tracks'][0]['videoId'],'aaaaaaaaaaa')

    def test_combined_rank_known_id_and_duplicate(self):
        album=search.album_candidate({'videoId':'aaaaaaaaaaa','title':'곡','artists':[{'name':'가수'}]}, {'title':'앨범'})
        video=search.video_candidate(entry('aaaaaaaaaaa','곡','가수 - Topic'))
        result=verifier.summarize('곡 가수',[video,album],10,'aaaaaaaaaaa')
        self.assertEqual(result['total'],1)
        self.assertEqual(result['known_id_rank'],1)
        self.assertEqual(result['items'][0]['search_source'],'ytmusic_album')


class SearchApiTests(unittest.TestCase):
    setUp = old.FrontendBackendTests.setUp
    api = old.FrontendBackendTests.api
    make_song = old.FrontendBackendTests.make_song
    dump = old.FrontendBackendTests.dump

    def test_default_keyless_api_no_db_or_download(self):
        self.make_song(); before=self.dump(); audio=list(self.audio.iterdir())
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER':'yt_dlp','YOUTUBE_API_KEY':''}), \
             patch.object(search.subprocess,'run',return_value=response([entry()])) as run, \
             patch.object(music_metadata.requests,'get') as official, \
             patch.object(main,'download_mp3') as download, patch.object(main,'analyze_integrated') as analyze:
            for fields in ({'q':'TWICE Merry & Happy'},{'title':'겨울','artist':'가수'},{'artist':'성시경'},{'title':'밤편지'}):
                result=self.api('GET','/api/music/search?'+urlencode(fields))
                self.assertEqual(result['total'],1)
                self.assertEqual(set(result),{'query','total','items'})
                self.assertEqual(result['items'][0]['video_id'],'abcdefghijk')
            official.assert_not_called(); download.assert_not_called(); analyze.assert_not_called()
            self.assertEqual(run.call_count,4)
        self.assertEqual(before,self.dump()); self.assertEqual(audio,list(self.audio.iterdir()))

    def test_errors_do_not_fall_back_to_official_or_break_metadata(self):
        with patch.dict(os.environ, {'CHRISTMAS_MUSIC_SEARCH_PROVIDER':'yt_dlp','YOUTUBE_API_KEY':'unused'}), \
             patch.object(search,'fetch_ytdlp',side_effect=search.SearchError(504,'timeout')), \
             patch.object(music_metadata.requests,'get') as official, \
             patch.object(cover_manager,'get_metadata',return_value={'id':'abcdefghijk','track':'곡','artists':['가수']}):
            self.api('GET','/api/music/search?q=x',expected=504)
            meta=self.api('POST','/api/music/metadata',{'source_url':'https://youtu.be/abcdefghijk'})
            self.assertEqual(meta['title'],'곡'); official.assert_not_called()
