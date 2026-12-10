"""실제 화면 제어기의 커버 보존을 검증한다. 외부 통신은 모의 응답이다."""
import base64
import io
import json
import os
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2] / 'frontend/ui_preview'

def run():
    html = (ROOT/'index.html').read_text(encoding='utf-8')
    css = (ROOT/'css/style.css').read_text(encoding='utf-8')
    player = (ROOT/'js/player.js').read_text(encoding='utf-8').split('// HTML 직접 실행은')[0]
    for tag in ('<script defer src="js/mock_provider.js"></script>', '<script defer src="js/player.js"></script>'):
        html = html.replace(tag, '')
    html = html.replace('<link rel="stylesheet" href="css/style.css">', '<style>'+css+'</style>')
    jpg=io.BytesIO(); Image.new('RGB',(64,64),'#146040').save(jpg,format='JPEG')
    fixture = r'''
const track=(n,title)=>({song_id:`song_000${n}`,playback_id:n,playlist_item_id:n,created_at:'t',title,artist:'가수',cover_url:`/api/songs/song_000${n}/cover`,playback_mode:'A',duration:193,playback_durations:{A:190,C:193}});
const a=track(1,'첫 곡'),b=track(2,'둘째 곡'),c=track(3,'신규 곡'),d=track(4,'지연 응답 곡');
const state={current:null,waiting:[a,b],completed:[],history:[],archive:[],requests:[],settings:{selected_mode:'A',repeat_mode:'none',shuffle_enabled:false},unavailable_song_ids:[]};
const calls={},ready=new Set([a.cover_url,b.cover_url,d.cover_url]);
window.fetch=async(url)=>{calls[url]=(calls[url]||0)+1;await new Promise(resolve=>setTimeout(resolve,url===d.cover_url?500:100));return ready.has(url)?new Response(Uint8Array.from(atob(JPEG),x=>x.charCodeAt(0)),{headers:{'content-type':'image/jpeg'}}):new Response('<svg/>',{headers:{'content-type':'image/svg+xml'}})};
const view=new ChristmasPlayerServerView({state:()=>({...state,waiting:[]}),member:()=>null});view.provider={state:()=>state,member:()=>null};view.applyServerState(state);window.test={view,state,a,b,c,d,calls,ready};
'''
    html=html.replace('</body>','<script>const JPEG='+json.dumps(base64.b64encode(jpg.getvalue()).decode())+';\n'+player+'\n'+fixture+'</script></body>')
    with sync_playwright() as p:
        opts={'args':['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):opts['executable_path']=os.environ['CP_CHROMIUM_PATH']
        browser=p.chromium.launch(**opts)
        for w,h in [(1024,768),(768,1024)]:
            page=browser.new_page(viewport={'width':w,'height':h});errors=[]
            page.on('pageerror',lambda err:errors.append(str(err)))
            page.set_content(html,wait_until='domcontentloaded')
            page.wait_for_timeout(400)
            assert not errors, errors
            page.wait_for_function("document.querySelectorAll('.server-cover-image').length===3",timeout=8000)
            page.evaluate('''()=>{window.initialMain=document.querySelector('#cover .server-cover-image');window.initialRows=[...document.querySelectorAll('#tracks .track-wrap')];window.initialImages=initialRows.map(r=>r.querySelector('img'));window.initialCalls=JSON.stringify(test.calls)}''')
            assert page.evaluate('''()=>{for(let i=0;i<5;i++)test.view.applyServerState(test.state);return initialMain===document.querySelector('#cover .server-cover-image')&&initialRows.every((r,i)=>r===document.querySelectorAll('#tracks .track-wrap')[i]&&initialImages[i]===r.querySelector('img'))&&initialCalls===JSON.stringify(test.calls)}''')
            print(f'PASS {w}x{h} 상태 갱신 5회 후 기존 커버 DOM 및 요청 수 유지',flush=True)
            assert page.evaluate('''()=>{test.state.waiting=[test.a,test.c,test.b];test.view.applyServerState(test.state);return initialMain===document.querySelector('#cover .server-cover-image')&&initialRows[0]===document.querySelectorAll('#tracks .track-wrap')[0]&&initialRows[1]===document.querySelectorAll('#tracks .track-wrap')[2]&&initialRows.every((r,i)=>r.querySelector('img')===initialImages[i])}''')
            page.wait_for_timeout(250)
            assert page.locator('[data-song-id="song_0003"] img').count()==0
            page.evaluate('test.ready.add(test.c.cover_url)')
            page.locator('[data-song-id="song_0003"] img').wait_for(timeout=7000)
            assert page.evaluate('''()=>initialMain===document.querySelector('#cover .server-cover-image')&&initialRows.every((r,i)=>r.querySelector('img')===initialImages[i])&&test.calls[test.c.cover_url]===2&&test.calls[test.a.cover_url]===2&&test.calls[test.b.cover_url]===1''')
            print(f'PASS {w}x{h} 신규곡 삽입 및 지연 커버만 재조회',flush=True)
            assert page.evaluate('''()=>{test.state.current=test.d;test.view.applyServerState(test.state);const cleared=!document.querySelector('#cover .server-cover-image');test.state.current=test.b;test.view.applyServerState(test.state);return cleared}''')
            page.locator('#cover .server-cover-image').wait_for();page.wait_for_timeout(650)
            assert page.locator('#cover .server-cover-image').count()==1 and page.locator('#songTitle').inner_text()=='둘째 곡'
            print(f'PASS {w}x{h} 곡 변경 시 이전 비동기 이미지 폐기',flush=True)
            page.evaluate('''()=>{document.querySelector('#filter').value='신규';test.view.renderQueue()}''')
            assert page.locator('#tracks .track').count()==1 and page.locator('#tracks .track-title').inner_text()=='신규 곡'
            assert page.locator('#elapsed').inner_text()=='0:00' and not errors,errors
            print(f'PASS {w}x{h} 기존 내부 검색 및 미재생 상태 유지',flush=True)
            page.close()
        browser.close()

if __name__=='__main__':run()
