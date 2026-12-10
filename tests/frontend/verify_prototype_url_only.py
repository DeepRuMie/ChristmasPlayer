"""프로토타입 URL 탭 검증. 브라우저에서 실제 UI와 공급자 연결을 검사한다."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / 'frontend/ui_preview'


def verify(browser, width, height):
    # UI 전체 소스를 불러오되 서버 자동 초기화만 제외한다. 외부 조회와 신청은 공급자 모의 객체로 검증한다.
    source = (UI / 'js/player.js').read_text(encoding='utf-8')
    marker = 'if(location.protocol==="file:")'
    assert source.count(marker) == 1
    source = source.split(marker)[0]
    html = (UI / 'index.html').read_text(encoding='utf-8')
    css = (UI / 'css/style.css').read_text(encoding='utf-8')
    html = html.replace('<link rel="stylesheet" href="css/style.css">', '<style>' + css + '</style>')
    html = html.replace('<script defer src="js/mock_provider.js"></script>', '').replace('<script defer src="js/player.js"></script>', '')
    page = browser.new_page(viewport={'width': width, 'height': height})
    errors = []
    page.on('pageerror', lambda err: errors.append(str(err)))
    page.set_content(html)
    page.add_script_tag(content=source + '''
        window.calls=[];
        const fake={initialized:true,stale:false,busy:false,
            search:async()=>{calls.push('search');throw Error('검색 금지')},
            metadata:async url=>{calls.push(['metadata',url]);return {video_id:'abcdefghijk',title:'시험곡',artist:'시험 가수',source_url:url}},
            submit:async(payload,options)=>{calls.push(['submit',payload,options]);return {state:{}}}};
        // 실제 서버용 곡 추가 함수만 사용하고 재생 상태 및 통신은 이 단위 검증에서 변경하지 않는다.
        const v=Object.create(ChristmasPlayerServerView.prototype);
        Object.assign(v,{provider:fake,panel:'add',applyServerState:()=>{},scheduleStatusRefresh:()=>{}});
        window.openTestAdd=()=>{const body=document.getElementById('modalBody');body.replaceChildren();v.openAdd(body);if(!document.getElementById('modal').open)document.getElementById('modal').showModal()};
        openTestAdd();
    ''')
    search = page.locator('#addSearch')
    assert search.is_disabled()
    assert search.get_attribute('aria-pressed') == 'false'
    assert page.locator('#addUrl').get_attribute('aria-pressed') == 'true'
    assert 'https://' in page.locator('#addQuery').get_attribute('placeholder')
    search.evaluate('(e)=>e.onclick()')
    assert page.locator('#addUrl').get_attribute('aria-pressed') == 'true'
    print(f'PASS {width}x{height} 검색 비활성·URL 기본 선택·직접 호출 차단', flush=True)
    url = 'https://music.youtube.com/watch?v=abcdefghijk'
    page.locator('#addQuery').fill(url)
    page.locator('#addQuery').press('Enter')
    page.wait_for_function('!document.querySelector("#metadata").hidden')
    assert page.locator('#metaTitle').input_value() == '시험곡'
    assert page.locator('#metaArtist').input_value() == '시험 가수'
    assert search.is_disabled()
    assert page.evaluate('calls') == [['metadata', url]]
    print(f'PASS {width}x{height} URL 조회·검색 미호출·메타데이터 표시', flush=True)
    page.locator('#metaArtist').fill('수정 가수')
    page.on('dialog', lambda dialog: dialog.accept())
    page.locator('#addConfirm').click()
    page.wait_for_function('!document.querySelector("#modal").open')
    assert page.evaluate('calls')[1] == ['submit', {'title':'시험곡','artist':'수정 가수','source_url':url}, {'rightsConfirmed':True}]
    page.evaluate('openTestAdd()')
    assert search.is_disabled() and page.locator('#addUrl').get_attribute('aria-pressed') == 'true'
    assert not errors, errors
    print(f'PASS {width}x{height} 신청 전달·재진입 URL 기본 선택', flush=True)
    page.close()


if __name__ == '__main__':
    with sync_playwright() as p:
        opts = {'args': ['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):
            opts['executable_path'] = os.environ['CP_CHROMIUM_PATH']
        browser = p.chromium.launch(**opts)
        try:
            for width, height in [(1024,768),(768,1024)]:
                verify(browser, width, height)
        finally:
            browser.close()
