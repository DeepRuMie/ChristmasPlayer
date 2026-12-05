# ============================================================
# 파일명 : notube_page_probe.py
# 기능   : noTube 실제 페이지의 입력란 및 버튼 구조 확인
# ============================================================

import json
from pathlib import Path
from tempfile import mkdtemp
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

PROJECT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_DIR / "logs" / "notube_page_probe"
SITE_URL = "https://notube.net/"


def inspect_controls(page):
    # 숨겨진 입력값이나 쿠키 등은 수집하지 않고 표시되는 조작 요소만 확인
    controls = []
    for frame in page.frames:
        elements = frame.locator(
            'input:not([type="hidden"]), textarea, select, button, [role="button"]'
        )
        for element in elements.all():
            if not element.is_visible():
                continue
            info = element.evaluate('''el => ({
                tag: el.tagName.toLowerCase(),
                id: el.id || "",
                name: el.getAttribute("name") || "",
                type: el.getAttribute("type") || "",
                placeholder: el.getAttribute("placeholder") || "",
                label: el.getAttribute("aria-label") || "",
                text: (el.tagName === "INPUT" ?
                    (["button", "submit", "reset"].includes(el.type) ? el.value : "") :
                    (el.innerText || "")).trim().slice(0, 500),
                disabled: el.disabled === true,
                options: el.tagName === "SELECT" ? Array.from(el.options).map(o => ({
                    text: o.text.trim(), value: o.value, selected: o.selected
                })) : []
            })''')
            info['frame_url'] = frame.url.split('?')[0].split('#')[0]
            controls.append(info)
    return controls


def main():
    # 실행마다 별도 폴더를 사용하여 이전 결과를 덮어쓰지 않음
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix="run_", dir=OUTPUT_DIR))
    report = {"requested_url": SITE_URL, "status": "failed", "controls": []}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(locale="ko-KR")
                response = page.goto(SITE_URL, wait_until="domcontentloaded", timeout=45000)
                report['http_status'] = response.status if response else None
                # 동적 입력란이 나타날 때까지 확인하되 미표시 상태도 보고서에 남김
                try:
                    page.locator('input[type="url"]:visible, input[type="text"]:visible, input[placeholder]:visible').first.wait_for(timeout=15000)
                except PlaywrightTimeoutError:
                    report['input_wait_timeout'] = True
                report['final_url'] = page.url
                report['title'] = page.title()
                report['controls'] = inspect_controls(page)
                report['status'] = 'inspected'
                page.screenshot(path=str(run_dir / 'page.png'), timeout=15000)
            finally:
                browser.close()
    except Exception as error:
        report['status'] = 'failed'
        report['error'] = str(error)
    # 변환 요청이나 다운로드를 실행하지 않고 페이지 조사 결과만 저장
    result_path = run_dir / 'page_elements.json'
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('접속 상태:', report['status'])
    print('HTTP 상태:', report.get('http_status'))
    print('최종 주소:', report.get('final_url'))
    print('페이지 제목:', report.get('title'))
    print('발견한 조작 요소:', len(report['controls']))
    if 'error' in report:
        print('오류:', report['error'])
    print('결과 파일:', result_path)
    return 0 if report['status'] == 'inspected' else 1


if __name__ == '__main__':
    raise SystemExit(main())
