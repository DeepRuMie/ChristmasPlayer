"""실제 MP3와 FastAPI 및 격리 DB의 재생 검증. 외부 다운로드·AI는 실행하지 않는다."""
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
                assert q()['managed'] and q()['current'] is None and not hist()
                assert any(m=='POST' and p=='/api/playback/sync' for m,p,c in calls);ok('초기 관리 활성화·동기화 및 이력 미생성')
                assert page.locator('[data-panel=history]').count()==0;assert page.locator('[data-panel=edit]').count()==1
                mode('C');page.locator('#play').click();playing();sid=q()['current']['song_id'];current(sid)
                # 완료곡은 통합 목록 맨 뒤에 일반 행으로 남는다.
                page.locator('#next').click();page.wait_for_function('document.querySelector("#tracks .track[data-current-state=playing]") && document.querySelector("#tracks .track[data-current-state=playing]").dataset.songId!=='+repr(sid));now=q()['current']['song_id']
                assert q()['rotation'][-1]['song_id']==sid and not q()['rotation'][-1]['playback_id']
                assert page.locator('.completed-heading,.track.completed').count()==0;assert row(sid).count()==1;assert not page.locator(f'[data-song-id="{sid}"] .grip').is_disabled();ok('원곡 완료곡 일반 행·맨 뒤 이동')
                # 완료곡을 이동해도 현재 세션은 유지한다.
                before=q()['current'];page.locator(f'[data-song-id="{sid}"] .grip').press('ArrowUp');page.wait_for_function('document.querySelector("#tracks .track-wrap:nth-child(2) .track").dataset.songId==='+repr(sid))
                assert q()['current']==before;assert any('/rotation/' in p and m=='PATCH' for m,p,c in calls);ok('완료곡 회전 순서 변경·현재곡 유지')
                row(sid).click();current(sid);assert q()['current']['song_id']==sid;ok('대기 행 없는 완료곡 직접 선택')
                # 현재 세션의 제목을 수정해도 오디오 및 식별자가 유지된다.
                page.locator('#play').click();paused();before=q()['current'];n=len([c for c in calls if '/audio' in c[1] and c[0]=='GET']);beforefile=(audio/f'{sid}_test.mp3').read_bytes()
                page.locator('#menuBtn').click();page.locator('[data-panel=edit]').click();page.locator('#modalBody .result-row').filter(has_text='시험곡 '+str(ids.index(sid)+1)).click();page.locator('#editArtist').fill('수정 가수');page.get_by_role('button',name='저장',exact=True).click();page.wait_for_function('document.querySelector("#songArtist").textContent==="수정 가수"')
                assert q()['current']['playback_id']==before['playback_id'];assert (audio/f'{sid}_test.mp3').read_bytes()==beforefile;assert len([c for c in calls if '/audio' in c[1] and c[0]=='GET'])==n;ok('현재곡 정보 수정·파일·세션 보존')
                # 실제 재분석 API를 사용하며 분석 함수만 격리된 모의 결과로 대체한다.
                from test_api_sqlite import integrated_result
                result=integrated_result();result['librosa']['duration']=12;result['playback']['playback_modes']={'A':[{'start':2,'end':6}],'B':[{'start':3,'end':5}],'C':[{'start':0,'end':12}]};result['playback']['playback_durations']={'A':4,'B':2,'C':12}
                with patch.object(main,'analyze_integrated',return_value=result):
                    page.locator('#reanalyzeBtn').click();page.wait_for_function('document.querySelector("#reanalysisStatus").textContent.includes("분석 완료")',timeout=15000)
                snap=client.get('/api/playback/snapshot').json();assert snap['current_playback_song']['playback_durations']['A']==9;assert next(t for t in snap['songs'] if t['id']==sid)['playback_durations']['A']==4
                assert q()['current']['playback_id']==before['playback_id'];assert len([c for c in calls if '/audio' in c[1] and c[0]=='GET'])==n;ok('재분석 완료·기존 세션 구간 고정')
                page.locator('#modalClose').click();mode('A');other=next(i for i in ids if i!=sid);row(other).click();current(other);row(sid).click();current(sid);assert page.locator('#duration').inner_text()=='0:04';ok('새 세션에서 신규 분석 구간 적용')
                page.locator('#play').click();paused()
                # 파일명을 바꾼 대기곡은 목록에서 유지하고, 진단에서 후보만 표시한다.
                missing=next(i for i in ids if i!=sid);file=audio/f'{missing}_test.mp3';renamed=audio/f'{missing}_renamed.mp3';file.rename(renamed)
                page.locator('#menuBtn').click();page.locator('[data-panel=archive]').click();page.wait_for_function('(id)=>document.querySelector(`[data-song-id=${JSON.stringify(id)}]`)?.textContent.includes("누락 음원")',arg=missing)
                page.locator('#modalClose').click();row(missing).click();page.get_by_role('button',name='파일 진단',exact=True).click();page.wait_for_function('document.querySelector("#modalBody").textContent.includes("파일 누락")');assert page.get_by_role('button',name='복구 후 동기화',exact=True).is_disabled();assert renamed.exists() and not file.exists();ok('누락곡 목록 보존·후보 진단·자동 변경 금지')
                renamed.rename(file);page.get_by_role('button',name='파일 진단',exact=True).click();page.wait_for_function('document.querySelector("#modalBody").textContent.includes("파일 존재")');page.get_by_role('button',name='복구 후 동기화',exact=True).click();page.wait_for_function('(id)=>!document.querySelector(`[data-song-id=${JSON.stringify(id)}]`)?.textContent.includes("누락 음원")',arg=missing);assert missing in [x['song_id'] for x in q()['waiting']];ok('파일 복원 후 같은 ID 동기화')
                # 보관곡의 파일 누락은 수록하지 않고 파일 복구 후에만 복원 가능하다.
                page.locator('#modalClose').click()
                row_id=next(x['playlist_item_id'] for x in q()['waiting'] if x['song_id']==missing)
                assert client.delete(f'/api/playlist/songs/{row_id}').status_code==200
                file.rename(renamed);page.locator('#menuBtn').click();page.locator('[data-panel=archive]').click()
                page.wait_for_function('document.querySelector("#modalBody").textContent.includes("누락 음원")');assert page.locator('#restoreAllBtn').is_disabled()
                page.get_by_role('button',name=f'시험곡 {ids.index(missing)+1} 누락 음원 파일 진단').click();page.get_by_role('button',name='파일 진단',exact=True).click();page.wait_for_function('document.querySelector("#modalBody").textContent.includes("파일 누락")');renamed.rename(file)
                page.get_by_role('button',name='파일 진단',exact=True).click();page.wait_for_function('document.querySelector("#modalBody").textContent.includes("파일 존재")');page.get_by_role('button',name='복구 후 동기화',exact=True).click();page.wait_for_function('document.querySelector("#editMessage").textContent.includes("동기화했습니다")');assert missing not in [x['song_id'] for x in q()['waiting']];assert missing in [x['id'] for x in client.get('/api/playlist/available').json()['songs']];ok('누락 보관곡 진단·복구 후 자동 수록 금지')
                # 분석 구간이 없는 곡으로 전환하여 경고창의 분석 바로가기를 검증한다.
                page.locator('#modalClose').click();target=next(i for i in ids if i not in (sid,missing))
                target_song=client.get(f'/api/songs/{target}').json()['song'];target_song['playback_modes']['B']=[];target_song['playback_durations']['B']=0
                with dm.transaction(db) as conn:data_repository.update_analysis(conn,target_song)
                mode('B');row(target).click();current(target);assert page.locator('#duration').inner_text()=='0:12'
                with patch.object(main,'analyze_integrated',side_effect=RuntimeError('검증용 분석 실패')):
                    page.locator('#error button',has_text='분석').click();page.wait_for_function('document.querySelector("#reanalysisStatus")?.textContent.includes("분석 실패")',timeout=15000)
                assert client.get(f'/api/songs/{target}').json()['song']['playback_modes']['B']==[];assert q()['current']['song_id']==target;assert page.locator('#duration').inner_text()=='0:12';ok('경고창 분석 바로가기·재분석 실패 시 기존 데이터 및 재생 유지')
                assert not errors,errors
                page.close()
if __name__=='__main__':
    with sync_playwright() as p:
        opts={'args':['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
        browser=p.chromium.launch(**opts)
        try:
            for width,height in [(1024,768),(768,1024)]:run_case(browser,width,height)
        finally:browser.close()
