"""실제 FastAPI 및 격리 DB의 대기열 이동, 수록 제외, 재생 설정을 검증한다.
외부 다운로드와 분석은 실행하지 않으며 브라우저 요청은 ASGI 테스트 클라이언트로 중계한다.
"""
import base64
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend import main, database_manager as dm, data_repository, playlist_manager as pm, playback_manager as playback


def run_case(browser, width, height):
    temp = ROOT / 'tests/temp'
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='cp_queue_', dir=temp) as dirname:
        root = Path(dirname)
        audio = root / 'audio'; audio.mkdir()
        covers = root / 'covers'; covers.mkdir()
        db = root / 'data/christmas.db'
        dm.initialize_database(db)
        pid = pm.get_or_create_default_playlist(db_path=db)['id']
        ids = []
        # 파일 존재 여부만 검증하는 격리용 자료이며 실제 재생은 하지 않는다.
        for i in range(1, 6):
            sid = dm.generate_id('song', db); ids.append(sid)
            filename = f'{sid}_test.mp3'
            (audio / filename).write_bytes(b'fixture for availability only')
            Image.new('RGB',(64,64),(20*i,80,50)).save(covers/f'{sid}.jpg')
            song = {'id': sid, 'title': 'Merry & Happy' if i==1 else f'시험곡 {i}', 'artist': 'TWICE' if i==1 else '시험 가수',
                    'source_url': f'https://music.youtube.com/watch?v={str(i)*11}',
                    'audio': {'filename': filename, 'duration': 193, 'format': 'mp3'},
                    'analysis': {'analyzed': True, 'analyzed_at': 't', 'energy': .25, 'bpm': 120},
                    'highlight': None, 'review_status': 'pending',
                    'playback_modes': {m: [{'start': 0, 'end': 193}] for m in 'ABC'},
                    'playback_durations': {m: 193 for m in 'ABC'}}
            with dm.transaction(db) as conn:
                data_repository.insert_song(conn, song)
            pm.add_song(pid, sid, db_path=db)
        playback.sync_queue(pid, 'A', auto_order=False, db_path=db)
        with patch.multiple(main, PROJECT_DIR=root, AUDIO_DIR=audio, DB_PATH=db, active_auto_requests=set()):
            with TestClient(main.app) as client:
                calls, errors = [], []
                fail, lost = [False], [False]
                fail_settings, lost_settings = [False], [False]
                page = browser.new_page(viewport={'width': width, 'height': height})
                page.set_default_timeout(8000)
                page.on('pageerror', lambda err: errors.append(str(err)))
                def bridge(path, method, body):
                    calls.append((method, path, body))
                    if fail[0] and method == 'DELETE':
                        fail[0] = False
                        return {'status': 409, 'type': 'application/json', 'data': base64.b64encode(b'{"detail":"conflict"}').decode()}
                    if fail_settings[0] and method == 'PATCH' and path == '/api/playback/settings':
                        fail_settings[0] = False
                        return {'status': 409, 'type': 'application/json', 'data': base64.b64encode(b'{"detail":"settings conflict"}').decode()}
                    result = client.request(method, path, content=body, headers={'Content-Type': 'application/json'})
                    if lost_settings[0] and method == 'PATCH' and path == '/api/playback/settings' and result.status_code == 200:
                        lost_settings[0] = False
                        return {'status': 503, 'type': 'application/json', 'data': base64.b64encode(b'{"detail":"settings response lost"}').decode()}
                    if lost[0] and method == 'DELETE' and result.status_code == 200:
                        lost[0] = False
                        return {'status': 503, 'type': 'application/json', 'data': base64.b64encode(b'{"detail":"response lost"}').decode()}
                    return {'status': result.status_code, 'type': result.headers.get('content-type', 'application/octet-stream'), 'data': base64.b64encode(result.content).decode()}
                page.expose_function('cpFetch', bridge)
                ui = ROOT / 'frontend/ui_preview'
                html = (ui/'index.html').read_text(encoding='utf-8')
                css = (ui/'css/style.css').read_text(encoding='utf-8')
                api = (ui/'js/api_provider.js').read_text(encoding='utf-8')
                player = (ui/'js/player.js').read_text(encoding='utf-8')
                player = player.replace('import("/player/js/api_provider.js")', 'import(URL.createObjectURL(new Blob(['+json.dumps(api)+'],{type:"text/javascript"})))')
                script = "<script>window.fetch=async(path,opts={})=>{if(window.delaySnapshot&&path==='/api/playback/snapshot'){window.delaySnapshot=false;await new Promise(r=>setTimeout(r,250))}if(path==='/api/playback/settings'&&opts.method==='PATCH')await new Promise(r=>setTimeout(r,120));const r=await cpFetch(path,opts.method||'GET',opts.body||null);return new Response(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)),{status:r.status,headers:{'Content-Type':r.type}})};</script>"
                html = html.replace('<link rel="stylesheet" href="css/style.css">', '<style>'+css+'</style>').replace('<script defer src="js/mock_provider.js"></script>', '').replace('<script defer src="js/player.js"></script>', '').replace('</body>', script+'<script>'+player+'</script></body>')
                page.set_content(html, wait_until='domcontentloaded')
                page.wait_for_function("document.querySelector('#settingsPanel div > span:last-child').textContent==='연결됨'")
                label = f'{width}x{height}'
                def queue(): return client.get('/api/playback/snapshot').json()['queue']
                def settings(): return client.get('/api/playback/settings').json()
                def writes(): return [c for c in calls if c[0] in ('POST','PATCH','DELETE')]
                def wait_count(n): page.wait_for_function(f"document.querySelectorAll('#tracks .track').length==={n}")
                def wait_settings(): page.wait_for_function("document.querySelector('#screen').dataset.settingsPending==='false'")
                def wait_mode(mode):
                    page.wait_for_function(f"document.querySelector('[data-mode={mode}]').getAttribute('aria-pressed')==='true'")
                    wait_settings()
                def swipe(sid, direction, fraction=.46):
                    row=page.locator(f'#tracks [data-song-id="{sid}"]'); row.scroll_into_view_if_needed()
                    b=row.bounding_box(); x=b['x']+b['width']*.5; y=b['y']+b['height']*.5
                    page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+direction*b['width']*fraction,y,steps=10);page.mouse.up()
                def drag(src,dst):
                    a=page.locator(f'#tracks [data-song-id="{src}"] .grip');b=page.locator(f'#tracks [data-song-id="{dst}"]')
                    a.scroll_into_view_if_needed();start=a.bounding_box();end=b.bounding_box()
                    page.mouse.move(start['x']+start['width']/2,start['y']+start['height']/2);page.mouse.down();page.mouse.move(end['x']+end['width']/2,end['y']+end['height']/2,steps=12);page.mouse.up()
                def open_archive():
                    page.locator('#menuBtn').click();page.locator('#menu [data-panel="archive"]').click()
                    page.wait_for_function("!document.querySelector('#modalBody').textContent.includes('목록 조회 중')")
                assert not settings()['managed'] and not writes()
                page.locator('#searchBtn').click()
                for key in ('TWICE Merry & Happy','Happy TWICE','merry twice','ＴＷＩＣＥ Merry'):
                    page.locator('#filter').fill(key); wait_count(1)
                    assert page.locator('#tracks .track-title').inner_text()=='Merry & Happy'
                page.locator('#filter').fill('TWICE impossible');wait_count(0)
                page.locator('#filter').fill('X');page.locator('#filter').press('Backspace');wait_count(5)
                assert page.locator('#searchBtn').get_attribute('aria-expanded')=='true'
                assert page.locator('#filter').evaluate('(e)=>document.activeElement===e')
                page.locator('#filter').press_sequentially('TWICE');wait_count(1)
                assert page.locator('#tracks .track-title').inner_text()=='Merry & Happy'
                print(f'PASS {label} 공란 검색창 및 포커스 유지',flush=True)
                page.locator('#clear').click();wait_count(5)
                assert page.locator('#searchBtn').get_attribute('aria-expanded')=='false'
                assert page.locator('#tracks .track[data-current-state=preview]').count()==1
                assert page.locator('#tracks .track[data-current-state=preview] .current-track-label').inner_text().strip()=='· 재생 대기'
                assert page.locator('#tracks .track[data-current-state=preview] .grip').is_enabled()
                assert page.locator('#tracks [aria-current=true]').count()==0
                print(f'PASS {label} 재생 전 첫 대기곡 강조 및 대기열 편집 유지',flush=True)
                print(f'PASS {label} 복합·역순·대소문자·전각 검색 및 읽기 전용 초기화',flush=True)
                swipe(ids[2],1,.08);wait_count(5);assert not writes()
                swipe(ids[2],1);wait_count(4)
                swipe(ids[3],-1);wait_count(3)
                assert not settings()['managed'] and len([c for c in writes() if c[0]=='DELETE'])==2
                assert set(pm.get_playlist(pid, db_path=db)['song_ids'])==set(ids)-{ids[2],ids[3]}
                assert all((audio/f'{sid}_test.mp3').exists() for sid in ids)
                print(f'PASS {label} 좌우 스와이프·짧은 제스처 취소·파일 보존·관리 비활성 상태',flush=True)
                open_archive();assert page.locator('#modalBody .result-row').count()==2
                page.locator('#restoreAllBtn').click();page.wait_for_function("document.querySelector('#restoreAllBtn').disabled && document.querySelector('#modalBody').textContent.includes('보관곡이 없습니다.')")
                wait_count(5);page.locator('#modalClose').click();assert not settings()['managed']
                print(f'PASS {label} 제거 후 전체 복원 및 중복 수록 방지',flush=True)
                # 첫 이동에서 관리 제어를 명시적으로 활성화하고 최신 순서와 대상 식별자를 검증한다.
                before=queue()['waiting'];first=before[0]
                page.locator(f'#tracks [data-song-id="{first["song_id"]}"] .grip').press('ArrowDown')
                page.wait_for_function("document.querySelector('#tracks .track:nth-child(1)') || document.querySelector('#tracks .track')")
                page.wait_for_function("document.querySelector('#error').textContent.includes('관리 활성화로') || document.querySelectorAll('#tracks .track')[1].dataset.songId==="+json.dumps(first['song_id']))
                assert settings()['managed'] and queue()['current'] is None
                assert any(c[0]=='PATCH' and c[1]=='/api/playback/settings' and json.loads(c[2])=={'expected_revision':0} for c in writes())
                print(f'PASS {label} 첫 이동에서만 관리 활성화 및 대상 재검증',flush=True)
                page.locator('[data-mode=C]').click();wait_mode('C');assert settings()['managed']
                assert page.locator('#cfStatus').inner_text()=='크로스페이드 · OFF' and page.locator('#auto').is_disabled() and page.locator('#fade').is_disabled()
                assert queue()['current'] is None
                for mode,label_text in [('all','전체 반복'),('one','한 곡 반복'),('none','반복 없음')]:
                    page.locator('#repeat').click();page.wait_for_function(f"document.querySelector('#repeat').getAttribute('aria-label')==={json.dumps(label_text)}")
                    wait_settings();assert settings()['settings']['repeat_mode']==mode
                page.locator('#shuffle').click();page.wait_for_function("document.querySelector('#shuffle').getAttribute('aria-pressed')==='true'")
                wait_settings();assert settings()['settings']['shuffle_enabled']
                page.locator('#shuffle').click();page.wait_for_function("document.querySelector('#shuffle').getAttribute('aria-pressed')==='false'")
                wait_settings();assert not settings()['settings']['shuffle_enabled']
                print(f'PASS {label} 원곡 반복 3단계·셔플·크로스페이드',flush=True)
                # 목록 조회 중에도 설정 입력이 유실되거나 BUSY 오류를 발생시키지 않는다.
                n=len(writes())
                immediate=page.evaluate("""()=>{
                    window.delaySnapshot=true;
                    document.querySelector('#menuBtn').click();
                    document.querySelector('#menu [data-panel=requests]').click();
                    document.querySelector('#modalClose').click();
                    for(let i=0;i<3;i++)document.querySelector('#repeat').click();
                    return document.querySelector('#screen').dataset.settingsPending;
                }""")
                assert immediate=='true';wait_settings()
                assert settings()['settings']['repeat_mode']=='none' and len(writes())==n+3
                assert page.locator('#error').is_hidden()
                print(f'PASS {label} 목록 조회 중 설정 입력 보존 및 순차 저장',flush=True)
                # 응답이 지연되어도 설정 조작은 모두 순서대로 전달한다.
                n=len(writes())
                immediate=page.evaluate('''()=>{
                    const click=id=>document.getElementById(id).click();
                    for(let i=0;i<5;i++)click('repeat');
                    for(let i=0;i<3;i++)click('shuffle');
                    for(const m of ['B','A','C'])document.querySelector(`[data-mode=${m}]`).click();
                    return {repeat:document.querySelector('#repeat').getAttribute('aria-label'),shuffle:document.querySelector('#shuffle').getAttribute('aria-pressed'),mode:document.querySelector('[data-mode=C]').getAttribute('aria-pressed'),pending:document.querySelector('#screen').dataset.settingsPending};
                }''')
                assert immediate=={'repeat':'한 곡 반복','shuffle':'true','mode':'true','pending':'true'},immediate
                wait_settings()
                changes=[json.loads(c[2]) for c in writes()[n:] if c[1]=='/api/playback/settings']
                assert len(changes)==11,changes
                assert [x['repeat_mode'] for x in changes[:5]]==['all','one','none','all','one']
                assert [x['shuffle_enabled'] for x in changes[5:8]]==[True,False,True]
                assert [x['selected_mode'] for x in changes[8:]]==['B','A','C']
                assert all(b['expected_revision']>=a['expected_revision'] for a,b in zip(changes,changes[1:]))
                assert settings()['settings']=={'selected_mode':'C','repeat_mode':'one','shuffle_enabled':True}
                assert page.locator('#error').is_hidden()
                print(f'PASS {label} 11회 연속 설정 즉시 표시·모든 입력 순차 저장·경고 없음',flush=True)
                fail_settings[0]=True;n=len(writes());page.evaluate("()=>{document.querySelector('#repeat').click();document.querySelector('#repeat').click()}")
                wait_settings();assert len(writes())==n+1 and settings()['settings']['repeat_mode']=='one'
                assert page.locator('#repeat').get_attribute('aria-label')=='한 곡 반복'
                assert page.locator('#error').inner_text()=='settings conflict'
                print(f'PASS {label} 실제 설정 충돌 시 대기 입력 폐기·확정 상태 복구',flush=True)
                page.locator('#repeat').click();wait_settings();page.locator('#shuffle').click();wait_settings()
                selected=page.locator('#tracks .track[data-current-state=preview]').get_attribute('data-song-id')
                selected_title=page.locator('#songTitle').inner_text()
                before=queue()['waiting'];src,dst=before[0],before[2]
                drag(src['song_id'],dst['song_id'])
                try: page.wait_for_function(f"document.querySelectorAll('#tracks .track')[2].dataset.songId==='{src['song_id']}'")
                except Exception:
                    print('DRAG DEBUG',label,src['song_id'],dst['song_id'],[(r['song_id'],r['position']) for r in queue()['waiting']],page.locator('#error').inner_text(),writes()[-4:],flush=True)
                    raise
                after=queue()['waiting'];assert after[2]['song_id']==src['song_id'] and after[2]['is_locked']
                move=next(c for c in reversed(writes()) if '/position' in c[1]);body=json.loads(move[2]);assert body['created_at']==src['created_at'] and body['expected_revision']>=1
                page.locator(f'#tracks [data-song-id="{src["song_id"]}"] .grip').press('ArrowUp');page.wait_for_function(f"document.querySelectorAll('#tracks .track')[1].dataset.songId==='{src['song_id']}'")
                assert queue()['waiting'][1]['song_id']==src['song_id']
                print(f'PASS {label} 드래그·키보드 이동·수동 고정·식별자 및 revision',flush=True)
                assert page.locator('#songTitle').inner_text()==selected_title
                assert page.locator('#tracks .track[data-current-state=preview]').get_attribute('data-song-id')==selected
                print(f'PASS {label} 순서 변경 이후 선택곡 ID·제목 유지',flush=True)
                # 선택곡 자체를 다른 위치에 이동해도 선택 상태가 유지되어야 한다.
                before=queue()['waiting'];ids_before=[t['song_id'] for t in before]
                source_index=ids_before.index(selected);dest_index=source_index+1 if source_index<len(before)-1 else source_index-1
                src=page.locator(f'#tracks [data-song-id="{selected}"] .grip')
                dst=page.locator(f'#tracks [data-song-id="{ids_before[dest_index]}"]')
                src.scroll_into_view_if_needed();dst.scroll_into_view_if_needed()
                start=src.bounding_box();end=dst.bounding_box();list_box=page.locator('#tracks').bounding_box()
                x=start['x']+start['width']/2;y=start['y']+start['height']/2
                # 목록 왼쪽 영역까지 실제 포인터를 옮긴다.
                outside=max(1,list_box['x']-65);end_y=end['y']+end['height']/2
                n=len(writes());page.mouse.move(x,y);page.mouse.down();page.mouse.move(outside,end_y,steps=8)
                page.wait_for_function("document.querySelector('.queue-drag-ghost') && document.querySelector('.queue-drag-insertion')")
                assert page.locator('.queue-drag-ghost .track-title').inner_text()==selected_title
                assert page.locator('.queue-drag-ghost canvas.server-cover-image').count()==1
                assert page.locator('.queue-drag-ghost').bounding_box()['x']<list_box['x']
                assert page.locator('.queue-drag-insertion').is_visible()
                assert page.locator('#tracks .track-wrap').evaluate_all("rows=>rows.some(r=>r.style.transform.includes('translateY'))")
                assert len(writes())==n and [t['song_id'] for t in queue()['waiting']]==ids_before
                page.mouse.up()
                expected=ids_before.copy();expected.insert(dest_index,expected.pop(source_index))
                page.wait_for_function("ids=>Array.from(document.querySelectorAll('#tracks .track[data-playback-id]'),x=>x.dataset.songId).join(',')===ids.join(',')",arg=expected)
                assert [t['song_id'] for t in queue()['waiting']]==expected
                assert len(writes())==n+1 and '/position' in writes()[-1][1]
                assert page.locator('#songTitle').inner_text()==selected_title
                assert page.locator('#tracks .track[data-current-state=preview]').get_attribute('data-song-id')==selected
                assert page.locator('.queue-drag-ghost').count()==0 and page.locator('.queue-drag-insertion').count()==0
                assert queue()['current'] is None and not playback.get_history(pid,db_path=db)
                print(f'PASS {label} 선택곡 직접 이동·목록 밖 드롭·부동 행·삽입 공간·단일 저장',flush=True)
                # Escape 취소 및 단순 클릭에는 이동 API가 호출되지 않는다.
                src.scroll_into_view_if_needed();start=src.bounding_box();x=start['x']+start['width']/2;y=start['y']+start['height']/2
                n=len(writes());page.mouse.move(x,y);page.mouse.down();page.mouse.move(outside,y-20,steps=4)
                page.wait_for_selector('.queue-drag-ghost');page.keyboard.press('Escape');page.mouse.up()
                assert page.locator('.queue-drag-ghost').count()==0 and page.locator('.queue-drag-insertion').count()==0
                assert len(writes())==n and [t['song_id'] for t in queue()['waiting']]==expected
                src.click();assert len(writes())==n and page.locator('.queue-drag-ghost').count()==0
                print(f'PASS {label} Escape 취소·그립 단순 클릭·시각 효과 정리',flush=True)
                page.locator('[data-mode=B]').click();wait_mode('B');assert page.locator('#cfStatus').inner_text()=='크로스페이드 · ON'
                page.locator('[data-mode=A]').click();wait_mode('A');assert page.locator('#auto').get_attribute('aria-checked')=='true'
                # 이 테스트는 실제 음원이 아닌 가용성 전용 파일을 사용한다. 재생 제어는 별도 실제 MP3 테스트에서 확인한다.
                assert queue()['current'] is None and not playback.get_history(pid,db_path=db)
                assert page.locator('#elapsed').inner_text()=='0:00'
                print(f'PASS {label} A/B 모드·실제 재생 전 이력 및 현재곡 생성 차단',flush=True)
                fail[0]=True;swipe(ids[4],1);page.wait_for_function("document.querySelector('#error').textContent==='conflict'")
                wait_count(5);page.wait_for_function(f"!document.querySelector('[data-song-id={ids[4]}]').classList.contains('swiping')")
                assert ids[4] in pm.get_playlist(pid,db_path=db)['song_ids']
                print(f'PASS {label} 삭제 충돌 시 기존 행 복구 및 수록 유지',flush=True)
                lost[0]=True;swipe(ids[4],-1);wait_count(4)
                assert ids[4] not in pm.get_playlist(pid,db_path=db)['song_ids']
                n=len(writes());swipe(ids[3],1);page.wait_for_timeout(350);assert len(writes())==n
                assert not errors,errors
                print(f'PASS {label} 삭제 성공 응답 유실 시 재조회 및 추가 변경 차단',flush=True)
                # 격리 DB에서만 실제 현재곡을 설정하고 새 페이지에서 표시를 검증한다.
                first=queue()['waiting'][0];rev=settings()['state_revision']
                response=client.post('/api/playback/select',json={'expected_revision':rev,'playback_id':None,'created_at':None,'song_id':first['song_id'],'target_playback_id':first['playback_id'],'target_created_at':first['created_at']})
                assert response.status_code==200,response.text
                current=queue()['current'];assert current and current['song_id']==first['song_id']
                count_before=len(writes())
                page.close();page=browser.new_page(viewport={'width':width,'height':height});page.set_default_timeout(8000);page.on('pageerror',lambda err: errors.append(str(err)));page.expose_function('cpFetch',bridge)
                page.set_content(html,wait_until='domcontentloaded')
                page.wait_for_function("document.querySelector('#settingsPanel div > span:last-child').textContent==='연결됨'")
                current_row=page.locator('#tracks .track[data-current-state=current]')
                assert current_row.count()==1 and current_row.get_attribute('data-song-id')==first['song_id']
                assert page.locator(f'#tracks [data-song-id="{first["song_id"]}"]').count()==1
                assert current_row.locator('.grip').is_disabled() and current_row.locator('.track-select').get_attribute('aria-current')=='true'
                assert current_row.locator('.current-track-label').inner_text().strip()=='· 현재곡'
                assert page.locator('#tracks .track[data-current-state=preview]').count()==0
                assert page.locator('#elapsed').inner_text()=='0:00' and len(writes())==count_before
                print(f'PASS {label} 실제 현재곡 단일 표시·편집 차단·가짜 재생 없음',flush=True)
                current_before=queue()['current'];history_before=playback.get_history(pid,db_path=db)
                title_before=page.locator('#songTitle').inner_text()
                waiting=queue()['waiting'];source=waiting[0];target=waiting[1]
                page.locator(f'#tracks [data-song-id="{source["song_id"]}"] .grip').press('ArrowDown')
                page.wait_for_function("sid=>document.querySelectorAll('#tracks .track[data-playback-id]')[1].dataset.songId===sid",arg=source['song_id'])
                assert queue()['current']==current_before and playback.get_history(pid,db_path=db)==history_before
                assert page.locator('#songTitle').inner_text()==title_before and page.locator('#elapsed').inner_text()=='0:00'
                print(f'PASS {label} 실제 현재곡이 있는 상태의 대기열 이동·현재곡 및 이력 불변',flush=True)
                lost_settings[0]=True;n=len(writes());page.evaluate("()=>{document.querySelector('[data-mode=B]').click();document.querySelector('[data-mode=C]').click()}")
                wait_settings();assert len(writes())==n+1 and settings()['settings']['selected_mode']=='B'
                assert page.locator('[data-mode=B]').get_attribute('aria-pressed')=='true'
                assert not page.locator('#error').is_hidden()
                print(f'PASS {label} 설정 성공 응답 유실 시 후속 전송 차단',flush=True)
                assert not errors,errors
                page.close()

def run():
    with sync_playwright() as p:
        opts = {'args': ['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):
            opts['executable_path'] = os.environ['CP_CHROMIUM_PATH']
        browser = p.chromium.launch(**opts)
        try:
            for width,height in [(1024,768),(768,1024)]:
                run_case(browser,width,height)
        finally:
            browser.close()


if __name__ == '__main__':
    run()
