"""프로토타입 터널 전용 백그라운드 수명 관리. 운영 서버는 종료하지 않는다."""
import contextlib
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

if __package__:
    from . import start_prototype_tunnel as config
else:
    import start_prototype_tunnel as config

RUNTIME = config.BIN.parent
STATE = RUNTIME / 'prototype_tunnel_state.json'
STOP = RUNTIME / 'prototype_tunnel_stop.json'
URL_FILE = RUNTIME / 'prototype_tunnel_url.txt'
LOG = RUNTIME / 'prototype_tunnel.log'
COMMAND_LOCK = RUNTIME / 'prototype_tunnel_command.lock'
WORKER_LOCK = RUNTIME / 'prototype_tunnel_worker.lock'
URL_PATTERN = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com(?=[\s|]|$)')
RUN_PATTERN = re.compile(r'[0-9a-f]{32}\Z')


class Busy(RuntimeError):
    pass


@contextlib.contextmanager
def exclusive(path):
    # 프로세스 종료 시 OS가 자동 해제하는 잠금으로 중복 실행을 방지한다.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise Busy('다른 터널 관리 작업이 실행 중입니다.') from error
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Busy('다른 터널 관리 작업이 실행 중입니다.') from error
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def worker_alive():
    try:
        with exclusive(WORKER_LOCK):
            return False
    except Busy:
        return True


def atomic_text(path, value):
    # 중간 상태의 JSON이나 URL을 읽지 않도록 동일 폴더에서 원자적으로 교체한다.
    temp = path.with_name(path.name + '.' + secrets.token_hex(8) + '.tmp')
    try:
        temp.write_text(value, encoding='utf-8')
        for attempt in range(10):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False))


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def valid_url(url):
    return isinstance(url, str) and re.fullmatch(r'https://[a-z0-9-]+\.trycloudflare\.com', url) is not None


def state_for(run_id, status, **extra):
    write_json(STATE, {'run_id': run_id, 'status': status, **extra})


def stop_requested(run_id):
    return read_json(STOP).get('run_id') == run_id


def wait_stopped(seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not worker_alive():
            return True
        time.sleep(0.15)
    return not worker_alive()


def terminate_child(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def collect_output(stream, messages, log):
    try:
        for line in stream:
            log.write(line)
            log.flush()
            # 연결 준비에 필요한 로그만 큐에 넣는다.
            if 'trycloudflare.com' in line or 'Registered tunnel connection' in line:
                messages.put(line)
    finally:
        stream.close()


def connection_info(line, url, registered):
    match = URL_PATTERN.search(line)
    if match:
        url = match.group(0)
    if 'Registered tunnel connection' in line:
        registered = True
    return url, registered


def worker(run_id):
    # 백그라운드 프로세스가 프록시와 cloudflared를 함께 소유하고 종료한다.
    if not RUN_PATTERN.fullmatch(run_id):
        raise ValueError('잘못된 실행 식별자입니다.')
    with exclusive(WORKER_LOCK):
        # 이전 실행에서 지연되어 시작한 워커가 신규 실행을 덮어쓰지 않도록 한다.
        if read_json(STATE).get('run_id') != run_id:
            return 1
        process = None
        reader = None
        gateway = None
        thread = None
        error = None
        try:
            state_for(run_id, 'starting')
            if stop_requested(run_id):
                return 0
            config.check_config()
            config.check_server()
            password = config.load_password()
            binary = config.ensure_binary()
            if stop_requested(run_id):
                return 0
            gateway = config.PasswordGateway(password)
            thread = threading.Thread(target=gateway.serve_forever, daemon=True)
            thread.start()
            with LOG.open('w', encoding='utf-8', buffering=1) as log:
                try:
                    process = subprocess.Popen(config.build_command(binary, gateway), cwd=binary.parent,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                        text=True, encoding='utf-8', errors='replace', bufsize=1,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    messages = queue.Queue()
                    reader = threading.Thread(target=collect_output, args=(process.stdout, messages, log), daemon=True)
                    reader.start()
                    url, registered, announced = None, False, False
                    deadline = time.monotonic() + 90
                    while not stop_requested(run_id):
                        if process.poll() is not None:
                            raise RuntimeError(f'cloudflared 종료 코드: {process.returncode}')
                        try:
                            line = messages.get(timeout=0.2)
                            url, registered = connection_info(line, url, registered)
                        except queue.Empty:
                            pass
                        if not announced and url and registered:
                            state_for(run_id, 'registered', url=url)
                            announced = True
                        if not announced and time.monotonic() >= deadline:
                            raise RuntimeError('터널 등록 제한 시간을 초과했습니다.')
                finally:
                    terminate_child(process)
                    if reader is not None:
                        reader.join(timeout=5)
        except Exception as exc:
            error = str(exc)
        finally:
            if gateway is not None:
                if thread is not None and thread.is_alive():
                    gateway.shutdown()
                    thread.join(timeout=5)
                gateway.server_close()
            URL_FILE.unlink(missing_ok=True)
            state_for(run_id, 'failed' if error else 'stopped', **({'error': error} if error else {}))
        return 1 if error else 0


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_public(url):
    # 공개 주소에서 인증되지 않은 API가 차단되고 로그인 화면만 제공되는지 검사한다.
    if not valid_url(url):
        raise RuntimeError('잘못된 터널 주소입니다.')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(url + '/api/songs', timeout=5) as response:
            if response.status == 200:
                raise RuntimeError('인증 없는 API 접근이 허용되었습니다. 터널을 중단합니다.')
            return False
    except urllib.error.HTTPError as exc:
        with exc:
            if exc.code != 401 or b'Authentication required' not in exc.read(4096):
                return False
    except (OSError, urllib.error.URLError):
        return False
    try:
        with opener.open(url + '/player/', timeout=5) as response:
            return response.status == 200 and b'type="password"' in response.read(65536)
    except (OSError, urllib.error.URLError):
        return False


def publish_url(url):
    if not valid_url(url):
        raise RuntimeError('잘못된 터널 주소입니다.')
    full = url + '/player/'
    atomic_text(URL_FILE, full + '\n')
    print(f'접속 주소: {full}', flush=True)
    print(f'주소 저장: {URL_FILE}', flush=True)
    if os.name == 'nt':
        try:
            result = subprocess.run(['clip.exe'], input=full.encode('ascii'), timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if result.returncode == 0:
                print('접속 주소를 클립보드에 복사했습니다. (Ctrl+V)', flush=True)
        except (OSError, subprocess.TimeoutExpired):
            pass


def await_registration(run_id, process=None, seconds=120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = read_json(STATE)
        if state.get('run_id') == run_id:
            status = state.get('status')
            if status == 'failed':
                raise RuntimeError(state.get('error') or '터널 실행 실패')
            if status == 'stopped':
                raise RuntimeError('터널이 종료되었습니다.')
            if status == 'registered' and worker_alive():
                url = state.get('url')
                if probe_public(url) and worker_alive() and read_json(STATE).get('run_id') == run_id:
                    publish_url(url)
                    # 게시 직후 워커가 종료되었다면 오래된 주소를 남기지 않는다.
                    if not worker_alive():
                        URL_FILE.unlink(missing_ok=True)
                        raise RuntimeError('터널이 종료되었습니다.')
                    print('외부 접속 및 비인증 차단 확인 완료.', flush=True)
                    return 0
        if process is not None and process.poll() is not None:
            raise RuntimeError(f'백그라운드 프로세스 종료: {process.returncode}')
        time.sleep(0.5)
    raise RuntimeError('외부 접속 확인 제한 시간을 초과했습니다.')


def worker_launch_options(run_id):
    # Windows 가상환경의 콘솔 없는 Python 실행기를 사용한다.
    # DETACHED_PROCESS와 CREATE_NO_WINDOW를 혼용하지 않는다.
    executable = Path(sys.executable)
    flags = 0
    if os.name == 'nt':
        executable = executable.with_name('pythonw.exe')
        if not executable.is_file():
            raise RuntimeError(f'가상환경의 콘솔 없는 Python 실행 파일이 없습니다: {executable}')
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    return [str(executable), '-X', 'utf8', str(Path(config.__file__).resolve()), '--worker', run_id], flags


def start():
    with exclusive(COMMAND_LOCK):
        if worker_alive():
            state = read_json(STATE)
            run_id = state.get('run_id', '')
            if not isinstance(run_id, str) or not RUN_PATTERN.fullmatch(run_id):
                raise RuntimeError('기존 터널의 상태를 확인할 수 없습니다.')
            print('기존 터널을 재사용합니다. 중복 실행하지 않습니다.', flush=True)
            try:
                return await_registration(run_id)
            except (Exception, KeyboardInterrupt):
                write_json(STOP, {'run_id': run_id})
                wait_stopped()
                URL_FILE.unlink(missing_ok=True)
                raise
        config.check_config()
        config.check_server()
        config.load_password()
        print('크리스마스 플레이어 서버 및 로컬 비밀번호 확인 완료.', flush=True)
        print('비밀번호를 아는 사용자는 모든 플레이어 API에 접근할 수 있습니다.', flush=True)
        config.ensure_binary()
        run_id = secrets.token_hex(16)
        command, flags = worker_launch_options(run_id)
        STOP.unlink(missing_ok=True)
        URL_FILE.unlink(missing_ok=True)
        state_for(run_id, 'launching')
        print('인증 프록시와 터널을 백그라운드에서 시작합니다.', flush=True)
        # 콘솔 없는 별도 프로세스로 실행하며 비밀번호는 인자로 전달하지 않는다.
        process = subprocess.Popen(command,
            cwd=config.ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags, close_fds=True)
        try:
            return await_registration(run_id, process)
        except (Exception, KeyboardInterrupt):
            write_json(STOP, {'run_id': run_id})
            # 워커가 아직 시작 중이면 종료 신호를 남긴다. 임의 PID는 강제 종료하지 않는다.
            if not wait_stopped():
                print('종료 요청 전달됨. 종료 확인은 end_prototype_tunnel.bat에서 진행해 주세요.', flush=True)
            URL_FILE.unlink(missing_ok=True)
            raise


def stop():
    with exclusive(COMMAND_LOCK):
        state = read_json(STATE)
        run_id = state.get('run_id', '')
        if isinstance(run_id, str) and RUN_PATTERN.fullmatch(run_id):
            write_json(STOP, {'run_id': run_id})
        elif worker_alive():
            raise RuntimeError('실행 식별자를 확인할 수 없어 임의 프로세스를 종료하지 않습니다.')
        if not wait_stopped():
            raise RuntimeError('터널 종료를 확인하지 못했습니다. 로그를 확인해 주세요.')
        URL_FILE.unlink(missing_ok=True)
        print('프로토타입 터널 종료 완료. 기존 FastAPI 서버는 유지됩니다.', flush=True)
        return 0


def dispatch(args):
    if not args:
        return start()
    if args == ['--stop']:
        return stop()
    if len(args) == 2 and args[0] == '--worker':
        return worker(args[1])
    raise ValueError('지원하지 않는 실행 옵션입니다.')
