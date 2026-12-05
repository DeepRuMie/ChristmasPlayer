# ============================================================
# 파일명 : notube_conversion_probe.py
# 기능   : 허가된 테스트 영상의 변환 요청 및 결과 화면 확인
# ============================================================
import argparse
import json
from pathlib import Path
from tempfile import mkdtemp
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

PROJECT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_DIR / 'logs' / 'notube_conversion_probe'
SITE_URL = 'https://notube.net/'


def inspect_controls(page):
    # 다운로드 링크를 포함한 표시 요소를 확인하며 링크 주소와 숨겨진 값은 수집하지 않음
    return page.locator('input:not([type="hidden"]), button, select, a, [role="button"]').evaluate_all('''elements => elements.filter(el => {
        const box = el.getBoundingClientRect();
        const style = getComputedStyle(el);
        return box.width > 0 && box.height > 0 && style.visibility !== 'hidden';
    }).map(el => ({
        tag: el.tagName.toLowerCase(),
        id: el.id || '',
        name: el.getAttribute('name') || '',
        type: el.getAttribute('type') || '',
        text: (el.tagName === 'INPUT' ? (el.type === 'submit' ? el.value : '') : (el.innerText || '')).trim().slice(0, 300),
        label: el.getAttribute('aria-label') || '',
        disabled: el.disabled === true
    }))''')


def main():
    parser = argparse.ArgumentParser(description='음원 변환 요청 독립 테스트')
    parser.add_argument('--url', required=True, help='본인이 소유하거나 변환 허가를 받은 테스트 영상 URL')
    parser.add_argument('--observe-seconds', type=int, default=60, choices=range(1, 181), metavar='1~180')
    parser.add_argument('--headed', action='store_true', help='브라우저 창을 표시하고 필요한 인증은 사용자가 직접 진행')
    args = parser.parse_args()
    parsed = urlsplit(args.url)
    if parsed.scheme != 'https' or not parsed.hostname:
        parser.error('HTTPS 테스트 영상 URL을 입력하십시오.')
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix='run_', dir=OUTPUT_DIR))
    report = {'status': 'failed', 'input_verified': False, 'format': None, 'submit_enabled': False, 'submitted': False, 'controls': []}
    try:
        with sync_playwright() as playwright:
            # 화면 표시 모드에서는 사용자가 사이트의 인증 절차를 직접 진행할 수 있음
            browser = playwright.chromium.launch(headless=not args.headed)
            try:
                page = browser.new_page(locale='en-US', accept_downloads=False)
                response = page.goto(SITE_URL, wait_until='domcontentloaded', timeout=45000)
                report['http_status'] = response.status if response else None
                if response is None or not response.ok:
                    raise RuntimeError('사이트의 HTTP 응답이 정상이 아닙니다.')
                field = page.locator('#keyword')
                field.wait_for(state='visible', timeout=15000)
                field.fill(args.url)
                report['input_verified'] = field.input_value() == args.url
                if not report['input_verified']:
                    raise RuntimeError('입력값 확인 실패')
                print('URL 입력: OK', flush=True)
                report['format'] = page.locator('#myDropdown').input_value()
                if report['format'] != 'mp3':
                    raise RuntimeError('MP3 기본 선택 상태가 아닙니다.')
                print('MP3 선택 확인: OK', flush=True)
                submit = page.locator('#submit-button')
                # 클릭 가능 상태를 검사하되 실제 클릭 전에는 제출하지 않음
                submit.click(trial=True, timeout=15000)
                report['submit_enabled'] = True
                print('확인 버튼 활성화: OK', flush=True)
                page.screenshot(path=str(run_dir / 'before_submit.png'), timeout=15000)
                submit.click(timeout=15000)
                report['submitted'] = True
                print('확인 버튼 클릭: OK', flush=True)
                # 변환 완료 여부를 단정하지 않고 지정된 시간 동안 결과 페이지를 관찰함
                report['browser_mode'] = 'headed' if args.headed else 'headless'
                if args.headed:
                    print('사람 인증이 요청되면 브라우저에서 직접 진행하십시오. 다운로드 버튼은 누르지 마십시오.', flush=True)
                print(f'결과 화면 관찰: {args.observe_seconds}초', flush=True)
                page.wait_for_timeout(args.observe_seconds * 1000)
                report['final_url'] = page.url.split('?')[0].split('#')[0]
                report['title'] = page.title()
                report['controls'] = inspect_controls(page)
                report['visible_text'] = page.locator('body').inner_text(timeout=15000)[:6000]
                report['open_page_count'] = len(page.context.pages)
                page.screenshot(path=str(run_dir / 'after_submit.png'), timeout=15000)
                report['status'] = 'inspected'
            finally:
                browser.close()
    except Exception as error:
        report['error'] = str(error)
    result_path = run_dir / 'conversion_result.json'
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('테스트 상태:', report['status'])
    print('최종 주소:', report.get('final_url'))
    if 'error' in report:
        print('오류:', report['error'])
    print('결과 파일:', result_path)
    return 0 if report['status'] == 'inspected' else 1


if __name__ == '__main__':
    raise SystemExit(main())
