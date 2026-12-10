"""실제 MP3와 FastAPI 및 격리 DB의 재생 검증. 외부 다운로드·AI는 실행하지 않는다."""
import os, sys, tempfile, subprocess, shutil, base64, json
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
                assert q()['current'] is None and not hist();ok('초기 조회만으로 재생 기록 생성 금지')
                mode('B');page.locator('#play').click();playing();sid=q()['current']['song_id'];current(sid)
                assert q()['current']['playback_mode']=='B';assert page.locator('#duration').inner_text()=='0:04'
                assert any('/audio' in p and c in (200,206) for _,p,c in calls);ok('실제 MP3 준비 및 하이라이트 시작')
                # 이전 이력이 없는 첫 곡에서는 3초 이내 이전곡도 현재 구간 처음으로 되돌린다.
                seek(1.4);page.wait_for_function('window.cpMedia.some(a=>!a.paused&&a.currentTime>=2.4)');before=q()['current'];page.locator('#previous').click();page.wait_for_function('window.cpMedia.some(a=>!a.paused&&a.currentTime<1.6)');assert q()['current']==before;ok('이전 이력 없는 첫 곡 시작점 복귀')
                page.wait_for_function('window.cpMedia.some(a=>!a.paused&&a.currentTime>=8)',timeout=9000)
                assert page.locator('#elapsed').inner_text() in ('0:02','0:03');ok('하이라이트 구간 건너뛰기 및 누적 시간')
                page.locator('#play').click();paused();before=q()['current'];t=page.locator('#progress').input_value();page.wait_for_timeout(250);assert page.locator('#progress').input_value()==t
                page.locator('#cover').click();playing();assert q()['current']==before;ok('일시정지·커버 재생 및 동일 현재곡 유지')
                mode('C');assert q()['current']['playback_mode']=='B';assert page.locator('#duration').inner_text()=='0:04';ok('모드 변경 중 현재 구간 유지')
                page.wait_for_function("document.querySelector('#duration').textContent==='0:12'",timeout=10000);playing();assert q()['current']['playback_mode']=='C';assert q()['current']['song_id']!=sid
                assert any(h['song_id']==sid and h['status']=='PLAYED' for h in hist());ok('자연 종료·다음 원곡 시작·실제 이력')
                sid2=q()['current']['song_id'];seek(5);page.wait_for_function("window.cpMedia.some(a=>!a.paused&&a.currentTime>=5)");before=q()['current'];page.locator('#previous').click();page.wait_for_function("window.cpMedia.some(a=>!a.paused&&a.currentTime<1)");assert q()['current']==before;ok('3초 초과 이전곡은 현재곡 처음으로 탐색')
                page.locator('#previous').click();current(sid);assert q()['current']['song_id']==sid;ok('3초 이하 이전곡 및 탐색 이력')
                page.locator('#next').click();current(sid2);assert q()['current']['song_id']==sid2;ok('수동 다음곡은 이전 탐색 경로 복귀')
                page.locator('#repeat').click();page.locator('#repeat').click();page.wait_for_function("document.querySelector('#screen').dataset.settingsPending==='false'");assert q()['settings']['repeat_mode']=='one'
                before=q()['current']['playback_id'];seek(11.8);page.wait_for_function("window.cpMedia.filter(a=>!a.paused).some(a=>a.currentTime<1)",timeout=10000)
                assert q()['current']['song_id']==sid2 and q()['current']['playback_id']!=before;ok('원곡 한 곡 반복 자연 종료 시 새 재생 항목')
                page.locator('#volume').evaluate('(e)=>{e.value=35;e.dispatchEvent(new Event("input",{bubbles:true}))}');assert page.evaluate('window.cpMedia.find(a=>!a.paused).volume')==.35
                page.locator('#mute').click();assert page.evaluate('window.cpMedia.find(a=>!a.paused).muted');page.locator('#mute').click();assert not page.evaluate('window.cpMedia.find(a=>!a.paused).muted');ok('실제 미디어 볼륨 및 음소거')
                other=next(i for i in ids if i!=sid2);row(other).click();current(other);assert q()['current']['song_id']==other;ok('목록 직접 선택')
                # 실제 원곡 범위 응답 및 잘못된 파일의 사전 준비 실패를 검증한다.
                res=client.get(f'/api/songs/{other}/audio',headers={'Range':'bytes=0-127'});assert res.status_code==206 and len(res.content)==128;ok('MP3 HTTP 바이트 범위 API')
                page.locator('#play').click();paused();bad=next(i for i in ids if i!=other);file=audio/f'{bad}_test.mp3';saved=file.read_bytes();file.write_bytes(b'not an MP3')
                before=q()['current'];n=len([c for c in calls if c[0]=='POST' and '/api/playback/' in c[1]])
                row(bad).click();page.wait_for_function("document.querySelector('#error').textContent.includes('디코딩')",timeout=17000)
                assert q()['current']==before and len([c for c in calls if c[0]=='POST' and '/api/playback/' in c[1]])==n;file.write_bytes(saved);ok('손상된 MP3의 재생 전 차단·현재곡 보존')
                mode('A');row(bad).click();current(bad);assert q()['current']['playback_mode']=='A' and page.locator('#duration').inner_text()=='0:09';ok('리믹스 구간 시작·재생 길이')
                page.locator('#next').click();page.wait_for_function("document.querySelector('#tracks .track[data-current-state=playing]') && document.querySelector('#tracks .track[data-current-state=playing]').dataset.songId!=="+repr(bad));playing();assert q()['current']['playback_mode']=='A' and q()['current']['song_id']!=bad;ok('리믹스 대기열 수동 다음곡')
                mode('C');page.locator('#repeat').click();page.wait_for_function("document.querySelector('#screen').dataset.settingsPending==='false'");assert q()['settings']['repeat_mode']=='none'
                # A의 현재 구간이 끝나면 C로 전환하며, 반복 없음에서는 새 주기를 시작하지 않는다.
                seek(8.8);page.wait_for_function("document.querySelector('#duration').textContent==='0:12'",timeout=12000)
                def finish_current():
                    old=q()['current']['playback_id'];seek(11.9)
                    for _ in range(100):
                        page.wait_for_timeout(100);now=q()['current']
                        if now is None or now['playback_id']!=old:
                            if now:current(now['song_id'])
                            return now
                    raise AssertionError('자연 종료 시간 초과')
                for _ in range(4):
                    if q()['current'] is None:break
                    finish_current()
                assert q()['current'] is None and q()['cycle']['status']=='ended' and not q()['waiting'];paused();ok('원곡 반복 없음·마지막 곡 종료')
                page.locator('#play').click();playing();assert q()['current'] and q()['cycle']['status']=='active';ok('종료 후 재생 버튼으로 새 주기 시작')
                page.locator('#repeat').click();page.wait_for_function("document.querySelector('#screen').dataset.settingsPending==='false'");assert q()['settings']['repeat_mode']=='all'
                cycle=q()['cycle']['id']
                for _ in range(4):
                    if q()['cycle']['id']!=cycle:break
                    assert finish_current() is not None
                assert q()['cycle']['id']!=cycle;ok('원곡 전체 반복·새 주기 자동 시작')
                page.locator('#play').click();paused();assert not errors,errors
                page.close()
if __name__=='__main__':
    with sync_playwright() as p:
        opts={'args':['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
        browser=p.chromium.launch(**opts)
        try:
            for width,height in [(1024,768),(768,1024)]:run_case(browser,width,height)
        finally:browser.close()
