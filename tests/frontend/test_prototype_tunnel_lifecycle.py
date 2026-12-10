"""실제 로컬 프로세스 및 모의 공개 응답으로 터널 수명 관리를 검증한다."""
import io
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from tools import prototype_tunnel_lifecycle as life


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        paths = {name: root / getattr(life, name).name for name in
                 ('STATE', 'STOP', 'URL_FILE', 'LOG', 'COMMAND_LOCK', 'WORKER_LOCK')}
        p = patch.multiple(life, **paths)
        p.start()
        self.addCleanup(p.stop)
        self.run_id = 'a' * 32
        self.url = 'https://sample-test.trycloudflare.com'

    def test_lock(self):
        self.assertFalse(life.worker_alive())
        with life.exclusive(life.WORKER_LOCK):
            self.assertTrue(life.worker_alive())
            with self.assertRaises(life.Busy):
                with life.exclusive(life.WORKER_LOCK):
                    pass
        self.assertFalse(life.worker_alive())

    def test_registration_requires_both(self):
        url, registered = life.connection_info('INF | ' + self.url + ' |', None, False)
        self.assertEqual(url, self.url)
        self.assertFalse(registered)
        self.assertEqual(life.connection_info('INF Registered tunnel connection', url, registered), (self.url, True))
        self.assertFalse(life.valid_url(self.url + '.evil.example'))

    def test_public_probe(self):
        opener = MagicMock()
        response = MagicMock()
        response.__enter__.return_value.status = 200
        response.__enter__.return_value.read.return_value = b'<input type="password">'
        opener.open.side_effect = [urllib.error.HTTPError(self.url, 401, 'Unauthorized', {}, io.BytesIO(b'Authentication required')), response]
        with patch.object(life.urllib.request, 'build_opener', return_value=opener):
            self.assertTrue(life.probe_public(self.url))
        self.assertEqual([call.args[0] for call in opener.open.call_args_list], [self.url + '/api/songs', self.url + '/player/'])

    def test_public_api_open_fails(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.status = 200
        with patch.object(life.urllib.request, 'build_opener', return_value=opener), self.assertRaises(RuntimeError):
            life.probe_public(self.url)

    def test_public_not_ready(self):
        opener = MagicMock()
        opener.open.side_effect = urllib.error.HTTPError(self.url, 502, 'Not ready', {}, io.BytesIO(b''))
        with patch.object(life.urllib.request, 'build_opener', return_value=opener):
            self.assertFalse(life.probe_public(self.url))

    def test_stop_does_not_kill_unrelated_process(self):
        life.state_for(self.run_id, 'launching')
        life.atomic_text(life.URL_FILE, self.url)
        with patch.object(life.subprocess, 'Popen') as spawn:
            self.assertEqual(life.stop(), 0)
            spawn.assert_not_called()
        self.assertTrue(life.stop_requested(self.run_id))
        self.assertFalse(life.URL_FILE.exists())

    def test_stale_worker_cannot_override_new_state(self):
        life.state_for('b' * 32, 'launching')
        self.assertEqual(life.worker(self.run_id), 1)
        self.assertEqual(life.read_json(life.STATE)['run_id'], 'b' * 32)

    def test_stop_before_worker_start(self):
        life.state_for(self.run_id, 'launching')
        life.write_json(life.STOP, {'run_id': self.run_id})
        with patch.object(life.config, 'check_server') as check:
            self.assertEqual(life.worker(self.run_id), 0)
            check.assert_not_called()
        self.assertEqual(life.read_json(life.STATE)['status'], 'stopped')

    def test_real_child_lifecycle(self):
        # 실제 로컬 자식 프로세스로 등록 로그, 중복 실행 방지 및 종료를 확인한다.
        life.state_for(self.run_id, 'launching')
        binary = life.STATE.parent / 'dummy.exe'
        command = [sys.executable, '-u', '-c', f'import time; print("INF | {self.url} |"); print("INF Registered tunnel connection"); time.sleep(90)']
        with patch.object(life.config, 'check_config'), patch.object(life.config, 'check_server'), \
             patch.object(life.config, 'load_password', return_value='test-password-1234'), \
             patch.object(life.config, 'ensure_binary', return_value=binary), \
             patch.object(life.config, 'build_command', return_value=command), \
             patch.object(life, 'probe_public', return_value=True):
            thread = threading.Thread(target=life.worker, args=(self.run_id,), daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while life.read_json(life.STATE).get('status') != 'registered' and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(life.read_json(life.STATE).get('status'), 'registered')
                self.assertTrue(life.worker_alive())
                self.assertEqual(life.await_registration(self.run_id, seconds=3), 0)
                self.assertEqual(life.URL_FILE.read_text().strip(), self.url + '/player/')
                # 이미 실행 중인 터널을 재사용한다.
                self.assertEqual(life.start(), 0)
                self.assertEqual(life.read_json(life.STATE)['run_id'], self.run_id)
                self.assertEqual(life.stop(), 0)
            finally:
                life.write_json(life.STOP, {'run_id': self.run_id})
                thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
            self.assertFalse(life.worker_alive())
            self.assertEqual(life.read_json(life.STATE)['status'], 'stopped')
            self.assertFalse(life.URL_FILE.exists())
            self.assertIn('Registered tunnel connection', life.LOG.read_text())

    def test_child_exit_reports_failure(self):
        life.state_for(self.run_id, 'launching')
        binary = life.STATE.parent / 'dummy.exe'
        with patch.object(life.config, 'check_config'), patch.object(life.config, 'check_server'), \
             patch.object(life.config, 'load_password', return_value='test-password-1234'), \
             patch.object(life.config, 'ensure_binary', return_value=binary), \
             patch.object(life.config, 'build_command', return_value=[sys.executable, '-c', 'raise SystemExit(7)']):
            self.assertEqual(life.worker(self.run_id), 1)
        state = life.read_json(life.STATE)
        self.assertEqual(state['status'], 'failed')
        self.assertIn('7', state['error'])
        self.assertFalse(life.URL_FILE.exists())

    def test_windows_worker_uses_pythonw_without_detach(self):
        # Windows 실행 옵션을 모의 검증한다. 실제 Windows 창 생성 검증은 별도이다.
        executable = life.STATE.parent / 'python.exe'
        pythonw = executable.with_name('pythonw.exe')
        pythonw.touch()
        with patch.object(life, 'os', SimpleNamespace(name='nt')), \
             patch.object(life.sys, 'executable', str(executable)), \
             patch.object(life.subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True), \
             patch.object(life.subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200, create=True):
            command, flags = life.worker_launch_options(self.run_id)
        self.assertEqual(command, [str(pythonw), '-X', 'utf8', str(Path(life.config.__file__).resolve()), '--worker', self.run_id])
        self.assertEqual(flags, 0x08000200)
        self.assertFalse(flags & 0x00000008)

    def test_missing_pythonw_fails_without_console_fallback(self):
        executable = life.STATE.parent / 'python.exe'
        with patch.object(life, 'os', SimpleNamespace(name='nt')), \
             patch.object(life.sys, 'executable', str(executable)):
            with self.assertRaisesRegex(RuntimeError, 'pythonw.exe'):
                life.worker_launch_options(self.run_id)

    def test_start_waits_and_stops_on_probe_error(self):
        # 인증 누락 등 공개 검사 실패 시 실행을 방치하지 않는다.
        with patch.object(life.config, 'check_config'), patch.object(life.config, 'check_server'), \
             patch.object(life.config, 'load_password'), patch.object(life.config, 'ensure_binary'), \
             patch.object(life, 'worker_launch_options', return_value=(['test-worker'], 0x08000200)), \
             patch.object(life.subprocess, 'Popen') as spawn, patch.object(life, 'await_registration', side_effect=RuntimeError('probe failed')):
            with self.assertRaisesRegex(RuntimeError, 'probe failed'):
                life.start()
            self.assertEqual(spawn.call_args.args[0], ['test-worker'])
            self.assertEqual(spawn.call_args.kwargs['creationflags'], 0x08000200)
        self.assertEqual(life.read_json(life.STOP)['run_id'], life.read_json(life.STATE)['run_id'])


if __name__ == '__main__':
    unittest.main()
