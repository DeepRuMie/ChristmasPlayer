"""연결 페이지 생성 및 기존 인증 상태 검증 테스트."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools import create_prototype_pages as pages


class PagesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.url = 'https://unit-test.trycloudflare.com'
        self.target = self.url + '/player/'
        self.state = {'run_id': 'a' * 32, 'status': 'registered', 'url': self.url}
        patches = patch.multiple(pages.life, STATE=self.root/'state.json', URL_FILE=self.root/'url.txt', COMMAND_LOCK=self.root/'command.lock')
        patches.start()
        self.addCleanup(patches.stop)
        pages.life.write_json(pages.life.STATE, self.state)
        pages.life.URL_FILE.write_text(self.target, encoding='utf-8')

    def test_zip(self):
        path = pages.build_zip(self.root/'pages.zip', self.target)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()), {'index.html', '_headers', '_redirects'})
            self.assertEqual(z.read('_redirects').decode(), f'/ {self.target} 302\n/player/ {self.target} 302\n')

    def test_invalid_target(self):
        for bad in ['http://unit-test.trycloudflare.com/player/', 'https://unit-test.trycloudflare.com.evil.test/player/', self.target+'\n/ / 301', self.url+'/api/songs']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pages.build_zip(self.root/'pages.zip', bad)

    def test_offline(self):
        path = pages.build_zip(self.root/'pages.zip')
        with zipfile.ZipFile(path) as z:
            self.assertNotIn('_redirects', z.namelist())
            self.assertIn('운영 중이 아닙니다.', z.read('index.html').decode())

    def test_active_target(self):
        with patch.object(pages.life, 'worker_alive', return_value=True), patch.object(pages.life, 'probe_public', return_value=True) as probe:
            self.assertEqual(pages.active_target(), self.target)
            probe.assert_called_once_with(self.url)

    def test_stale_address(self):
        pages.life.URL_FILE.write_text('https://old.trycloudflare.com/player/', encoding='utf-8')
        with patch.object(pages.life, 'worker_alive', return_value=True), patch.object(pages.life, 'probe_public') as probe, self.assertRaises(RuntimeError):
            pages.active_target()
        probe.assert_not_called()

    def test_stopped(self):
        with patch.object(pages.life, 'worker_alive', return_value=False), self.assertRaises(RuntimeError):
            pages.active_target()

    def test_failed_probe(self):
        with patch.object(pages.life, 'worker_alive', return_value=True), patch.object(pages.life, 'probe_public', return_value=False), self.assertRaises(RuntimeError):
            pages.active_target()

    def test_changed_during_probe(self):
        def change(_):
            pages.life.write_json(pages.life.STATE, {**self.state, 'status':'stopped'})
            return True
        with patch.object(pages.life, 'worker_alive', return_value=True), patch.object(pages.life, 'probe_public', side_effect=change), self.assertRaises(RuntimeError):
            pages.active_target()


if __name__ == '__main__':
    unittest.main()
