"""최신 FastAPI와 격리 DB의 URL 신청 UI 및 기존 검색 회귀를 검증한다. 외부 네트워크와 AI는 모의 처리한다."""
import json, os, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"tests"))
import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright
from backend import main, database_manager as dm, data_repository, playlist_manager, playback_manager, music_metadata, cover_manager, audio_importer
from test_api_sqlite import integrated_result


def run():
    base=ROOT/'tests/temp'; base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='cp_url_view_',dir=base) as d:
        root=Path(d); audio=root/'audio'; audio.mkdir(); covers=root/'covers'; covers.mkdir()
        shutil.copytree(ROOT/'frontend/ui_preview',root/'frontend/ui_preview')
        if (ROOT/'fonts').is_dir(): shutil.copytree(ROOT/'fonts',root/'fonts')
        db=root/'data/christmas.db'; dm.initialize_database(db)
        pid=playlist_manager.get_or_create_default_playlist(db_path=db)['id']; ids=[]
        for i,(title,artist) in enumerate([('Merry & Happy','TWICE'),('Winter Wonderland','성시경'),('Dear Santa','태티서')]):
            sid=dm.generate_id('song',db); ids.append(sid); filename=f'{sid}_test.mp3'
            (audio/filename).write_bytes(b'test fixture, not actual audio')
            song={'id':sid,'title':title,'artist':artist,'source_url':'https://music.youtube.com/watch?v=abcdefghijk' if i==2 else None,'audio':{'filename':filename,'duration':193,'format':'mp3'},'analysis':{'analyzed':True,'analyzed_at':'t','energy':.25,'bpm':120,'structure':{'beats':[.2,.7],'downbeats':[.2],'beat_positions':[1,2]}},'highlight':None,'review_status':'pending','playback_modes':{'A':[{'start':1,'end':191}],'B':[{'start':5,'end':105}],'C':[{'start':0,'end':193}]},'playback_durations':{'A':190,'B':100,'C':193}}
            with dm.transaction(db) as conn: data_repository.insert_song(conn,song)
            if i<2: playlist_manager.add_song(pid,sid,db_path=db)
        playback_manager.sync_queue(pid,"A",auto_order=False,db_path=db)
        Image.new('RGB',(512,512),'#7c2940').save(covers/f'{ids[0]}.jpg')
        (covers/f'{ids[2]}.jpg').write_bytes(b'\xff\xd8broken\xff\xd9')
        def external_query(endpoint, params):
            # 실제 조회 라우트와 정규화/메타데이터 직렬화는 그대로 사용한다.
            q=params.get('q',''); vid=params.get('id','abcdefghijk')
            if q=='키없음': raise music_metadata.MusicLookupError(503,'키 미설정')
            if q=='한도': raise music_metadata.MusicLookupError(429,'한도 초과')
            if q=='없음': return []
            if q=='느린검색': time.sleep(.6)
            if endpoint=='search': vid='abcdefghijk'
            return [{'id':{'videoId':vid} if endpoint=='search' else vid,'snippet':{'title':'Dear Santa' if vid=='abcdefghijk' else '새 시험곡','channelTitle':'태티서 - Topic','thumbnails':{'high':{'url':f'https://i.ytimg.com/vi/{vid}/hqdefault.jpg'}}}}]
        def extract_metadata(url):
            # 공식 검색 API와 독립적으로 실제 URL 라우트의 직렬화/오류 처리를 시험한다.
            vid=url.split('v=')[1]
            if vid=='DDDDDDDDDDD': raise cover_manager.MetadataDependencyError('설치 오류')
            if vid=='EEEEEEEEEEE': raise cover_manager.MetadataUnavailable('영상 없음')
            if vid=='FFFFFFFFFFF': raise cover_manager.CoverError('추출 실패')
            if vid=='GGGGGGGGGGG': raise subprocess.TimeoutExpired('yt-dlp',40)
            if vid=='HHHHHHHHHHH': return {'id':vid}
            if vid=='IIIIIIIIIII': return {'id':vid,'title':'이미지 실패','artist':'가수','thumbnail':'https://lh3.googleusercontent.com/broken'}
            if vid=='JJJJJJJJJJJ': time.sleep(1.5)
            return {'id':vid,'track':'Dear Santa' if vid=='abcdefghijk' else '새 시험곡',
                    'title':'영상 제목','artists':['태티서','시험 가수'],'album':'시험 앨범',
                    'thumbnails':[{'url':'https://lh3.googleusercontent.com/test','width':512,'height':512}]}
        # 실제 외부 다운로드 대신 테스트용 사인파 MP3를 준비한다.
        sample=root/'sample.mp3'
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=3','-c:a','libmp3lame',str(sample)],check=True,capture_output=True)
        def fake_download(source, destination):
            assert source.endswith('v=KKKKKKKKKKK')
            time.sleep(.8)
            shutil.copyfile(sample,destination)
        def fake_analysis(path):
            result=integrated_result();duration=audio_importer.validate_mp3(path)['duration']
            result['librosa']['duration']=duration
            result['librosa']['highlight_candidates']=[{'start':0,'end':duration}]
            result['playback']['playback_modes']={mode:[{'start':0,'end':duration}] for mode in ('A','B','C')}
            result['playback']['playback_durations']={mode:duration for mode in ('A','B','C')}
            return result
        def fake_cover(url,path):
            shutil.copyfile(covers/f'{ids[0]}.jpg',path)
        real_process=main.process_auto_request
        async def fake_process(rid):
            import asyncio
            request=next(row for row in main.load_requests()['requests'] if row['request_id']==rid)
            if request['source_url'].endswith('v=KKKKKKKKKKK'):
                # 다운로드 공급자와 AI만 모의 처리하고 기존 작업자 및 DB 등록을 실행한다.
                await real_process(rid)
                return
            await asyncio.sleep(.7)
            with dm.transaction(db) as conn:
                conn.execute('UPDATE requests SET processing_error=? WHERE request_id=?',('검증용 실패',rid))
            main.active_auto_requests.discard(rid)
        with patch.multiple(main,PROJECT_DIR=root,AUDIO_DIR=audio,DB_PATH=db,active_auto_requests=set()), patch.object(music_metadata,'_query',side_effect=external_query), patch.object(cover_manager,'get_metadata',side_effect=extract_metadata), patch.object(main,'process_auto_request',fake_process), patch.object(main,'download_mp3',side_effect=fake_download), patch.object(main,'analyze_integrated',side_effect=fake_analysis), patch.object(cover_manager,'download_image',side_effect=fake_cover), patch.dict(os.environ,{'YOUTUBE_API_KEY':''}):
            sock=socket.socket(); sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(main.app,log_level='error',lifespan='off'))
            thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True); thread.start()
            try:
                for _ in range(500):
                    if server.started: break
                    if not thread.is_alive(): raise RuntimeError('임시 서버 시작 실패')
                    time.sleep(.02)
                else: raise RuntimeError('서버 시작 시간 초과')
                origin=f'http://127.0.0.1:{port}'
                for relative, source in [('','index.html'),('js/player.js','js/player.js'),('js/api_provider.js','js/api_provider.js'),('css/style.css','css/style.css')]:
                    with urllib.request.urlopen(origin+'/player/'+relative) as response:
                        assert response.status==200 and response.read()==(root/'frontend/ui_preview'/source).read_bytes()
                print('PASS 실제 FastAPI 정적 파일 원문 제공',flush=True)
                # 브라우저 직접 탐색이 차단된 환경에서도 실제 서버의 HTTP 응답으로 검증한다.
                # HTML/CSS/JS는 인라인하고 fetch만 중계한다. 실제 사용자 환경의 정적 파일 경로 검증은 별도 수행한다.
                import base64
                from urllib.error import HTTPError
                def load(page, writes, fault, *, mock=False):
                    def bridge(path, method, body):
                        writes.append((method,path,json.loads(body) if body else None))
                        if method != 'GET' and path not in ('/api/music/metadata','/api/requests?auto_process=true'):
                            return {'status':405,'type':'application/json','data':'e30='}
                        try: response=urllib.request.urlopen(urllib.request.Request(origin+path,method=method,data=body.encode() if body else None,headers={'Content-Type':'application/json'}),timeout=5)
                        except HTTPError as error: response=error
                        with response:
                            # 서버가 실제로 신청을 접수했으나 클라이언트에 성공 응답이 전달되지 않는 상황을 재현한다.
                            if fault[0]=='lost' and path=='/api/requests?auto_process=true' and response.status==201:
                                fault[0]=None
                                return {'status':503,'type':'application/json','data':base64.b64encode(b'{"detail":"lost response"}').decode()}
                            return {'status':response.status,'type':response.headers.get('Content-Type','application/octet-stream'),'data':base64.b64encode(response.read()).decode()}
                    page.expose_function('cpFetch',bridge)
                    html=(root/'frontend/ui_preview/index.html').read_text()
                    css=(root/'frontend/ui_preview/css/style.css').read_text()
                    # 테스트 브라우저에서는 로컬 글꼴 URL 대신 원본 글꼴 데이터를 사용한다.
                    import re
                    def embed(m):
                        font=root/'fonts'/m.group(1)
                        return 'url("data:application/octet-stream;base64,'+base64.b64encode(font.read_bytes()).decode()+'")' if font.exists() else m.group(0)
                    css=re.sub(r'url\("\.\./\.\./\.\./fonts/([^"]+)"\)',embed,css)
                    api=(root/'frontend/ui_preview/js/api_provider.js').read_text()
                    player=(root/'frontend/ui_preview/js/player.js').read_text()
                    player=player.replace('if(location.protocol==="file:")','if('+str(mock).lower()+')')
                    player=player.replace('import("/player/js/api_provider.js")','import(URL.createObjectURL(new Blob(['+json.dumps(api)+'],{type:"text/javascript"})))')
                    scripts="<script>window.fetch=async (path,opts={})=>{const r=await cpFetch(path,opts.method||'GET',opts.body||null);return new Response(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)),{status:r.status,headers:{'Content-Type':r.type}})};</script>"
                    scripts+='<script>'+(root/'frontend/ui_preview/js/mock_provider.js').read_text()+'</script><script>'+player+'</script>'
                    html=html.replace('<link rel="stylesheet" href="css/style.css">','<style>'+css+'</style>').replace('<script defer src="js/mock_provider.js"></script><script defer src="js/player.js"></script>','').replace('</body>',scripts+'</body>')
                    page.set_content(html,wait_until='domcontentloaded')
                with sync_playwright() as p:
                    opts={'args':['--no-sandbox']}
                    if os.environ.get('CP_CHROMIUM_PATH'): opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
                    browser=p.chromium.launch(**opts)
                    for w,h in [(1024,768),(768,1024)]:
                        page=browser.new_page(viewport={'width':w,'height':h}); page.set_default_timeout(8000)
                        errors=[]; calls=[]; accepted=[False]; fault=[None]
                        page.on('pageerror',lambda error:errors.append(str(error)))
                        page.on('dialog',lambda dialog:dialog.accept() if accepted[0] else dialog.dismiss())
                        page.route('https://i.ytimg.com/**',lambda route:route.fulfill(status=200,content_type='image/jpeg',body=(covers/f'{ids[0]}.jpg').read_bytes()))
                        page.route('https://lh3.googleusercontent.com/**',lambda route:route.fulfill(status=404,body=b'') if route.request.url.endswith('/broken') else route.fulfill(status=200,content_type='image/jpeg',body=(covers/f'{ids[0]}.jpg').read_bytes()))
                        load(page,calls,fault)
                        page.wait_for_function("document.querySelector('#settingsPanel div > span:last-child').textContent==='연결됨'")
                        page.locator('#cover > .server-cover-image').wait_for()
                        selectors=['#cover','.song-info','.progress','.transport','.footer','.signature']
                        boxes={sel:page.locator(sel).bounding_box() for sel in selectors}
                        def open_add():
                            page.locator('#addBtn').click()
                        def search(value):
                            page.locator('#addQuery').fill(value); page.locator('#addFind').click()
                        def wait_text(sel,text):
                            page.wait_for_function("([sel,text])=>document.querySelector(sel)?.textContent.includes(text)",arg=[sel,text])
                        open_add()
                        n=len(calls);page.locator('#addQuery').fill('Dear Santa');page.wait_for_timeout(250)
                        assert not any('/api/music/' in c[1] for c in calls[n:])
                        page.locator('#addFind').click();page.locator('#results .result-row').wait_for()
                        assert page.locator('#results .track-title').inner_text()=='Dear Santa'
                        page.locator('#results .lookup-cover-image').wait_for()
                        assert page.locator('#results .lookup-cover-image').evaluate('e=>e.naturalWidth')==512
                        page.locator('#results .result-row').click();assert page.locator('#metaTitle').input_value()=='Dear Santa'
                        assert page.locator('#metaArtist').input_value()=='태티서'
                        page.locator('#metaTitle').fill('');page.locator('#addConfirm').click();wait_text('#addError','곡명은 필수')
                        page.locator('#metaTitle').fill('편집 제목');page.locator('#metaArtist').fill('편집 가수')
                        page.locator('#addConfirm').click();assert not any(c[1].startswith('/api/requests?') for c in calls)
                        print(f'PASS {w}x{h} 명시 조회/썸네일/결과 선택/편집/필수 입력/권한 확인 취소',flush=True)
                        search('키없음');wait_text('#results','API 키');search('한도');wait_text('#results','한도');search('없음');wait_text('#results','검색 결과가 없습니다')
                        print(f'PASS {w}x{h} 503/429/빈 결과 표시',flush=True)
                        search('느린검색');page.locator('#addUrl').click();page.locator('#addQuery').fill('https://music.youtube.com/watch?v=abcdefghijk&si=tracking')
                        page.wait_for_function("!document.querySelector('#addFind').disabled")
                        assert page.locator('#metadata').is_hidden() and page.locator('#results .result-row').count()==0
                        page.locator('#addFind').click();page.locator('#metadata').wait_for()
                        assert page.locator('#metaTitle').input_value()=='Dear Santa'
                        assert page.locator('#metaArtist').input_value()=='태티서, 시험 가수'
                        page.locator('#metaPreview .lookup-cover-image').wait_for()
                        assert page.locator('#metaPreview .lookup-cover-image').evaluate('e=>e.naturalWidth')==512
                        assert 'googleusercontent.com' in page.locator('#metaPreview .lookup-cover-image').get_attribute('src')
                        print(f'PASS {w}x{h} 신규 구조화 메타데이터 및 정사각형 이미지 표시',flush=True)
                        assert page.locator('#metaSource').inner_text()=='https://music.youtube.com/watch?v=abcdefghijk'
                        # 누락/오류 이미지의 기존 눈송이 표시, URL 오류 원인별 안내를 검증한다.
                        for vid,expected in [('DDDDDDDDDDD','yt-dlp'),('EEEEEEEEEEE','영상을 조회'),('FFFFFFFFFFF','추출에 실패'),('GGGGGGGGGGG','제한 시간')]:
                            page.locator('#addQuery').fill('https://music.youtube.com/watch?v='+vid);page.locator('#addFind').click()
                            wait_text('#results',expected);assert 'API 키' not in page.locator('#results').inner_text()
                            assert page.locator('#metadata').is_hidden()
                        for vid in ['HHHHHHHHHHH','IIIIIIIIIII']:
                            page.locator('#addQuery').fill('https://music.youtube.com/watch?v='+vid);page.locator('#addFind').click();page.locator('#metadata').wait_for()
                            if vid=='HHHHHHHHHHH':
                                assert page.locator('#metaTitle').input_value()=='제목 미상' and page.locator('#metaArtist').input_value()=='아티스트 미상'
                                wait_text('#addError','누락')
                            page.wait_for_timeout(150)
                            assert page.locator('#metaPreview .lookup-cover-image').count()==0 and page.locator('#metaPreview .thumb svg').count()==1
                        print(f'PASS {w}x{h} URL 404/502/503/504 및 누락 정보/이미지 대체',flush=True)
                        page.locator('#addQuery').fill('https://music.youtube.com/watch?v=JJJJJJJJJJJ')
                        # 브라우저 중계 콜백과의 경쟁을 피하기 위해 조회 시작/입력 변경을 같은 이벤트 루프에서 검사한다.
                        assert page.evaluate("""()=>{const f=document.querySelector('#addFind'),q=document.querySelector('#addQuery');f.click();const busy=f.disabled&&document.querySelector('#results').textContent.includes('URL 정보 조회 중');q.value='https://music.youtube.com/watch?v=abcdefghijk&si=tracking';q.dispatchEvent(new Event('input',{bubbles:true}));return busy}""")
                        page.wait_for_function("!document.querySelector('#addFind').disabled")
                        assert page.locator('#metadata').is_hidden()
                        page.locator('#addFind').click();page.locator('#metadata').wait_for()
                        page.locator('#metaTitle').fill('편집 제목');page.locator('#metaArtist').fill('편집 가수')
                        print(f'PASS {w}x{h} 이전 조회 폐기 및 URL 정규화',flush=True)
                        accepted[0]=True
                        if w==1024:
                            page.locator('#addConfirm').click();page.locator('#modal').wait_for(state='hidden')
                            page.wait_for_function("document.querySelectorAll('#tracks .track').length===3")
                            post=[c for c in calls if c[1].startswith('/api/requests?')]
                            assert len(post)==1 and post[0][2]=={'title':'편집 제목','artist':'편집 가수','source_url':'https://music.youtube.com/watch?v=abcdefghijk'}
                            print('PASS 기존 보관곡 재사용 및 수정된 신청 필드 전달',flush=True)
                        else:
                            page.locator('#addConfirm').click();wait_text('#addError','이미 플레이리스트')
                            assert len([c for c in calls if c[1].startswith('/api/requests?')])==1
                            print('PASS 동일 음원의 409 중복 신청 차단',flush=True)
                            page.locator('#addQuery').fill('https://music.youtube.com/watch?v=KKKKKKKKKKK');page.locator('#addFind').click();page.locator('#metadata').wait_for()
                            page.locator('#metaTitle').fill('신규 등록 시험곡');page.locator('#metaArtist').fill('수정 시험 가수')
                            page.locator('#addConfirm').click();page.locator('#modal').wait_for(state='hidden')
                            page.wait_for_function("document.querySelectorAll('#tracks .track').length===4 && document.querySelector('#tracks').textContent.includes('신규 등록 시험곡')",timeout=12000)
                            registered=json.load(urllib.request.urlopen(origin+'/api/requests'))['requests']
                            song=next(row for row in registered if row['source_url'].endswith('v=KKKKKKKKKKK'))
                            assert song['status']=='registered' and song['title']=='신규 등록 시험곡' and song['artist']=='수정 시험 가수'
                            print('PASS 신규 URL 신청 접수 후 실제 등록/자동 대기열 갱신(로컬 시험 MP3/모의 AI)',flush=True)
                            open_add();page.locator('#addUrl').click()
                            page.locator('#addQuery').fill('https://music.youtube.com/watch?v=ABCDEFGHIJK');page.locator('#addFind').click();page.locator('#metadata').wait_for()
                            page.locator('#addConfirm').click();page.locator('#modal').wait_for(state='hidden')
                            page.locator('#menuBtn').click();page.locator('[data-panel="requests"]').click()
                            page.wait_for_function("document.querySelector('#modalBody')?.textContent.includes('검증용 실패')",timeout=10000)
                            print('PASS 신규 신청 접수 및 3초 주기 상태 갱신/실패 표시',flush=True)
                            page.locator('#modalClose').click()
                            open_add();page.locator('#addUrl').click();page.locator('#addQuery').fill('https://example.com/invalid');page.locator('#addFind').click()
                            wait_text('#results','개별 영상 URL만 지원');assert page.locator('#metadata').is_hidden()
                            page.locator('#addQuery').fill('https://music.youtube.com/watch?v=CCCCCCCCCCC');page.locator('#addFind').click();page.locator('#metadata').wait_for()
                            fault[0]='lost';n=len([c for c in calls if c[1].startswith('/api/requests?')]);page.locator('#addConfirm').click()
                            wait_text('#addError','결과를 확정할 수 없습니다');assert page.locator('#addConfirm').is_disabled()
                            page.locator('#modalClose').click();open_add();search('Dear Santa');page.locator('#results .result-row').click()
                            assert page.locator('#addConfirm').is_disabled();assert len([c for c in calls if c[1].startswith('/api/requests?')])==n+1
                            page.locator('#modalClose').click()
                            print('PASS 잘못된 URL 차단 및 신청 응답 유실 시 재전송 차단',flush=True)
                        assert boxes=={sel:page.locator(sel).bounding_box() for sel in selectors}
                        assert page.locator('#elapsed').inner_text()=='0:00'
                        assert all(c[0]=='GET' or c[1] in ('/api/music/metadata','/api/requests?auto_process=true') for c in calls)
                        assert not errors,errors
                        print(f'PASS {w}x{h} 메인 레이아웃 및 재생 제어 차단 유지',flush=True)
                        page.close()
                    browser.close()
                control=json.load(urllib.request.urlopen(origin+'/api/playback/settings')); snapshot=json.load(urllib.request.urlopen(origin+'/api/playback/snapshot'))
                assert not control['managed'] and control['state_revision']==0
                assert snapshot['queue']['current'] is None and not snapshot['history'] and len(snapshot['playlist']['items'])==4
                assert len(snapshot['pending_requests'])==2 and snapshot['pending_requests'][0]['processing_state']=='failed'
                print('PASS DB 관리 상태/재생 이력 유지 및 신청 결과 반영',flush=True)
            finally: server.should_exit=True;thread.join(timeout=10);sock.close()

if __name__=='__main__': run()
