"""실제 FastAPI와 격리 DB에서 통신 단절, 자동 재조회 및 변경 안전성을 검증한다.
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
    with tempfile.TemporaryDirectory(prefix='cp_connection_', dir=temp) as dirname:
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
                page = browser.new_page(viewport={'width': width, 'height': height})
                page.set_default_timeout(10000)
                page.on('pageerror', lambda err: errors.append(str(err)))
                lost = [False]
                def bridge(path, method, body):
                    calls.append((method, path, body))
                    result = client.request(method, path, content=body, headers={'Content-Type': 'application/json'})
                    if lost[0] and method == 'PATCH' and path == '/api/playback/settings' and result.status_code == 200:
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
                # 실제 예약 간격을 기록하고 실패 상태에서만 테스트 시간을 단축한다.
                needle = '},delay??interval);'
                assert player.count(needle) == 1
                player = player.replace(needle, '},window.cpRetryDelay(delay??interval,failures));')
                script = """<script>
                window.cpOffline=true;window.cpCorrupt=false;window.cpDelays=[];
                window.cpRetryDelay=(ms,failures)=>{window.cpDelays.push(ms);return failures?Math.min(ms,150):ms};
                window.fetch=async(path,opts={})=>{
                    if(window.cpOffline)throw new TypeError('시험 연결 단절');
                    if(window.cpCorrupt&&path==='/api/playlist/available')return new Response('{invalid',{status:200});
                    const r=await cpFetch(path,opts.method||'GET',opts.body||null);
                    return new Response(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)),{status:r.status,headers:{'Content-Type':r.type}})
                };</script>"""
                html = html.replace('<link rel="stylesheet" href="css/style.css">', '<style>'+css+'</style>').replace('<script defer src="js/mock_provider.js"></script>', '').replace('<script defer src="js/player.js"></script>', '').replace('</body>', script+'<script>'+player+'</script></body>')
                page.set_content(html, wait_until='domcontentloaded')
                label=f'{width}x{height}'
                def wait_connection(text):
                    page.wait_for_function("t=>document.querySelector('#settingsPanel div > span:last-child').textContent===t",arg=text)
                def writes(): return [c for c in calls if c[0] in ('POST','PATCH','DELETE')]
                def pending_done(): page.wait_for_function("document.querySelector('#screen').dataset.settingsPending==='false'")
                wait_connection('재연결 대기')
                assert page.locator('#tracks .track').count()==0 and not writes()
                page.wait_for_function("[3000,6000,12000,24000,30000].every(x=>window.cpDelays.includes(x))")
                assert not writes() and not calls
                print(f'PASS {label} 초기 실패·가상 데이터 없음·3회 초과 재시도 및 30초 상한',flush=True)
                page.evaluate('()=>{window.cpOffline=false;window.dispatchEvent(new Event("online"))}')
                wait_connection('연결됨')
                assert page.locator('#tracks .track').count()==5 and not writes()
                assert not client.get('/api/playback/settings').json()['managed']
                print(f'PASS {label} 새로고침 없는 초기 연결 복구·관리 모드 미활성화',flush=True)
                title=page.locator('#songTitle').inner_text()
                page.evaluate("()=>{window.cpOldRow=document.querySelector('#tracks .track');window.cpOffline=true;window.dispatchEvent(new Event('offline'))}")
                wait_connection('재연결 대기')
                assert page.locator('#songTitle').inner_text()==title and page.locator('#tracks .track').count()==5
                page.locator('[data-mode=C]').click()
                assert not writes()
                page.evaluate('()=>{window.cpOffline=false;window.dispatchEvent(new Event("online"))}')
                wait_connection('연결됨')
                assert page.evaluate("window.cpOldRow===document.querySelector('#tracks .track')")
                print(f'PASS {label} 연결 단절 중 마지막 데이터 유지·변경 차단·복구 후 기존 행 유지',flush=True)
                page.evaluate("()=>{window.cpCorrupt=true;window.dispatchEvent(new Event('online'))}")
                wait_connection('재연결 대기')
                assert page.locator('#tracks .track').count()==5 and not writes()
                page.evaluate("()=>{window.cpCorrupt=false;window.dispatchEvent(new Event('online'))}")
                wait_connection('연결됨')
                print(f'PASS {label} 부분 조회의 비정상 JSON·캐시 보존·정상 응답 복구',flush=True)
                page.locator('[data-mode=C]').click();pending_done()
                assert client.get('/api/playback/settings').json()['settings']['selected_mode']=='C'
                assert len(writes())==1
                print(f'PASS {label} 읽기 복구 후 명시적 설정 변경 허용',flush=True)
                lost[0]=True
                page.evaluate("()=>{document.querySelector('#repeat').click();document.querySelector('#repeat').click()}")
                pending_done()
                assert len(writes())==2
                assert client.get('/api/playback/settings').json()['settings']['repeat_mode']=='all'
                page.evaluate("()=>window.dispatchEvent(new Event('online'))")
                page.wait_for_timeout(400)
                wait_connection('연결됨')
                page.locator('#repeat').click()
                assert len(writes())==2
                assert client.get('/api/playback/settings').json()['settings']['repeat_mode']=='all'
                assert not playback.get_history(pid,db_path=db)
                assert not errors,errors
                print(f'PASS {label} 변경 응답 유실 후 자동 조회만 실행·재전송 금지·가짜 이력 없음',flush=True)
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
