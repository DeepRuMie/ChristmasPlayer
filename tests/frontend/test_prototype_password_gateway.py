"""실제 로컬 HTTP 통신으로 인증, API 전달, 오디오 Range 요청을 검증한다."""
import http.client
from http.cookies import SimpleCookie
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode
from tools.prototype_password_gateway import PasswordGateway, validate_password, COOKIE, COOKIE_MAX_AGE

PASSWORD = 'test-password-123!'
HOST = 'test.trycloudflare.com'
AUDIO = b'0123456789' * 20000


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self):
        self.server.calls.append((self.command, self.path, self.headers.get('Cookie'), self.headers.get('Range')))
        body = b'player' if self.path.startswith('/player/') else b'[]'
        code = 200
        headers = {}
        if self.path.endswith('/audio'):
            body = AUDIO
            headers['Accept-Ranges'] = 'bytes'
            headers['Content-Type'] = 'audio/mpeg'
            if self.headers.get('Range') == 'bytes=100-199':
                body = AUDIO[100:200]
                headers['Content-Range'] = f'bytes 100-199/{len(AUDIO)}'
                code = 206
        elif self.command in ('POST', 'PATCH', 'PUT', 'DELETE'):
            body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
            code = 201 if self.command == 'POST' else 200
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'public')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    do_GET = do_HEAD = do_POST = do_PATCH = do_DELETE = do_PUT = respond


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.origin = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
        self.origin.calls = []
        self.gateway = PasswordGateway(PASSWORD, self.origin.server_port)
        for server in (self.origin, self.gateway):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.gateway.server_port, timeout=5)
        try:
            conn.request(method, path, body=body, headers={'Host': HOST, **(headers or {})})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def login(self, password=PASSWORD):
        return self.request('POST', '/_prototype/login', urlencode({'password': password}), {'Content-Type': 'application/x-www-form-urlencoded', 'Origin': 'https://' + HOST})

    def cookie(self):
        code, headers, _ = self.login()
        self.assertEqual(code, 303)
        return {'Cookie': headers['Set-Cookie'].split(';')[0]}

    def test_password_validation(self):
        for bad in ('', '1234', 'has spaces 12345', '한글비밀번호12345'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_password(bad)

    def test_login_screen(self):
        code, headers, body = self.request('GET', '/player/')
        self.assertEqual(code, 200)
        self.assertIn(b'type="password"', body)
        self.assertIn('no-store', headers['Cache-Control'])
        self.assertEqual(self.origin.calls, [])

    def test_unauthenticated_all_routes(self):
        for method, path in [('GET','/api/songs'), ('GET','/api/songs/song_0011/audio'), ('HEAD','/api/songs/song_0011/audio'), ('GET','/player/js/player.js'), ('GET','/fonts/foo.ttf'), ('POST','/api/requests'), ('DELETE','/api/songs/song_0011'), ('GET','/docs')]:
            with self.subTest(method=method,path=path):
                self.assertEqual(self.request(method,path)[0], 401)
        self.assertEqual(self.origin.calls, [])

    def test_invalid_password(self):
        self.assertEqual(self.login('wrong-password')[0], 401)
        self.assertEqual(self.origin.calls, [])

    def test_rate_limit(self):
        for _ in range(8):
            self.assertEqual(self.login('wrong-password')[0], 401)
        self.assertEqual(self.login()[0], 429)

    def test_cookie_security_and_redirect(self):
        code, headers, _ = self.login()
        self.assertEqual(code, 303)
        self.assertEqual(headers['Location'], '/player/')
        for flag in ('Secure', 'HttpOnly', 'SameSite=Lax', 'Path=/', 'Max-Age=1209600'):
            self.assertIn(flag, headers['Set-Cookie'])
        self.assertNotIn(PASSWORD, headers['Set-Cookie'])

    def test_persistent_cookie_revisit(self):
        # 인증 쿠키는 14일 동안 저장 가능하고 외부 링크에서 다시 방문해도 유효하다.
        code, headers, _ = self.login()
        self.assertEqual(code, 303)
        parsed = SimpleCookie(headers['Set-Cookie'])[COOKIE]
        self.assertEqual(int(parsed['max-age']), COOKIE_MAX_AGE)
        self.assertEqual(parsed['domain'], '')
        self.assertEqual(parsed['samesite'], 'Lax')
        cookie = f'{COOKIE}={parsed.value}'
        self.assertEqual(self.request('GET', '/player/', headers={'Cookie': cookie, 'Sec-Fetch-Site': 'cross-site'})[2], b'player')
        self.assertEqual(self.request('GET', '/api/songs', headers={'Cookie': cookie})[0], 200)

    def test_wrong_cookie(self):
        self.assertEqual(self.request('GET','/api/songs',headers={'Cookie': COOKIE+'=wrong'})[0], 401)
        self.assertEqual(self.origin.calls, [])

    def test_authenticated_api_and_assets(self):
        cookie = self.cookie()
        for path in ('/player/', '/player/js/player.js', '/api/songs', '/fonts/foo.ttf'):
            self.assertEqual(self.request('GET', path, headers=cookie)[0], 200)
        self.assertTrue(all(call[2] is None for call in self.origin.calls))
        self.assertEqual(self.request('GET','/docs',headers=cookie)[0],404)

    def test_audio_full_and_range(self):
        cookie = self.cookie()
        path = '/api/songs/song_0011/audio'
        code, headers, body = self.request('GET',path,headers=cookie)
        self.assertEqual((code,body),(200,AUDIO))
        self.assertEqual(headers['Content-Type'],'audio/mpeg')
        self.assertIn('no-store',headers['Cache-Control'])
        code, headers, body = self.request('GET',path,headers={**cookie,'Range':'bytes=100-199'})
        self.assertEqual((code,body),(206,AUDIO[100:200]))
        self.assertEqual(headers['Content-Range'],f'bytes 100-199/{len(AUDIO)}')
        self.assertEqual(headers['Content-Length'],'100')
        self.assertEqual(headers['Accept-Ranges'],'bytes')
        self.assertEqual(self.request('HEAD',path,headers=cookie)[2],b'')

    def test_post_patch_delete(self):
        cookie = {**self.cookie(),'Content-Type':'application/json','Origin':'https://'+HOST}
        data = json.dumps({'title':'test'})
        for method,path,expected in [('POST','/api/requests?auto_process=true',201),('PATCH','/api/songs/song_0011',200),('DELETE','/api/playlist/songs/1',200)]:
            code,_,body = self.request(method,path,data,cookie)
            self.assertEqual((code,body),(expected,data.encode()))

    def test_cross_origin(self):
        cookie = self.cookie()
        for headers in ({'Origin':'https://evil.example'}, {'Sec-Fetch-Site':'cross-site'}):
            self.assertEqual(self.request('POST','/api/requests',b'{}',{**cookie,**headers})[0],403)
        self.assertEqual(self.origin.calls,[])

    def test_same_origin_referrer_policy(self):
        # 로그인 페이지뿐 아니라 프록시된 페이지와 인증 응답도 동일 정책을 사용한다.
        self.assertEqual(self.request('GET', '/player/')[1]['Referrer-Policy'], 'same-origin')
        code, headers, _ = self.login()
        self.assertEqual(code, 303)
        self.assertEqual(headers['Referrer-Policy'], 'same-origin')
        cookie = {'Cookie': headers['Set-Cookie'].split(';')[0]}
        for path in ('/player/', '/api/songs'):
            self.assertEqual(self.request('GET', path, headers=cookie)[1]['Referrer-Policy'], 'same-origin')

    def test_same_origin_browser_form(self):
        # 브라우저의 정상적인 동일 출처 폼 제출 헤더를 모의한다.
        code, headers, _ = self.request('POST', '/_prototype/login', urlencode({'password': PASSWORD}), {
            'Content-Type': 'application/x-www-form-urlencoded',
            'Origin': 'https://' + HOST, 'Referer': 'https://' + HOST + '/player/',
            'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'navigate'})
        self.assertEqual(code, 303)
        self.assertEqual(headers['Location'], '/player/')
        cookie = {'Cookie': headers['Set-Cookie'].split(';')[0]}
        self.assertEqual(self.request('GET', '/player/', headers=cookie)[2], b'player')

    def test_login_and_api_cross_origin_still_blocked(self):
        # 정책 충돌만 수정하며 null Origin 및 교차 출처 차단은 해제하지 않는다.
        cookie = self.cookie()
        for origin, site in [('null', 'same-origin'), ('https://evil.example', 'cross-site'),
                             ('https://' + HOST, 'cross-site'), ('https://' + HOST, 'same-site')]:
            with self.subTest(origin=origin, site=site):
                headers = {'Origin': origin, 'Sec-Fetch-Site': site}
                self.assertEqual(self.request('POST', '/_prototype/login', urlencode({'password': PASSWORD}),
                    {**headers, 'Content-Type': 'application/x-www-form-urlencoded'})[0], 403)
                self.assertEqual(self.request('POST', '/api/requests', b'{}', {**cookie, **headers})[0], 403)
        self.assertEqual(self.origin.calls, [])

    def test_restart_token(self):
        cookie = self.cookie()
        with PasswordGateway(PASSWORD, self.origin.server_port) as second:
            self.assertNotEqual(self.gateway.token,second.token)
        self.gateway.token = 'new-token'
        self.assertEqual(self.request('GET','/api/songs',headers=cookie)[0],401)


if __name__ == '__main__':
    unittest.main()
