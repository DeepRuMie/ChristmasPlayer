# ============================================================
# 파일명 : audio_download_server.py
# 기능   : 관리자가 지정한 MP3를 로컬 다운로드 검증용으로 제공
# ============================================================

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


HOST = "127.0.0.1"
PORT = 8765
MAX_AUDIO_BYTES = 100 * 1024 * 1024


def make_handler(audio_bytes):
    # 지정한 파일 하나만 제공하며 다른 경로나 파일 시스템에 접근하지 않음
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                body = b'<html><body><a id="download" href="/audio.mp3" download>MP3</a></body></html>'
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path != "/audio.mp3":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Disposition", 'attachment; filename="test_audio.mp3"')
            self.send_header("Content-Length", str(len(audio_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(audio_bytes)

    return Handler


def main():
    parser = argparse.ArgumentParser(description="로컬 MP3 다운로드 검증 서버")
    parser.add_argument("--file", required=True, type=Path,
                        help="본인이 소유하거나 사용 허가를 받은 MP3 파일")
    args = parser.parse_args()
    path = args.file.resolve()
    if not path.is_file() or path.suffix.lower() != ".mp3":
        parser.error("존재하는 MP3 파일을 지정하세요.")
    if not 0 < path.stat().st_size <= MAX_AUDIO_BYTES:
        parser.error("음원은 1바이트 이상 100 MiB 이하여야 합니다.")
    # 테스트 원본은 읽기만 하고 수정하지 않음
    audio_bytes = path.read_bytes()
    if not 0 < len(audio_bytes) <= MAX_AUDIO_BYTES:
        parser.error("음원 용량이 허용 범위를 벗어났습니다.")
    with ThreadingHTTPServer((HOST, PORT), make_handler(audio_bytes)) as server:
        print(f"테스트 음원: {path}", flush=True)
        print(f"SHA-256: {hashlib.sha256(audio_bytes).hexdigest()}", flush=True)
        print(f"다운로드 주소: http://{HOST}:{PORT}/audio.mp3", flush=True)
        print("종료: Ctrl+C", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("테스트 서버 종료", flush=True)


if __name__ == "__main__":
    main()
