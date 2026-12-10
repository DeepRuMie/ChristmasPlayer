"""프로토타입 URL 신청 및 실제 서버 세션 유지 검증. 외부 다운로드와 AI는 실행하지 않는다."""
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
                page=browser.new_page(viewport={'width':width,'height':height});page.set_default_timeout(12000)
                calls=[];errors=[];dialogs=[];page.on('pageerror',lambda err:errors.append(str(err)))
                def bridge(path,method,body):
                    result=client.request(method,path,content=body,headers={'Content-Type':'application/json'})
                    calls.append((method,path,result.status_code))
                    return {'status':result.status_code,'type':result.headers.get('content-type','application/octet-stream'),'data':base64.b64encode(result.content).decode()}
                page.expose_function('cpFetch',bridge)
                ui=ROOT/'frontend/ui_preview';html=(ui/'index.html').read_text(encoding='utf-8');css=(ui/'css/style.css').read_text(encoding='utf-8');api=(ui/'js/api_provider.js').read_text(encoding='utf-8');player=(ui/'js/player.js').read_text(encoding='utf-8')
                player=player.replace('import("/player/js/api_provider.js")','import(URL.createObjectURL(new Blob(['+json.dumps(api)+'],{type:"text/javascript"})))')
                # 브라우저의 직접 HTTP 이동이 차단된 개발 환경에서 실제 API의 MP3 바이트를 중계한다.
                needle="audio.src='/api/songs/'+encodeURIComponent(track.song_id)+'/audio';audio.load();"
                assert player.count(needle)==1
                player=player.replace(needle,"const response=await fetch('/api/songs/'+encodeURIComponent(track.song_id)+'/audio');if(!response.ok)throw new Error('음원 조회 실패');audio.src=URL.createObjectURL(await response.blob());audio.load();")
                script="""<script>window.cpMedia=[];const NativeAudio=window.Audio;window.Audio=function(...args){const a=new NativeAudio(...args);window.cpMedia.push(a);return a};window.Audio.prototype=NativeAudio.prototype;
                window.fetch=async(path,opts={})=>{const r=await cpFetch(path,opts.method||'GET',opts.body||null);return new Response(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)),{status:r.status,headers:{'Content-Type':r.type}})};</script>"""
                html=html.replace('<link rel="stylesheet" href="css/style.css">','<style>'+css+'</style>').replace('<script defer src="js/mock_provider.js"></script>','').replace('<script defer src="js/player.js"></script>','').replace('</body>',script+'<script>'+player+'</script></body>')
                page.set_content(html,wait_until='domcontentloaded')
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
                # 재생 중 기존 등록곡의 URL을 신청하는 경로를 격리 DB에서 검증한다.
                mode('C');page.locator('#play').click();playing();sid=q()['current']['song_id'];current(sid)
                archived=next(i for i in ids if i!=sid)
                item=next(x['playlist_item_id'] for x in q()['waiting'] if x['song_id']==archived)
                assert client.delete(f'/api/playlist/songs/{item}').status_code==200
                page.locator('#addBtn').click()
                assert page.locator('#addSearch').is_disabled()
                assert page.locator('#addUrl').get_attribute('aria-pressed')=='true'
                url='https://music.youtube.com/watch?v='+str(ids.index(archived)+1)*11
                result={'video_id':str(ids.index(archived)+1)*11,'title':'시험곡 '+str(ids.index(archived)+1),'artist':'시험 가수','source_url':url,'thumbnail_url':None,'metadata_status':'inferred'}
                # 외부 공급자만 모의 처리한다. 실제 API와 DB를 경유한다.
                with patch.object(main.music_metadata,'lookup_metadata',return_value=result):
                    page.locator('#addQuery').fill(url);page.locator('#addQuery').press('Enter')
                    page.wait_for_function('!document.querySelector("#metadata").hidden')
                    assert page.locator('#metaTitle').input_value()==result['title']
                assert any(m=='POST' and path=='/api/music/metadata' and code==200 for m,path,code in calls)
                assert not any('/api/music/search' in path for _,path,_ in calls)
                ok('실제 메타데이터 API 호출·외부 검색 미호출')
                identity=q()['current']['playback_id'];page.on('dialog',lambda dialog:(dialogs.append(dialog.message),dialog.dismiss()))
                page.locator('#addConfirm').click();page.wait_for_function('!document.querySelector("#modal").open')
                assert any(m=='POST' and path=='/api/requests?auto_process=true' and code==201 for m,path,code in calls)
                assert archived in [x['song_id'] for x in q()['rotation']]
                assert q()['current']['playback_id']==identity;playing()
                assert not errors,errors
                assert not dialogs,dialogs
                assert sum(m=='POST' and path=='/api/requests?auto_process=true' for m,path,_ in calls)==1
                ok('확인창 없이 한 번만 신청·현재 세션 유지')
                # 실패 신청 재시도는 실제 API를 사용하되 외부 다운로드는 모의 실패로 제한한다.
                failed_url='https://music.youtube.com/watch?v=99999999999'
                with patch.object(main,'download_music_request',side_effect=RuntimeError('모의 다운로드 실패')):
                    response=client.post('/api/requests?auto_process=true',json={'title':'실패 시험곡','artist':'시험 가수','source_url':failed_url})
                    assert response.status_code==201,response.text
                    rid=response.json()['request']['request_id']
                    page.locator('#menuBtn').click();page.locator('#menu [data-panel=requests]').click()
                    retry=page.locator('#modalBody .result-row').filter(has_text='실패 시험곡').get_by_role('button',name='재시도')
                    retry.wait_for();before=sum(m=='POST' and path=='/api/requests?auto_process=true' for m,path,_ in calls)
                    retry.click()
                    page.wait_for_function("document.querySelector('#modalBody').textContent.includes('신청을 다시 접수했습니다.')")
                    assert sum(m=='POST' and path=='/api/requests?auto_process=true' for m,path,_ in calls)==before+1
                    assert any(r['request_id']==rid for r in main.pending_auto_requests())
                    assert q()['current']['playback_id']==identity
                    assert not dialogs,dialogs
                    assert not errors,errors
                    ok('확인창 없이 실패 신청 재시도·동일 요청 ID 유지')
                page.close()
if __name__=='__main__':
    with sync_playwright() as p:
        opts={'args':['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
        browser=p.chromium.launch(**opts)
        try:
            for width,height in [(1024,768),(768,1024)]:run_case(browser,width,height)
        finally:browser.close()
