"""경고창 표시·종료·연속 경고를 실제 Chromium에서 검증한다."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def run(browser, width, height):
    page = browser.new_page(viewport={'width': width, 'height': height})
    try:
        source = (ROOT / 'frontend/ui_preview/js/player.js').read_text(encoding='utf-8')
        # 실제 재생 서버를 시작하지 않고 기존 공통 경고 함수만 호출한다.
        source = source.split('// HTML 직접 실행은 기존 모의 디자인 검증용', 1)[0]
        page.set_content('<style>[hidden]{display:none!important}#error{position:absolute;right:5%;bottom:18%;background:#762f3c;color:white}</style><div id="error" hidden role="alert"></div>')
        page.add_script_tag(content=source+'\nwindow.warningView=Object.create(ChristmasPlayerPreview.prototype);')
        page.evaluate('warningView.error("첫 경고")')
        assert not page.locator('#error').is_hidden()
        assert page.evaluate('document.querySelector("#error").getAnimations()[0].effect.getKeyframes()[0].transform') == 'translateY(14px)'
        page.wait_for_timeout(250)
        assert float(page.locator('#error').evaluate('e=>getComputedStyle(e).opacity')) == 1
        print(f'PASS {width}x{height} 경고 진입 슬라이드 및 정상 표시')
        page.wait_for_function('Number(warningView.warningAnimation?.effect.getKeyframes()[1].opacity) === 0', timeout=4500)
        assert not page.locator('#error').is_hidden()
        page.evaluate('warningView.error("갱신된 경고")')
        page.wait_for_timeout(300)
        assert page.locator('#error').inner_text()=='갱신된 경고' and not page.locator('#error').is_hidden()
        assert float(page.locator('#error').evaluate('e=>getComputedStyle(e).opacity')) == 1
        print(f'PASS {width}x{height} 닫히는 중 새 경고 유지')
        page.wait_for_function('document.querySelector("#error").hidden', timeout=4500)
        print(f'PASS {width}x{height} 종료 애니메이션 후 숨김')
        page.emulate_media(reduced_motion='reduce')
        page.evaluate('warningView.error("모션 감소")')
        assert page.evaluate('document.querySelector("#error").getAnimations().length')==0
        assert not page.locator('#error').is_hidden()
        print(f'PASS {width}x{height} 모션 감소 설정 존중')
    finally:
        page.close()


if __name__=='__main__':
    with sync_playwright() as p:
        options={'args':['--no-sandbox']}
        if os.environ.get('CP_CHROMIUM_PATH'):
            options['executable_path']=os.environ['CP_CHROMIUM_PATH']
        browser=p.chromium.launch(**options)
        try:
            for width,height in ((1024,768),(768,1024)):
                run(browser,width,height)
        finally:
            browser.close()
