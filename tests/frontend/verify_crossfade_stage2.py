"""실제 MP3와 FastAPI 및 격리 DB의 재생 검증. 외부 다운로드·AI는 실행하지 않는다."""
import os, sys, tempfile, subprocess, shutil, base64, json
from PIL import Image
from pathlib import Path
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
            subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i',f'sine=frequency={440+i*110}:duration=12','-ac','2','-q:a','4',str(audio/filename)],check=True)
            song={'id':sid,'title':f'시험곡 {i+1}','artist':'시험 가수','source_url':f'https://music.youtube.com/watch?v={str(i+1)*11}', 'audio':{'filename':filename,'duration':12,'format':'mp3'},'analysis':{'analyzed':True,'analyzed_at':'t','energy':.25,'bpm':120},'highlight':None,'review_status':'pending','playback_modes':{'A':[{'start':1,'end':10}], 'B':[{'start':1,'end':3},{'start':8,'end':10}], 'C':[{'start':0,'end':12}]},'playback_durations':{'A':9,'B':4,'C':12}}
            Image.new('RGB',(48,48),(40+i*60,90,100)).save(root/'covers'/f'{sid}.jpg')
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
                def fading(kind='track'):page.wait_for_function("kind=>window.cpView.crossfade?.kind===kind && window.cpView.crossfade.phase==='fading' && window.cpView.crossfade.inGain>.15",arg=kind,timeout=14000)
                def wait_current_change(old):page.wait_for_function("id=>window.cpView.session?.identity && window.cpView.state().current?.playback_id!==id && !window.cpView.audioTransition",arg=old,timeout=12000)
                def active_count():return page.evaluate('window.cpMedia.filter(a=>!a.paused).length')
                def next_calls():return sum(m=='POST' and p=='/api/playback/next' and c==200 for m,p,c in calls)
                def restart_mode(m):
                    mode(m);sid=q()['current']['song_id'] if q()['current'] else None
                    target=next(i for i in ids if i!=sid);row(target).click();current(target);return q()['current']
                # 실제 리믹스 자연 종료에서 두 음원이 중첩되며 DB는 아직 이전 곡을 가리킨다.
                page.locator('#play').click();playing();before=q()['current'];n=next_calls();ready();seek(6.6);fading()
                assert active_count()==2 and q()['current']['playback_id']==before['playback_id'] and next_calls()==n
                assert page.evaluate("Math.abs(window.cpView.session.audio.volume+window.cpView.crossfade.prepared.audio.volume-.8)<.03")
                ok('리믹스 중첩·상보 이득·논리 current 보존')
                assert page.evaluate("Math.abs(Number(document.querySelector('.crossfade-cover-image').style.opacity)-window.cpView.crossfade.inGain)<.02")
                assert page.evaluate("Number(document.querySelector('#songTitle').style.opacity)<.9")
                ok('실제 커버 및 제목 페이드 이득 동기화')
                page.locator('#volume').evaluate('(e)=>{e.value=40;e.dispatchEvent(new Event("input",{bubbles:true}))}')
                assert page.evaluate("Math.abs(window.cpView.session.audio.volume+window.cpView.crossfade.prepared.audio.volume-.4)<.03")
                page.locator('#mute').click();assert page.evaluate('window.cpMedia.filter(a=>!a.paused).every(a=>a.muted)');page.locator('#mute').click()
                ok('중첩 중 전체 볼륨 및 음소거 동시 적용')
                wait_current_change(before['playback_id']);assert active_count()==1 and next_calls()==n+1
                assert any(h['playback_id']==before['playback_id'] and h['status']=='PLAYED' for h in hist())
                assert page.evaluate('window.cpView.session.audio.currentTime>1.5 && window.cpMedia.filter(a=>!a.paused).length===1')
                ok('자연 전환 한 번 기록·다음 음원 진행 위치 유지')
                page.wait_for_function("document.querySelectorAll('#cover > .server-cover-image').length===1 && [...document.querySelectorAll('.crossfade-cover-image')].every(el=>Number(el.style.opacity)===0) && !document.querySelector('#songTitle').style.opacity")
                assert page.locator('#songTitle').inner_text()==q()['current']['title'];ok('커버 인계·제목 복구 및 중첩 리소스 정리')
                # 수동 길이와 일시정지·탐색 시 예약 정리
                page.locator('#auto').click();page.locator('#fade').evaluate('(e)=>{e.value=3;e.dispatchEvent(new Event("input",{bubbles:true}))}')
                before=q()['current'];seek(5.6);fading();assert page.evaluate('window.cpView.crossfade.end-window.cpView.crossfade.start>2.1')
                page.locator('#play').click();paused();assert q()['current']['playback_id']==before['playback_id'] and page.evaluate('window.cpView.crossfade===null')
                assert not page.locator('.crossfade-cover-image').count() and page.locator('#songTitle').inner_text()==q()['current']['title']
                ok('수동 3초 설정·중첩 중 일시정지 시 추가 음원 정리')
                seek(3);page.locator('#play').click();playing();seek(5.6);fading();seek(1);page.wait_for_function('window.cpMedia.filter(a=>!a.paused).length===1')
                assert q()['current']['playback_id']==before['playback_id'];ok('중첩 중 탐색 시 예정곡 취소')
                seek(5.6);fading();page.locator('#next').click();wait_current_change(before['playback_id']);assert active_count()==1;ok('중첩 중 수동 다음곡·추가 음원 정리')
                # 같은 곡 내부의 두 여유 구간을 중첩해도 서버 current와 곡 정보는 바뀌지 않는다.
                before=restart_mode('B');n=next_calls();fading('internal');assert page.evaluate('window.cpView.session.index===0');assert active_count()==2
                assert page.evaluate("Math.abs(window.cpView.crossfade.plan.length-2.5)<.01 && window.cpView.crossfade.plan.outStart===3 && window.cpView.crossfade.plan.inStart===5.5")
                assert q()['current']['playback_id']==before['playback_id'] and next_calls()==n
                assert not page.locator('.crossfade-cover-image').count() and page.locator('#songTitle').inner_text()==before['title'];ok('하이라이트 내부 여유 구간 2.5초 제한·동일 ID·커버 유지')
                page.wait_for_function("window.cpView.session?.index===1 && window.cpView.session.audio.currentTime>=7.98")
                assert q()['current']['playback_id']==before['playback_id'] and next_calls()==n
                assert page.evaluate('Math.abs(window.cpView.session.total-6.5)<.01');ok('내부 전환 후 누적 시간 재계산·이력 미생성')
                fading();assert page.evaluate('window.cpView.session.index===1');assert active_count()==2
                wait_current_change(before['playback_id']);assert next_calls()==n+1 and q()['current']['playback_mode']=='B';ok('하이라이트 최종 구간에서 곡 간 중첩')
                before=restart_mode('A');seek(5.6);fading();mode('C');page.wait_for_function('window.cpView.crossfade===null && window.cpMedia.filter(a=>!a.paused).length===1');assert q()['current']['playback_mode']=='A'
                seek(8.7);wait_current_change(before['playback_id']);assert q()['current']['playback_mode']=='C' and active_count()==1;ok('A에서 C로 전환 시 중첩 취소·현재 모드 보존')
                before=q()['current'];seek(10.5);page.wait_for_timeout(400);assert active_count()==1 and page.evaluate('window.cpView.crossfade===null');mode('A');seek(11.7);wait_current_change(before['playback_id']);assert q()['current']['playback_mode']=='A' and active_count()==1;ok('C에서 A로 전환 시 중첩 금지')
                # 예정곡을 순서 변경하면 사전 로딩 자료를 다시 검증한다.
                before=q()['current'];seek(3);ready();first=q()['waiting'][0]['song_id'];other=q()['waiting'][1]['song_id']
                page.locator(f'[data-song-id="{other}"] .grip').press('ArrowUp');page.wait_for_function('(sid)=>window.cpView.state().waiting[0]?.song_id===sid',arg=other)
                seek(6.6);fading();assert page.evaluate('window.cpView.crossfade.target.song_id')==other
                wait_current_change(before['playback_id']);assert q()['current']['song_id']==other;ok('대기열 이동 후 최신 예정곡 전환')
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
