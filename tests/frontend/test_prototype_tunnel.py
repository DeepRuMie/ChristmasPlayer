"""외부 접속 없이 다운로드 검증, 인증 프록시 연결 인자 및 로컬 서버 확인을 검사한다."""
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from tools import start_prototype_tunnel as tunnel


class TunnelTests(unittest.TestCase):
    def test_local_password_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'prototype_password.local'
            path.write_bytes(b'example-test-1234\r\n')
            self.assertEqual(tunnel.load_password(path), 'example-test-1234')

    def test_missing_password_file(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                tunnel.load_password(Path(directory) / 'prototype_password.local')

    def test_invalid_password_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'prototype_password.local'
            for value in ('', '1234', 'has spaces 12345', 'a' * 129):
                path.write_text(value, encoding='utf-8')
                with self.subTest(length=len(value)), self.assertRaises(ValueError):
                    tunnel.load_password(path)

    def test_command(self):
        with tunnel.PasswordGateway('example-test-1234') as gateway:
            host, port = gateway.server_address
            self.assertEqual(host, '127.0.0.1')
            self.assertNotEqual(port, 8000)
            self.assertEqual(tunnel.build_command(Path('cloudflared.exe'), gateway), ['cloudflared.exe', 'tunnel', '--no-autoupdate', '--url', f'http://127.0.0.1:{port}'])

    def test_no_direct_origin(self):
        gateway = MagicMock()
        gateway.server_address = ('127.0.0.1', 8000)
        with self.assertRaises(RuntimeError):
            tunnel.build_command(Path('cloudflared.exe'), gateway)

    def test_verified_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cloudflared.exe'
            path.write_bytes(b'test')
            with patch.object(tunnel, 'SHA256', hashlib.sha256(b'test').hexdigest()), patch.object(tunnel.urllib.request, 'urlopen') as download:
                self.assertEqual(tunnel.ensure_binary(path), path)
                download.assert_not_called()

    def test_invalid_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cloudflared.exe'
            path.write_bytes(b'wrong')
            with self.assertRaises(RuntimeError):
                tunnel.ensure_binary(path)
            self.assertEqual(path.read_bytes(), b'wrong')

    def test_download_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cloudflared.exe'
            with patch.object(tunnel, 'SHA256', hashlib.sha256(b'test').hexdigest()), patch.object(tunnel.urllib.request, 'urlopen', return_value=io.BytesIO(b'test')):
                self.assertEqual(tunnel.ensure_binary(path), path)
            self.assertEqual(path.read_bytes(), b'test')
            self.assertEqual(list(path.parent.glob('*.part')), [])

    def test_download_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cloudflared.exe'
            with patch.object(tunnel.urllib.request, 'urlopen', return_value=io.BytesIO(b'wrong')), self.assertRaises(RuntimeError):
                tunnel.ensure_binary(path)
            self.assertFalse(path.exists())
            self.assertEqual(list(path.parent.glob('*.part')), [])

    def test_server_ok(self):
        root = MagicMock()
        root.__enter__.return_value = io.BytesIO(json.dumps({'message':'Christmas Player Server','status':'running'}).encode())
        page = MagicMock()
        page.__enter__.return_value.status = 200
        page.__enter__.return_value.headers.get_content_type.return_value = 'text/html'
        opener = MagicMock()
        opener.open.side_effect = [root, page]
        with patch.object(tunnel.urllib.request, 'build_opener', return_value=opener):
            tunnel.check_server()
        self.assertEqual([call.args[0] for call in opener.open.call_args_list], [tunnel.ORIGIN+'/', tunnel.ORIGIN+'/player/'])

    def test_wrong_server(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = io.BytesIO(b'{"message":"other"}')
        with patch.object(tunnel.urllib.request, 'build_opener', return_value=opener), self.assertRaises(RuntimeError):
            tunnel.check_server()
        self.assertEqual(opener.open.call_count, 1)

    def test_config_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / '.cloudflared').mkdir()
            (home / '.cloudflared' / 'config.yaml').write_text('test')
            with patch.object(Path, 'home', return_value=home), self.assertRaises(RuntimeError):
                tunnel.check_config()


if __name__ == '__main__':
    unittest.main()
