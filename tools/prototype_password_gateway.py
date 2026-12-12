"""프로토타입 전용 비밀번호 인증 프록시. 운영 서버와 데이터는 수정하지 않는다."""
import hmac
import http.client
import re
import secrets
import socket
import threading
import time
from collections import deque
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

COOKIE = '__Host-jjby_prototype'
LOGIN = '/_prototype/login'
COOKIE_MAX_AGE = 14 * 24 * 60 * 60
MAX_BODY = 1024 * 1024
HOST = re.compile(r'[a-zA-Z0-9.-]+(?::[0-9]{1,5})?\Z')
REQUEST_HEADERS = ('Accept', 'Accept-Encoding', 'Accept-Language', 'Content-Type', 'Range', 'If-Range', 'If-None-Match', 'If-Modified-Since', 'If-Match', 'If-Unmodified-Since', 'User-Agent')
RESPONSE_HEADERS = {'content-type', 'content-length', 'content-encoding', 'content-range', 'accept-ranges', 'content-disposition', 'etag', 'last-modified', 'retry-after', 'vary'}


def validate_password(value):
    # 긴 임의 비밀번호를 권장하며, 유효성 검사에서 입력값을 출력하거나 저장하지 않는다.
    if not 12 <= len(value) <= 128 or not value.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise ValueError('비밀번호는 공백 없는 영문/숫자/기호 12~128자로 입력해 주세요.')
    return value


class PasswordGateway(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, password, origin_port=8000, gateway_port=0):
        self.password = validate_password(password).encode('ascii')
        self.token = secrets.token_urlsafe(32)
        self.origin_port = origin_port
        self.attempts = deque()
        self.attempt_lock = threading.Lock()
        # 로컬 인터페이스에만 바인딩한다. 기본값 0은 기존 임의 포트 동작을 유지한다.
        super().__init__(('127.0.0.1', gateway_port), GatewayHandler)

    def server_bind(self):
        # 고정 포트는 중복 수신을 방지하면서 운영체제에 맞는 바인딩 옵션을 사용한다.
        # Windows에서는 SO_REUSEADDR로 다른 프로세스의 포트를 공유하지 않는다.
        if self.server_address[1] != 0:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        super().server_bind()

    def authenticate(self, candidate):
        # 모든 외부 접속에 공통 제한을 적용한다. 위조 가능한 전달 IP를 신뢰하지 않는다.
        with self.attempt_lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 8:
                return 429
            if hmac.compare_digest(candidate.encode('utf-8'), self.password):
                return 303
            self.attempts.append(now)
            return 401


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'ChristmasPrototype'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(180)

    def log_message(self, *_args):
        # 요청 경로, 비밀번호, 인증 쿠키를 기록하지 않는다.
        pass

    def headers_common(self):
        self.send_header('Cache-Control', 'private, no-store, max-age=0')
        self.send_header('X-Content-Type-Options', 'nosniff')
        # 동일 출처 폼 POST의 Origin이 null로 바뀌지 않도록 하고, 외부 출처에는 Referer를 보내지 않는다.
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Connection', 'close')
        self.close_connection = True

    def reply(self, code, data=b'', content_type='text/plain; charset=utf-8', extra=()):
        self.send_response(code)
        self.headers_common()
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def login_page(self, code=200, message=''):
        # 기존 플레이어 UI와 분리된 최초 인증 화면이다. 외부 리소스는 불러오지 않는다.
        html = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>JJBY’s X-Mas</title><style>body{{background:#142c23;color:#eee6d4;font:16px system-ui,sans-serif;min-height:95vh;display:grid;place-items:center;margin:0}}main{{width:min(340px,82vw)}}h1{{color:#d4bc87;font-size:30px}}input,button{{box-sizing:border-box;width:100%;padding:14px;border-radius:8px;font:inherit;margin:8px 0}}input{{background:#203b30;color:#eee6d4;border:1px solid #829686}}button{{background:#d4bc87;color:#142c23;border:0;font-weight:bold}}p{{line-height:1.6}}</style></head><body><main><h1>JJBY’s X-Mas</h1><p>공유받은 접속 비밀번호를 입력해 주세요.</p><form action="{LOGIN}" method="post"><label for="password">비밀번호</label><input id="password" name="password" type="password" autocomplete="current-password" required maxlength="128"><button type="submit">입장</button></form><p role="status">{message}</p></main></body></html>'''
        extra = [('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")]
        if code == 429:
            extra.append(('Retry-After', '60'))
        self.reply(code, html.encode('utf-8'), 'text/html; charset=utf-8', extra)

    def authorized(self):
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            value = cookies[COOKIE].value if COOKIE in cookies else ''
            return hmac.compare_digest(value.encode('utf-8'), self.server.token.encode('ascii'))
        except (CookieError, ValueError):
            return False

    def same_origin(self):
        # 쿠키는 SameSite=Lax로 설정해 외부 링크 재방문을 허용하고 교차 사이트 변경 요청은 차단한다.
        if self.headers.get('Sec-Fetch-Site', '').lower() in ('cross-site', 'same-site'):
            return False
        origin = self.headers.get('Origin')
        return origin is None or origin == 'https://' + self.headers.get('Host', '')

    def body(self, limit=MAX_BODY):
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or len(lengths) > 1:
            raise ValueError('잘못된 요청 본문')
        raw = lengths[0] if lengths else '0'
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
            raise ValueError('잘못된 요청 길이')
        size = int(raw)
        if size > limit:
            raise ValueError('요청 본문이 너무 큽니다.')
        data = self.rfile.read(size)
        if len(data) != size:
            raise ValueError('불완전한 요청 본문')
        return data

    def handle_request(self):
        # 요청 대상은 고정 로컬 서비스뿐이다. 임의 URL 및 프록시 연결은 허용하지 않는다.
        if not HOST.fullmatch(self.headers.get('Host', '')) or not self.path.startswith('/') or self.path.startswith('//') or '\\' in self.path:
            return self.reply(400, b'Invalid request')
        path = urlsplit(self.path).path
        if self.command not in ('GET', 'HEAD') and not self.same_origin():
            return self.reply(403, b'Cross-origin request blocked')
        if path == LOGIN and self.command == 'POST':
            try:
                if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                    raise ValueError('invalid form')
                form = parse_qs(self.body(4096).decode('utf-8'), strict_parsing=True, max_num_fields=2)
                values = form.get('password', [])
                if len(values) != 1 or len(values[0]) > 128:
                    raise ValueError('invalid password field')
            except (ValueError, UnicodeError):
                return self.reply(400, b'Invalid form')
            code = self.server.authenticate(values[0])
            if code == 303:
                return self.reply(303, extra=[('Location', '/player/'), ('Set-Cookie', f'{COOKIE}={self.server.token}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={COOKIE_MAX_AGE}')])
            return self.login_page(code, '비밀번호가 일치하지 않습니다.' if code == 401 else '입력 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.')
        if not self.authorized():
            if self.command in ('GET', 'HEAD') and path in ('/', '/player', '/player/', LOGIN):
                return self.login_page()
            return self.reply(401, b'Authentication required')
        if path in ('/', LOGIN, '/player') and self.command in ('GET', 'HEAD'):
            return self.reply(303, extra=[('Location', '/player/')])
        # API와 실제 플레이어 리소스 외에 문서, 진단용 서버 루트 등은 공개하지 않는다.
        if not path.startswith(('/player/', '/api/', '/fonts/')):
            return self.reply(404, b'Not found')
        try:
            data = self.body()
        except ValueError:
            return self.reply(400, b'Invalid request body')
        self.forward(data)

    def forward(self, data):
        # 오디오 Range 요청, 응답 상태 및 길이를 그대로 유지하고 메모리에 전체 음원을 올리지 않는다.
        upstream = http.client.HTTPConnection('127.0.0.1', self.server.origin_port, timeout=180)
        started = False
        try:
            headers = {key: self.headers[key] for key in REQUEST_HEADERS if key in self.headers}
            headers.update({'Host': self.headers['Host'], 'X-Forwarded-Proto': 'https', 'Connection': 'close'})
            upstream.request(self.command, self.path, body=data if data or self.command not in ('GET', 'HEAD') else None, headers=headers)
            response = upstream.getresponse()
            self.send_response(response.status)
            self.headers_common()
            for key, value in response.getheaders():
                if key.lower() in RESPONSE_HEADERS and not (key.lower() == 'content-length' and response.chunked):
                    self.send_header(key, value)
                elif key.lower() == 'location':
                    # 백엔드의 동일 호스트 이동만 허용한다. 절대 로컬 주소도 상대 경로로 바꾼다.
                    parsed = urlsplit(value)
                    if not parsed.netloc or parsed.netloc in (self.headers['Host'], f'127.0.0.1:{self.server.origin_port}'):
                        if parsed.path.startswith('/') and not parsed.path.startswith('//'):
                            self.send_header('Location', parsed.path + ('?' + parsed.query if parsed.query else ''))
            self.end_headers()
            started = True
            if self.command != 'HEAD' and response.status not in (204, 304):
                while chunk := response.read1(64 * 1024):
                    self.wfile.write(chunk)
        except (OSError, http.client.HTTPException, ValueError):
            if not started:
                try:
                    self.reply(502, b'Local player unavailable')
                except OSError:
                    pass
        finally:
            upstream.close()
            self.close_connection = True

    do_GET = do_HEAD = do_POST = do_PATCH = do_PUT = do_DELETE = do_OPTIONS = handle_request
