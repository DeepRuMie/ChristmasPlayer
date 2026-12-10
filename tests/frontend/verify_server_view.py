"""임시 DB 및 실제 FastAPI로 브라우저 조회 화면을 검증한다."""
import json, os, shutil, socket, sys, tempfile, threading, time, urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright
from backend import main, database_manager as dm, data_repository, playlist_manager, playback_manager


def run():
    with tempfile.TemporaryDirectory(prefix='cp_view_') as d:
        root=Path(d); audio=root/'audio'; audio.mkdir(); covers=root/'covers'; covers.mkdir()
        shutil.copytree(ROOT/'frontend/ui_preview',root/'frontend/ui_preview')
        if (ROOT/'fonts').is_dir(): shutil.copytree(ROOT/'fonts',root/'fonts')
        db=root/'data/christmas.db'; dm.initialize_database(db)
        pid=playlist_manager.get_or_create_default_playlist(db_path=db)['id']; ids=[]
        for i,(title,artist) in enumerate([('Merry & Happy','TWICE'),('Winter Wonderland','성시경'),('Dear Santa','태티서')]):
            sid=dm.generate_id('song',db); ids.append(sid); filename=f'{sid}_test.mp3'
            (audio/filename).write_bytes(b'test fixture, not actual audio')
            song={'id':sid,'title':title,'artist':artist,'source_url':None,'audio':{'filename':filename,'duration':193,'format':'mp3'},'analysis':{'analyzed':True,'analyzed_at':'t','energy':.25,'bpm':120,'structure':{'beats':[.2,.7],'downbeats':[.2],'beat_positions':[1,2]}},'highlight':None,'review_status':'pending','playback_modes':{'A':[{'start':1,'end':191}],'B':[{'start':5,'end':105}],'C':[{'start':0,'end':193}]},'playback_durations':{'A':190,'B':100,'C':193}}
            with dm.transaction(db) as conn: data_repository.insert_song(conn,song)
            if i<2: playlist_manager.add_song(pid,sid,db_path=db)
        playback_manager.sync_queue(pid,"A",auto_order=False,db_path=db)
        Image.new('RGB',(512,512),'#7c2940').save(covers/f'{ids[0]}.jpg')
        (covers/f'{ids[2]}.jpg').write_bytes(b'\xff\xd8broken\xff\xd9')
        with patch.multiple(main,PROJECT_DIR=root,AUDIO_DIR=audio,DB_PATH=db,active_auto_requests=set()):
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
                def load(page, writes, *, fail=False, mock=False):
                    def bridge(path, method):
                        if method != 'GET':
                            writes.append(method+' '+path)
                            return {'status':405,'type':'application/json','data':'e30='}
                        if fail and path=='/api/playback/settings':
                            return {'status':503,'type':'application/json','data':base64.b64encode(b'{"detail":"test failure"}').decode()}
                        try: response=urllib.request.urlopen(origin+path,timeout=5)
                        except HTTPError as error: response=error
                        with response:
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
                    scripts="<script>window.fetch=async (path,opts={})=>{const r=await cpFetch(path,opts.method||'GET');return new Response(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)),{status:r.status,headers:{'Content-Type':r.type}})};</script>"
                    scripts+='<script>'+(root/'frontend/ui_preview/js/mock_provider.js').read_text()+'</script><script>'+player+'</script>'
                    html=html.replace('<link rel="stylesheet" href="css/style.css">','<style>'+css+'</style>').replace('<script defer src="js/mock_provider.js"></script><script defer src="js/player.js"></script>','').replace('</body>',scripts+'</body>')
                    page.set_content(html,wait_until='domcontentloaded')
                with sync_playwright() as p:
                    opts={'args':['--no-sandbox']}
                    if os.environ.get('CP_CHROMIUM_PATH'): opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
                    browser=p.chromium.launch(**opts)
                    for w,h in [(1024,768),(768,1024)]:
                        page=browser.new_page(viewport={'width':w,'height':h}); page.set_default_timeout(5000)
                        errors=[]; writes=[]
                        page.on('pageerror',lambda error:errors.append(str(error)))
                        page.on('request',lambda req:writes.append(req.method+' '+req.url) if '/api/' in req.url and req.method!='GET' else None)
                        load(page,writes)
                        
                        try: page.locator('#cover > .server-cover-image').wait_for()
                        except Exception:
                            print(errors,page.locator('#error').text_content(),page.locator('#settingsPanel').text_content(),page.locator('#songTitle').text_content(),flush=True); raise
                        page.locator('#tracks .server-cover-image').wait_for()
                        page.evaluate('document.fonts.ready')
                        assert page.locator('#songTitle').inner_text()=='Merry & Happy'
                        assert page.locator('#songArtist').inner_text()=='TWICE'
                        assert page.locator('#tracks .track-title').all_text_contents()==['Merry & Happy','Winter Wonderland']
                        assert page.locator('#duration').inner_text()=='3:10'
                        assert page.locator('#tracks .server-cover-image').count()==1
                        assert page.locator('#cover > .server-cover-image').evaluate('e=>e.naturalWidth')==512
                        assert page.locator('#cover').bounding_box()==page.locator('#cover > .server-cover-image').bounding_box()
                        print(f'PASS {w}x{h} 실제 곡/대기열/분석 길이/커버 및 SVG 대체',flush=True)
                        for id in ['play','cover','next','previous']: page.locator('#'+id).click()
                        page.locator('[data-mode="C"]').click(); page.locator('#tracks .track-select').first.click()
                        page.wait_for_timeout(1100)
                        assert page.locator('#elapsed').inner_text()=='0:00'
                        assert page.locator('[data-mode="A"]').get_attribute('aria-pressed')=='true'
                        assert page.locator('#play').get_attribute('aria-label')=='재생' and not writes
                        print(f'PASS {w}x{h} 모의 시간 진행 및 서버 변경 차단',flush=True)
                        page.locator('#searchBtn').click(); page.locator('#filter').fill('성시경')
                        assert page.locator('#tracks .track-title').all_text_contents()==['Winter Wonderland']
                        page.locator('#clear').click(); assert page.locator('#tracks .track-title').count()==2
                        page.locator('#menuBtn').click(); page.locator('[data-panel="archive"]').click()
                        assert page.locator('#modalBody .track-title').all_text_contents()==['Dear Santa']
                        page.wait_for_timeout(300); assert page.locator('#modalBody .server-cover-image').count()==0
                        page.locator('#modalClose').click()
                        page.locator('#menuBtn').click(); page.locator('[data-panel="add"]').click(); page.locator('#addQuery').fill('test'); page.locator('#addFind').click(); page.locator('#modalClose').click()
                        assert not errors,errors; assert not writes,writes
                        print(f'PASS {w}x{h} 검색/보관곡/깨진 이미지/미연동 조작',flush=True)
                        selectors=['#cover','.song-info','.progress','.transport','.footer','.signature']
                        boxes={s:page.locator(s).bounding_box() for s in selectors}
                        page.evaluate("document.querySelector('#cover > .server-cover-image').remove()")
                        assert boxes=={s:page.locator(s).bounding_box() for s in selectors}
                        print(f'PASS {w}x{h} 이미지 추가 전후 주요 좌표 및 크기 동일',flush=True)
                        page.close()
                    page=browser.new_page(); page.set_default_timeout(5000)
                    load(page,[],fail=True); page.wait_for_function("document.querySelector('#settingsPanel div > span:last-child').textContent==='조회 실패'")
                    assert page.locator('#songTitle').inner_text()=='재생할 곡이 없습니다' and page.locator('#tracks .track').count()==0
                    print('PASS 서버 오류 시 모의 데이터 미전환',flush=True); page.close()
                    page=browser.new_page(); page.set_default_timeout(5000)
                    load(page,[],mock=True); page.wait_for_function("document.querySelectorAll('#tracks .track').length===7")
                    page.locator('#cover').click(); assert page.locator('#cover .cover-feedback').count()==1
                    assert page.locator('#play').get_attribute('aria-label')=='재생'
                    page.locator('#cover').click(); assert page.locator('#cover .cover-feedback').get_attribute('data-playing')=='true'
                    print('PASS 파일 직접 실행의 모의 UI 및 파동 효과 보존',flush=True); browser.close()
                control=json.load(urllib.request.urlopen(origin+'/api/playback/settings')); snapshot=json.load(urllib.request.urlopen(origin+'/api/playback/snapshot'))
                assert not control['managed'] and control['state_revision']==0
                assert snapshot['queue']['current'] is None and not snapshot['history'] and len(snapshot['playlist']['items'])==2
                print('PASS 관리 상태/수록곡/재생 이력 변경 없음',flush=True)
            finally: server.should_exit=True;thread.join(timeout=10);sock.close()

if __name__=='__main__': run()
