"""실제 FastAPI 및 격리 DB의 보관곡, 신청 현황, 재생 이력을 검증한다.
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend import main, database_manager as dm, data_repository, playlist_manager as pm, playback_manager as playback


def run_case(browser, width, height):
    temp = ROOT / 'tests/temp'
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='cp_library_', dir=temp) as dirname:
        root = Path(dirname)
        audio = root / 'audio'; audio.mkdir()
        db = root / 'data/christmas.db'
        dm.initialize_database(db)
        pid = pm.get_or_create_default_playlist(db_path=db)['id']
        ids = []
        # 파일 존재 여부만 검증하는 격리용 자료이며 실제 재생은 하지 않는다.
        for i in range(1, 6):
            sid = dm.generate_id('song', db); ids.append(sid)
            filename = f'{sid}_test.mp3'
            (audio / filename).write_bytes(b'fixture for availability only')
            song = {'id': sid, 'title': f'시험곡 {i}', 'artist': '시험 가수',
                    'source_url': f'https://music.youtube.com/watch?v={str(i)*11}',
                    'audio': {'filename': filename, 'duration': 193, 'format': 'mp3'},
                    'analysis': {'analyzed': True, 'analyzed_at': 't', 'energy': .25, 'bpm': 120},
                    'highlight': None, 'review_status': 'pending',
                    'playback_modes': {m: [{'start': 0, 'end': 193}] for m in 'ABC'},
                    'playback_durations': {m: 193 for m in 'ABC'}}
            with dm.transaction(db) as conn:
                data_repository.insert_song(conn, song)
            if i <= 2:
                pm.add_song(pid, sid, db_path=db)
        playback.sync_queue(pid, 'A', auto_order=False, db_path=db)
        for expected, status in [(ids[0], 'PLAYED'), (ids[1], 'SKIPPED')]:
            current = playback.start_next(pid, 'A', auto_order=False, db_path=db)['current']
            assert current['song_id'] == expected
            playback.finish_playback(pid, current['playback_id'], status, auto_order=False, db_path=db)
        member = next(row for row in pm.get_playlist(pid, db_path=db)['items'] if row['song_id'] == ids[0])
        pm.remove_song(pid, member['item_id'], db_path=db)
        playback.sync_queue(pid, 'A', auto_order=False, db_path=db)
        retried = []
        async def fail_worker(rid):
            retried.append(rid)
            with dm.transaction(db) as conn:
                conn.execute('UPDATE requests SET processing_error=? WHERE request_id=?', ('격리 테스트 실패', rid))
            main.active_auto_requests.discard(rid)
        with patch.multiple(main, PROJECT_DIR=root, AUDIO_DIR=audio, DB_PATH=db, active_auto_requests=set()), patch.object(main, 'process_auto_request', fail_worker):
            with TestClient(main.app) as client:
                r = client.post('/api/requests?auto_process=true', json={'title': '실패 신청', 'artist': '시험 가수', 'source_url': 'https://music.youtube.com/watch?v=ZZZZZZZZZZZ'})
                assert r.status_code == 201, r.text
                rid = r.json()['request']['request_id']
                retried.clear()
                calls, errors = [], []
                accepted, lost = [False], [False]
                page = browser.new_page(viewport={'width': width, 'height': height})
                page.set_default_timeout(8000)
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.on('dialog', lambda dialog: dialog.accept() if accepted[0] else dialog.dismiss())
                def bridge(path, method, body):
                    calls.append((method, path, body))
                    result = client.request(method, path, content=body, headers={'Content-Type': 'application/json'})
                    if lost[0] and method == 'POST' and path == '/api/playlist/songs' and result.status_code == 201:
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
                script = "<script>window.fetch=async(path,opts={})=>{const r=await cpFetch(path,opts.method||'GET',opts.body||null);return new Response(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)),{status:r.status,headers:{'Content-Type':r.type}})};</script>"
                html = html.replace('<link rel="stylesheet" href="css/style.css">', '<style>'+css+'</style>').replace('<script defer src="js/mock_provider.js"></script>', '').replace('<script defer src="js/player.js"></script>', '').replace('</body>', script+'<script>'+player+'</script></body>')
                page.set_content(html, wait_until='domcontentloaded')
                page.wait_for_function("document.querySelector('#settingsPanel div > span:last-child').textContent==='연결됨'")
                def open_panel(name):
                    page.locator('#menuBtn').click()
                    page.locator(f'#menu [data-panel="{name}"]').click()
                    page.wait_for_function("!document.querySelector('#modalBody').textContent.includes('목록 조회 중')")
                def close_panel():
                    page.locator('#modalClose').click()
                    page.locator('#modal').wait_for(state='hidden')
                def writes(path):
                    return [c for c in calls if c[0] == 'POST' and c[1] == path]
                label = f'{width}x{height}'
                open_panel('history')
                assert page.locator('#modalBody .track-title').all_text_contents() == ['시험곡 2', '시험곡 1']
                assert '건너뜀' in page.locator('#modalBody').inner_text() and '재생 완료' in page.locator('#modalBody').inner_text()
                assert page.locator('#modalBody .result-row').nth(0).is_enabled()  # 실제 재생 엔진 연결 후 수록곡 선택 가능
                page.locator('#modalBody .result-row').nth(1).click()
                page.wait_for_function("document.querySelector('#modalTitle').textContent==='보관곡' && !document.querySelector('#restoreAllBtn').disabled")
                assert page.locator('#modalBody .track-title').all_text_contents() == ['시험곡 1','시험곡 3','시험곡 4','시험곡 5']
                print(f'PASS {label} 실제 이력 최신순·종료 상태·보관곡 진입·수록곡 제외', flush=True)
                page.locator('#modalBody .result-row').first.evaluate('(e)=>{e.click();e.click()}')
                page.wait_for_function("!document.querySelector('#modalBody').textContent.includes('시험곡 1') && !document.querySelector('#restoreAllBtn').disabled")
                assert len(writes('/api/playlist/songs')) == 1
                assert page.locator('#tracks .track-title').all_text_contents().count('시험곡 1') == 1
                assert client.get('/api/playback/settings').json()['managed'] is False
                print(f'PASS {label} 단건 복원·중복 클릭 방지·대기열 반영·관리 모드 유지', flush=True)
                page.locator('#restoreAllBtn').click()
                page.wait_for_function("document.querySelector('#modalBody').textContent.includes('보관곡이 없습니다.') && document.querySelector('#restoreAllBtn').disabled")
                assert len(writes('/api/playlist/restore-all')) == 1
                assert len(page.locator('#tracks .track-title').all_text_contents()) == 5
                assert '3곡' in page.locator('#modalBody').inner_text()
                close_panel()
                page.wait_for_function("!document.querySelector('#restoreAllBtn')")
                print(f'PASS {label} 일괄 복원·빈 목록 비활성화·헤더 복구', flush=True)
                open_panel('requests')
                assert page.locator('#modalBody').get_by_text('격리 테스트 실패').count() == 1
                page.locator('#modalBody .retry').click()
                assert not writes('/api/requests?auto_process=true') and retried == []
                accepted[0] = True
                page.locator('#modalBody .retry').evaluate('(e)=>{e.click();e.click()}')
                page.wait_for_function("document.querySelector('#modalBody').textContent.includes('신청을 다시 접수했습니다.') && !document.querySelector('#modalBody .retry').disabled")
                assert retried == [rid] and len(writes('/api/requests?auto_process=true')) == 1
                assert client.get('/api/playback/snapshot').json()['pending_requests'][0]['request_id'] == rid
                print(f'PASS {label} 실패 메시지·권한 확인 취소·동일 신청 ID 재시도', flush=True)
                main.active_auto_requests.add(rid)
                close_panel(); open_panel('requests')
                page.wait_for_function("document.querySelector('#modalBody').textContent.includes('접수') && !document.querySelector('#modalBody .retry')")
                with dm.transaction(db) as conn:
                    conn.execute("UPDATE requests SET status='analyzing' WHERE request_id=?", (rid,))
                page.wait_for_function("document.querySelector('#modalBody .request-state')?.textContent==='분석 중'")
                with dm.transaction(db) as conn:
                    conn.execute("UPDATE requests SET status='registered',song_id=? WHERE request_id=?", (ids[0],rid))
                main.active_auto_requests.discard(rid)
                page.wait_for_function("document.querySelector('#modalBody').textContent.includes('처리 중이거나 실패한 신청이 없습니다.')")
                close_panel()
                print(f'PASS {label} 신청 상태 자동 갱신 및 완료 후 처리 목록 제외', flush=True)
                m = next(x for x in pm.get_playlist(pid, db_path=db)['items'] if x['song_id']==ids[4])
                assert client.delete(f"/api/playlist/songs/{m['item_id']}").status_code == 200
                open_panel('archive')
                lost[0] = True
                page.locator('#modalBody .result-row').click()
                page.wait_for_function("document.querySelector('#modalBody').textContent.includes('이전 변경 결과를 확정할 수 없습니다.') && document.querySelector('#restoreAllBtn').disabled")
                assert len(writes('/api/playlist/songs')) == 2
                assert ids[4] in pm.get_playlist(pid, db_path=db)['song_ids']
                assert not [c for c in calls if c[0] in ('POST','PATCH') and c[1].startswith('/api/playback/')]
                assert len(playback.get_history(pid, db_path=db)) == 2
                assert not errors, errors
                print(f'PASS {label} 응답 유실 후 재전송 차단·실제 DB 정합성·가짜 재생 없음', flush=True)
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
