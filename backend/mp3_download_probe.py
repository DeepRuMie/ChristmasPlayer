# 파일명: mp3_download_probe.py
# 기능: 자체 제작한 테스트 MP3의 브라우저 다운로드 및 파일 유효성 검증
import hashlib
import io
import json
import math
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import soundfile as sf
from playwright.sync_api import sync_playwright

PROJECT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_ROOT = PROJECT_DIR / 'logs' / 'mp3_download_probe'
FILENAME = 'song_0000_테스트 음원 - 테스트 가수.mp3'


def create_test_mp3():
    # 저작권 문제가 없는 1초짜리 440Hz 테스트 음원을 메모리에 생성
    sample_rate = 22050
    t = np.arange(sample_rate, dtype=np.float64) / sample_rate
    samples = 0.1 * np.sin(2 * math.pi * 440 * t)
    buffer = io.BytesIO()
    sf.write(buffer, samples, sample_rate, format='MP3')
    return buffer.getvalue()


def make_handler(audio_bytes):
    # 실제 HTTP 다운로드 응답을 제공하는 로컬 테스트 서버
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/':
                body = b'<!doctype html><html><body><a href="/audio.mp3" download>Download MP3</a></body></html>'
                content_type = 'text/html; charset=utf-8'
            elif self.path == '/audio.mp3':
                body = audio_bytes
                content_type = 'audio/mpeg'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            if self.path == '/audio.mp3':
                self.send_header('Content-Disposition', 'attachment; filename="original_test.mp3"')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            # 테스트 결과만 콘솔에 출력
            pass
    return Handler


def validate_mp3(path):
    # 확장자뿐 아니라 실제 MP3 형식과 전체 디코딩 결과를 검증
    info = sf.info(str(path))
    if info.format != 'MP3':
        raise ValueError(f'MP3 형식이 아닙니다: {info.format}')
    samples, sample_rate = sf.read(str(path), dtype='float32', always_2d=True)
    if sample_rate <= 0 or samples.size == 0 or not np.isfinite(samples).all():
        raise ValueError('음원 디코딩 결과가 유효하지 않습니다.')
    return {'format': info.format, 'sample_rate': sample_rate,
            'channels': samples.shape[1], 'duration': round(len(samples) / sample_rate, 3)}


def main():
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix='run_', dir=OUTPUT_ROOT))
    output = run_dir / FILENAME
    partial = run_dir / 'download.part'
    report = {'status': 'failed'}
    server = None
    worker = None
    try:
        audio_bytes = create_test_mp3()
        source_hash = hashlib.sha256(audio_bytes).hexdigest()
        server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(audio_bytes))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(accept_downloads=True)
                page = context.new_page()
                response = page.goto(f'http://127.0.0.1:{server.server_port}/')
                if response is None or not response.ok:
                    raise RuntimeError('로컬 테스트 페이지 접속 실패')
                with page.expect_download(timeout=30000) as event:
                    page.get_by_role('link', name='Download MP3').click()
                download = event.value
                report['suggested_filename'] = download.suggested_filename
                download.save_as(str(partial))
                if download.failure() is not None:
                    raise RuntimeError('다운로드 실패')
                print('MP3 다운로드: OK', flush=True)
            finally:
                browser.close()
        # 검증을 마친 파일만 최종 파일명으로 이동
        saved_hash = hashlib.sha256(partial.read_bytes()).hexdigest()
        if source_hash != saved_hash:
            raise ValueError('다운로드 전후 SHA-256 불일치')
        print('원본 데이터 일치: OK', flush=True)
        report.update(validate_mp3(partial))
        print('MP3 디코딩: OK', flush=True)
        if output.exists():
            raise FileExistsError(str(output))
        partial.rename(output)
        report.update(status='success', filename=output.name, bytes=output.stat().st_size,
                      sha256=saved_hash)
        print(f'저장 경로: {output}', flush=True)
        print(f"재생 길이: {report['duration']}초", flush=True)
        print('MP3 Download Test: OK', flush=True)
    except Exception as exc:
        report['error'] = str(exc)
        print(f'MP3 Download Test: FAIL - {exc}', flush=True)
    finally:
        if server is not None:
            if worker is not None and worker.is_alive():
                server.shutdown()
                worker.join()
            server.server_close()
        partial.unlink(missing_ok=True)
        result = run_dir / 'result.json'
        result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'결과 파일: {result}', flush=True)
    return 0 if report['status'] == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
