# 파일명: download_probe.py
# 기능: 헤드리스 브라우저 입력, 클릭, 파일 저장 독립 검증
import argparse
import tempfile
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

PROJECT_DIR = Path(__file__).resolve().parent.parent
TEST_VALUE = "https://example.com/test-audio"
HTML = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><title>다운로드 테스트</title></head>
<body>
<label for="source">테스트 URL</label>
<input id="source" type="url">
<button id="download">다운로드</button>
<script>
document.getElementById('download').addEventListener('click', () => {
    const value = document.getElementById('source').value;
    // 외부 사이트에 접속하지 않고 입력값을 테스트 파일로 생성
    const blob = new Blob([value], {type: 'text/plain'});
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'original_test.txt';
    document.body.appendChild(link);
    link.click();
    link.remove();
});
</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description="브라우저 다운로드 독립 테스트")
    parser.add_argument("--delay", type=int, default=0, help="실행 전 대기 시간(초)")
    args = parser.parse_args()
    if not 0 <= args.delay <= 300:
        parser.error("대기 시간은 0~300초여야 합니다.")

    try:
        # 실행마다 별도 폴더를 생성하여 기존 파일 덮어쓰기 방지
        root = PROJECT_DIR / "logs" / "download_probe"
        root.mkdir(parents=True, exist_ok=True)
        output_dir = Path(tempfile.mkdtemp(prefix="run_", dir=root))
        output = output_dir / "song_0000_다운로드 테스트.txt"
        if args.delay:
            print(f"{args.delay}초 후 테스트 시작", flush=True)
            time.sleep(args.delay)

        print(f"시작: {datetime.now().isoformat(timespec='seconds')}", flush=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(accept_downloads=True)
                try:
                    page = context.new_page()
                    page.set_content(HTML)
                    page.locator("#source").fill(TEST_VALUE)
                    if page.locator("#source").input_value() != TEST_VALUE:
                        raise RuntimeError("입력값 불일치")
                    print("URL 입력: OK", flush=True)
                    # 다운로드 시작 전 이벤트 대기 등록
                    with page.expect_download(timeout=30000) as info:
                        page.get_by_role("button", name="다운로드").click()
                    download = info.value
                    print("버튼 클릭 및 다운로드 감지: OK", flush=True)
                    print(f"브라우저 제안 파일명: {download.suggested_filename}", flush=True)
                    download.save_as(output)
                finally:
                    context.close()
            finally:
                browser.close()

        # 브라우저 종료 이후에도 파일이 보존되고 입력값과 동일한지 확인
        if output.read_bytes() != TEST_VALUE.encode("utf-8"):
            raise RuntimeError("저장된 파일 내용 불일치")
        print(f"저장 경로: {output}", flush=True)
        print(f"파일 크기: {output.stat().st_size} bytes", flush=True)
        print(f"종료: {datetime.now().isoformat(timespec='seconds')}", flush=True)
        print("Download Test: OK", flush=True)
        return 0
    except Exception as error:
        print(f"Download Test: FAIL - {error}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
