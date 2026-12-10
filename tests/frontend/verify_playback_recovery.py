"""동일 세션 복구 검증: 실제 MP3·FastAPI·격리 DB, Chromium 및 출처별 모의 저장소. 운영 DB는 사용하지 않는다."""
import os, sys, tempfile, subprocess, shutil, base64, json
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/"tests"))
from backend import main, database_manager as dm, data_repository, playlist_manager as pm, playback_manager as playback

def run_case(browser,width,height):
    temp=ROOT/'tests/temp';temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='cp_audio_',dir=temp) as dirname:
        root=Path(dirname);audio=root/'audio';audio.mkdir();(root/'covers').mkdir()
        shutil.copytree(ROOT/'frontend/ui_preview',root/'frontend/ui_preview')
        db=root/'data/christmas.db';dm.initialize_database(db);pid=pm.get_or_create_default_playlist(db_path=db)['id'];ids=[]
        for i in range(3):
            sid=dm.generate_id('song',db);ids.append(sid);filename=f'{sid}_test.mp3'
            subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i',f'sine=frequency={440+i*110}:duration=12','-ac','2','-q:a','4',str(audio/filename)],check=True)
            song={'id':sid,'title':f'시험곡 {i+1}','artist':'시험 가수','source_url':f'https://music.youtube.com/watch?v={str(i+1)*11}', 'audio':{'filename':filename,'duration':12,'format':'mp3'},'analysis':{'analyzed':True,'analyzed_at':'t','energy':.25,'bpm':120},'highlight':None,'review_status':'pending','playback_modes':{'A':[{'start':1,'end':10}], 'B':[{'start':1,'end':3},{'start':8,'end':10}], 'C':[{'start':0,'end':12}]},'playback_durations':{'A':9,'B':4,'C':12}}
            with dm.transaction(db) as conn:data_repository.insert_song(conn,song)
            pm.add_song(pid,sid,db_path=db)
        playback.sync_queue(pid,'A',auto_order=False,db_path=db)
        with patch.multiple(main,PROJECT_DIR=root,AUDIO_DIR=audio,DB_PATH=db,active_auto_requests=set(),reanalysis_jobs={},legacy_analysis_pins={}):
            with TestClient(main.app) as client:
                page=None
                calls=[];errors=[]
                def bridge(path,method,body):
                    result=client.request(method,path,content=body,headers={'Content-Type':'application/json'})
                    calls.append((method,path,result.status_code))
                    return {'status':result.status_code,'type':result.headers.get('content-type','application/octet-stream'),'data':base64.b64encode(result.content).decode()}
                ui=ROOT/'frontend/ui_preview';html=(ui/'index.html').read_text(encoding='utf-8');css=(ui/'css/style.css').read_text(encoding='utf-8');api=(ui/'js/api_provider.js').read_text(encoding='utf-8');player=(ui/'js/player.js').read_text(encoding='utf-8')
                player=player.replace('import("/player/js/api_provider.js")','import(URL.createObjectURL(new Blob(['+json.dumps(api)+'],{type:"text/javascript"})))')
                # 브라우저의 직접 HTTP 이동이 차단된 개발 환경에서 실제 API의 MP3 바이트를 중계한다.
                needle="audio.src='/api/songs/'+encodeURIComponent(track.song_id)+'/audio';audio.load();"
                assert player.count(needle)==1
                player=player.replace(needle,"const response=await fetch('/api/songs/'+encodeURIComponent(track.song_id)+'/audio');if(!response.ok)throw new Error('음원 조회 실패');audio.src=URL.createObjectURL(await response.blob());audio.load();")
                script="""<script>window.cpMedia=[];const NativeAudio=window.Audio;window.Audio=function(...args){const a=new NativeAudio(...args);window.cpMedia.push(a);return a};window.Audio.prototype=NativeAudio.prototype;
                window.fetch=async(path,opts={})=>{const r=await cpFetch(path,opts.method||'GET',opts.body||null);return new Response(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)),{status:r.status,headers:{'Content-Type':r.type}})};</script>"""
                html=html.replace('<link rel="stylesheet" href="css/style.css">','<style>'+css+'</style>').replace('<script defer src="js/mock_provider.js"></script>','').replace('<script defer src="js/player.js"></script>','').replace('</body>',script+'<script>'+player+'</script></body>')
                # 개발 환경 브라우저의 직접 URL 이동이 차단되어 새 페이지마다 동일 출처 저장소를 모의한다.
                origin='https://prototype.test/player/'
                alternate='https://second-prototype.test/player/'
                stores={};dialogs=[];active_origin=None
                def load(url=origin):
                    nonlocal page,active_origin
                    if page:
                        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
                        stores[active_origin]=page.evaluate('window.cpStorage')
                        page.close()
                    active_origin=url
                    page=browser.new_page(viewport={'width':width,'height':height});page.set_default_timeout(12000)
                    page.on('pageerror',lambda err:errors.append(str(err)))
                    page.on('dialog',lambda d:(dialogs.append(d.message),d.dismiss()))
                    page.expose_function('cpFetch',bridge)
                    storage="<script>window.cpStorage="+json.dumps(stores.get(url,{}))+";Object.defineProperty(window,'localStorage',{value:{getItem(k){return window.cpStorage[k]??null},setItem(k,v){window.cpStorage[k]=String(v)}}});</script>"
                    page.set_content(html.replace('</head>',storage+'</head>'),wait_until='domcontentloaded')
                    page.wait_for_function("document.querySelector('#settingsPanel div > span:last-child').textContent==='연결됨'")
                def q():return client.get('/api/playback/snapshot').json()['queue']
                def hist():return playback.get_history(pid,db_path=db)
                def playing():page.wait_for_function("window.cpMedia.some(a=>!a.paused&&a.currentTime>0)")
                def paused():page.wait_for_function("window.cpMedia.every(a=>a.paused)")
                def mode(m):
                    page.locator(f'[data-mode={m}]').click();page.wait_for_function("document.querySelector('#screen').dataset.settingsPending==='false'")
                def seek(t):page.locator('#progress').evaluate('(e,t)=>{e.value=t;e.dispatchEvent(new Event("input",{bubbles:true}))}',t)
                def row(sid):return page.locator(f'#tracks [data-song-id="{sid}"] .track-select')
                def current(sid):page.wait_for_function('(sid)=>document.querySelector(`#tracks [data-song-id="${sid}"]`)?.dataset.currentState==="playing"',arg=sid)
                def ok(label):print(f'PASS {width}x{height} {label}',flush=True)
                def writes():return [c for c in calls if c[0]=='POST' and c[1] in ('/api/playback/finish','/api/playback/select','/api/playback/next','/api/playback/previous','/api/playback/restart')]
                load();assert q()['current'] is None;mode('B');page.locator('#play').click();playing();sid=q()['current']['song_id'];current(sid)
                page.locator('#play').click();paused();seek(2.6)
                page.wait_for_function("window.cpMedia.some(a=>!a.seeking&&a.currentTime>=8.5)")
                page.wait_for_function("JSON.parse(localStorage.getItem('christmas-player.playback-checkpoint.v1')).position>=2.5")
                mode('C');before=q()['current'];oldhist=hist();n=len(writes());load();paused();assert q()['current']==before and hist()==oldhist and len(writes())==n
                assert float(page.locator('#progress').input_value())>=2.5;assert page.locator('#duration').inner_text()=='0:04';ok('새로고침 시 자동 재생 및 오류 이력 없음·저장 위치 표시')
                page.locator('#play').click();playing();assert q()['current']==before and hist()==oldhist and len(writes())==n
                assert page.evaluate("window.cpMedia.some(a=>!a.paused&&a.currentTime>=8.5)");assert q()['current']['playback_mode']=='B';page.locator('#play').click();paused();ok('기존 ID 및 고정된 B 구간·누적 재생 위치 복원')
                load();row(sid).click();playing();assert q()['current']==before and len(writes())==n
                assert page.evaluate("window.cpMedia.some(a=>!a.paused&&a.currentTime>=1&&a.currentTime<2)");page.locator('#play').click();paused();ok('현재곡 직접 선택은 첫 구간부터 재생')
                load(alternate);assert float(page.locator('#progress').input_value())==0;page.locator('#play').click();playing();assert q()['current']==before and len(writes())==n
                assert page.evaluate("window.cpMedia.some(a=>!a.paused&&a.currentTime>=1&&a.currentTime<2)");page.locator('#play').click();paused();ok('다른 출처에서 저장 위치 없이 동일 ID 재생')
                load();target=next(i for i in ids if i!=sid);row(target).click();current(target)
                assert q()['current']['song_id']==target and q()['current']['playback_mode']=='C';assert any(h['song_id']==sid and h['status']=='SKIPPED' for h in hist());assert not any(h['status']=='ERROR' for h in hist());page.locator('#play').click();paused();ok('첫 조작으로 다른 곡 선택·정상 SKIPPED 이력')
                seek(5.4);page.wait_for_function("JSON.parse(localStorage.getItem('christmas-player.playback-checkpoint.v1')).position>=5.3");before=q()['current'];n=len(writes());load();page.locator('#previous').click();page.wait_for_function("window.cpMedia.some(a=>a.readyState>=2&&!a.seeking&&a.currentTime<0.2)");paused();assert q()['current']==before and len(writes())==n;ok('복원 전 3초 초과 이전 버튼은 현재곡 처음·일시정지 유지')
                load();page.locator('#previous').click();current(sid);assert q()['current']['song_id']==sid;page.locator('#play').click();paused();load();page.locator('#next').click();current(target);assert q()['current']['song_id']==target;page.locator('#play').click();paused();ok('복원 전 이전·다음 버튼 정상 탐색')
                before=q()['current'];oldhist=hist();n=len(writes());load();file=audio/f'{target}_test.mp3';saved=file.read_bytes();file.write_bytes(b'not an MP3');page.locator('#play').click();page.wait_for_function("document.querySelector('#error').textContent.includes('디코딩')",timeout=17000);assert q()['current']==before and hist()==oldhist and len(writes())==n;file.write_bytes(saved);ok('복원 준비 실패 시 현재곡과 기록 유지')
                # 오래된 화면에서 조작하면 최신 서버 identity로 바뀌었음을 표시하며 임의 재생하지 않는다.
                load();old=q();candidate=next(x for x in old['waiting'] if x['song_id']!=old['current']['song_id']);body={'expected_revision':old['state_revision'],'playback_id':old['current']['playback_id'],'created_at':old['current']['created_at'],'song_id':candidate['song_id'],'target_playback_id':candidate['playback_id'],'target_created_at':candidate['created_at']};assert client.post('/api/playback/select',json=body).status_code==200
                latest=q()['current'];n=len(writes());page.locator('#play').click();page.wait_for_function("document.querySelector('#error').textContent.includes('현재곡이 변경')");paused();assert q()['current']==latest and len(writes())==n;ok('동시 서버 identity 변경 감지·잘못된 세션 복원 차단')
                assert not dialogs,dialogs;assert not errors,errors;assert not any(h['status']=='ERROR' for h in hist());ok('이전 오류 종료 팝업 및 ERROR 이력 미발생')
                page.close()
if __name__=='__main__':
    with sync_playwright() as p:
        opts={'args':['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
        browser=p.chromium.launch(**opts)
        try:
            for width,height in [(1024,768),(768,1024)]:run_case(browser,width,height)
        finally:browser.close()
