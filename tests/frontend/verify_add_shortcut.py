"""곡 추가 바로가기와 기존 메뉴의 가로·세로 동작을 검증한다. 외부 통신은 하지 않는다."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2] / 'frontend/ui_preview'


def run():
    html = (ROOT/'index.html').read_text(encoding='utf-8')
    css = (ROOT/'css/style.css').read_text(encoding='utf-8')
    player = (ROOT/'js/player.js').read_text(encoding='utf-8').split('// HTML 직접 실행은')[0]
    mock = (ROOT/'js/mock_provider.js').read_text(encoding='utf-8')
    for tag in ('<script defer src="js/mock_provider.js"></script>', '<script defer src="js/player.js"></script>'):
        html = html.replace(tag, '')
    html = html.replace('<link rel="stylesheet" href="css/style.css">', '<style>'+css+'</style>')
    with sync_playwright() as p:
        opts = {'args': ['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):
            opts['executable_path'] = os.environ['CP_CHROMIUM_PATH']
        browser = p.chromium.launch(**opts)
        for w,h in [(1024,768),(768,1024)]:
            for mode in ('mock','server'):
                # 실제 제어기 두 종류를 동일한 HTML/CSS에서 검증한다.
                fixture = ('window.view=new ChristmasPlayerPreview(new MockMusicProvider());' if mode=='mock' else
                           'window.view=new ChristmasPlayerServerView({state:()=>({current:null,waiting:[],completed:[],history:[],archive:[],requests:[]}),member:()=>null});')
                content = html.replace('</body>', '<script>'+mock+'\n'+player+'\n'+fixture+'</script></body>')
                page = browser.new_page(viewport={'width':w,'height':h})
                errors = []
                page.on('pageerror',lambda err:errors.append(str(err)))
                page.set_content(content, wait_until='domcontentloaded')
                assert page.locator('.queue-head button').evaluate_all('(nodes)=>nodes.map(n=>n.id)') == ['searchBtn','addBtn','menuBtn']
                assert page.locator('#addBtn svg path').get_attribute('d')=='M12 4v16M4 12h16'
                bounds = [page.locator('#'+id).bounding_box() for id in ('searchBtn','addBtn','menuBtn')]
                assert all(b and b['width']>0 and b['height']>0 for b in bounds)
                assert bounds[0]['x']<bounds[1]['x']<bounds[2]['x']
                assert abs(bounds[0]['width']-bounds[1]['width'])<1 and abs(bounds[2]['width']-bounds[1]['width'])<1
                assert max(b['y'] for b in bounds)-min(b['y'] for b in bounds)<1
                print(f'PASS {mode} {w}x{h} 버튼 순서·크기·정렬',flush=True)
                page.locator('#menuBtn').click()
                assert page.locator('#menu').is_visible()
                assert page.locator('#menu button').evaluate_all('(nodes)=>nodes.map(n=>n.dataset.panel)')==['archive','requests','history']
                page.locator('#addBtn').click()
                assert page.locator('#modal').is_visible() and page.locator('#modalTitle').inner_text()=='곡 추가'
                assert not page.locator('#menu').is_visible()
                assert page.locator('#addSearch').get_attribute('aria-pressed')=='true'
                page.locator('#addUrl').click()
                assert page.locator('#addUrl').get_attribute('aria-pressed')=='true'
                assert page.locator('#addQuery').get_attribute('placeholder')=='https://music.youtube.com/...'
                page.locator('#modalClose').click()
                assert not page.locator('#modal').is_visible()
                print(f'PASS {mode} {w}x{h} 바로가기·URL 탭·중복 메뉴 제거',flush=True)
                page.locator('#searchBtn').click()
                assert page.locator('#searchBtn').get_attribute('aria-expanded')=='true'
                page.locator('#clear').click()
                for panel,title in [('archive','보관곡'),('requests','신청 현황'),('history','재생 이력')]:
                    page.locator('#menuBtn').click()
                    page.locator(f'#menu [data-panel="{panel}"]').click()
                    assert page.locator('#modalTitle').inner_text()==title
                    page.locator('#modalClose').click()
                assert not errors,errors
                print(f'PASS {mode} {w}x{h} 기존 검색 및 나머지 메뉴',flush=True)
                page.close()
        browser.close()


if __name__=='__main__':
    run()
