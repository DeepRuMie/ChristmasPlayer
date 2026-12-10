"""실제 MP3와 FastAPI 및 격리 DB의 재생 검증. 외부 다운로드·AI는 실행하지 않는다."""
import os, sys, tempfile, subprocess, shutil, base64, json
from pathlib import Path
from PIL import Image
from unittest.mock import patch
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from backend import main, database_manager as dm, data_repository, playlist_manager as pm, playback_manager as playback

def run_case(browser,width,height):
    temp=ROOT/'tests/temp';temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='cp_audio_',dir=temp) as dirname:
        root=Path(dirname);audio=root/'audio';audio.mkdir();(root/'covers').mkdir()
        shutil.copytree(ROOT/'frontend/ui_preview',root/'frontend/ui_preview')
        db=root/'data/christmas.db';dm.initialize_database(db);pid=pm.get_or_create_default_playlist(db_path=db)['id'];ids=[]
        for i in range(3):
            sid=dm.generate_id('song',db);ids.append(sid);filename=f'{sid}_test.mp3'
            subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i',f'sine=frequency={440+i*110}:duration=32','-ac','2','-q:a','4',str(audio/filename)],check=True)
            song={'id':sid,'title':f'시험곡 {i+1}','artist':'시험 가수','source_url':f'https://music.youtube.com/watch?v={str(i+1)*11}', 'audio':{'filename':filename,'duration':32,'format':'mp3'},'analysis':{'analyzed':True,'analyzed_at':'t','energy':.25,'bpm':120,'structure':{'bpm':120,'beats':[j*.5 for j in range(64)],'downbeats':[j*2 for j in range(16)],'beat_positions':[j%4+1 for j in range(64)]}},'highlight':None,'review_status':'pending','playback_modes':{'A':[{'start':2,'end':26}], 'B':[{'start':2,'end':10},{'start':22,'end':30}], 'C':[{'start':0,'end':32}]},'playback_durations':{'A':24,'B':16,'C':32}}
            Image.new("RGB",(48,48),(40+i*60,90,100)).save(root/"covers"/f"{sid}.jpg")
            with dm.transaction(db) as conn:data_repository.insert_song(conn,song)
            pm.add_song(pid,sid,db_path=db)
        playback.sync_queue(pid,'A',auto_order=False,db_path=db)
        with patch.multiple(main,PROJECT_DIR=root,AUDIO_DIR=audio,DB_PATH=db,active_auto_requests=set()):
            with TestClient(main.app) as client:
                page=browser.new_page(viewport={'width':width,'height':height});page.set_default_timeout(12000)
                calls=[];errors=[];page.on('pageerror',lambda err:errors.append(str(err)))
                def bridge(path,method,body):
                    result=client.request(method,path,content=body,headers={'Content-Type':'application/json'})
                    calls.append((method,path,result.status_code))
                    return {'status':result.status_code,'type':result.headers.get('content-type','application/octet-stream'),'data':base64.b64encode(result.content).decode()}
                page.expose_function('cpFetch',bridge)
                ui=ROOT/'frontend/ui_preview';html=(ui/'index.html').read_text(encoding='utf-8');css=(ui/'css/style.css').read_text(encoding='utf-8');api=(ui/'js/api_provider.js').read_text(encoding='utf-8');player=(ui/'js/player.js').read_text(encoding='utf-8')
                player=player.replace("const view=new ChristmasPlayerAudioView(emptyProvider);","const view=new ChristmasPlayerAudioView(emptyProvider);window.cpView=view;")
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
                def ready():page.wait_for_function("window.cpView.crossfade?.phase==='ready'",timeout=8000)
                def fading():page.wait_for_function("window.cpView.crossfade?.phase==='fading' && window.cpView.crossfade.inGain>.15",timeout=10000)
                def wait_current_change(old):page.wait_for_function("id=>window.cpView.session?.identity && window.cpView.state().current?.playback_id!==id && !window.cpView.audioTransition",arg=old,timeout=12000)
                def active_count():return page.evaluate('window.cpMedia.filter(a=>!a.paused).length')
                def next_calls():return sum(m=='POST' and p=='/api/playback/next' and c==200 for m,p,c in calls)
                def restart_mode(m):
                    mode(m);sid=q()['current']['song_id'] if q()['current'] else None
                    target=next(i for i in ids if i!=sid);row(target).click();current(target);return q()['current']
                # 비트 정보가 실제로 있는 경우에도 기존 리믹스 및 하이라이트 곡 간 페이드 경로를 유지한다.
                page.locator('#play').click();playing();before=q()['current'];n=next_calls()
                seek(15);ready();seek(21.8);fading();assert active_count()==2
                wait_current_change(before['playback_id']);assert next_calls()==n+1;ok('비트 배열이 있는 리믹스의 기존 곡 간 전환')
                # 5초 및 0.5초 수동 전환에서 이미지의 가시 비율이 실제 음원 진행률과 일치한다.
                page.locator('#auto').click()
                for length in (5,.5):
                    page.locator('#fade').evaluate('(e,t)=>{e.value=t;e.dispatchEvent(new Event("input",{bubbles:true}))}',length)
                    before=q()['current'];seek(15);ready();seek(24-length-.4)
                    fading();assert page.evaluate("Math.abs(Number(document.querySelector('.crossfade-cover-layer').style.opacity)-window.cpView.crossfade.inGain)<.08")
                    wait_current_change(before['playback_id']);ok(f'수동 {length}초의 실제 페이드 및 이미지 동기화')
                page.locator('#auto').click();before=restart_mode('B');n=next_calls();original=before['playback_id']
                seek(2);page.wait_for_function("window.cpView.highlightJoin?.phase==='ready'")
                seek(4) # 탐색으로 기존 예약을 폐기하더라도 재준비할 시간이 남는다.
                page.wait_for_function("window.cpView.highlightJoin?.phase==='ready'")
                page.wait_for_function("window.cpView.highlightJoin?.phase==='fading' && window.cpView.highlightJoin.progress>.15",timeout=16000)
                assert active_count()==2 and q()['current']['playback_id']==original and next_calls()==n
                assert page.evaluate("Math.abs(window.cpView.highlightJoin.plan.length-4)<.01 && window.cpView.highlightJoin.plan.outStart===10 && window.cpView.highlightJoin.plan.inStart===18")
                assert not page.locator('.crossfade-cover-layer').count() and page.locator('#songTitle').inner_text()==before['title']
                assert page.evaluate("Math.abs(window.cpView.session.audio.volume+window.cpView.highlightJoin.prepared.audio.volume-.8)<.04")
                ok('동일곡 내부 2마디 중첩·현재 ID·커버·볼륨 유지')
                page.wait_for_function("window.cpView.session?.index===1 && !window.cpView.highlightJoin && window.cpView.session.audio.currentTime>=21.99",timeout=10000)
                assert q()['current']['playback_id']==original and next_calls()==n and active_count()==1;ok('내부 전환 후 뒤 구간 이어 재생·DB 변경 없음')
                ready();fading();assert active_count()==2 and page.evaluate('window.cpView.session.index===1')
                wait_current_change(original);assert next_calls()==n+1;ok('내부 전환 이후 기존 하이라이트 곡 간 페이드')
                # 중첩 중 일시정지 및 탐색은 기존 오디오를 유지하고 보조 오디오만 폐기한다.
                before=restart_mode('B');seek(2);page.wait_for_function("window.cpView.highlightJoin?.phase==='fading' && window.cpView.highlightJoin.progress>.1",timeout=15000)
                page.locator('#play').click();paused();assert q()['current']['playback_id']==before['playback_id'] and page.evaluate('window.cpView.highlightJoin===null');ok('내부 페이드 일시정지·정리')
                seek(0);page.locator('#play').click();page.wait_for_function("window.cpView.highlightJoin?.phase==='fading' && window.cpView.highlightJoin.progress>.1",timeout=15000)
                seek(10);page.wait_for_function("window.cpView.highlightJoin===null && window.cpView.session.index===1 && window.cpMedia.filter(a=>!a.paused).length===1")
                assert q()['current']['playback_id']==before['playback_id'];ok('내부 페이드 탐색·정리')
                page.locator('#play').click();paused();assert not errors,errors;assert not any(h['status']=='ERROR' for h in hist())
                page.close()
if __name__=='__main__':
    with sync_playwright() as p:
        opts={'args':['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
        browser=p.chromium.launch(**opts)
        try:
            for width,height in [(1024,768),(768,1024)]:run_case(browser,width,height)
        finally:browser.close()
