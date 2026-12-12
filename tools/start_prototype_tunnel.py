"""Windows용 Named Tunnel 인증 프록시 실행 도구. 기존 서버와 DB는 수정하지 않는다."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
if __package__:
    from .prototype_password_gateway import PasswordGateway, validate_password
else:
    from prototype_password_gateway import PasswordGateway, validate_password

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'tools' / 'cloudflared' / 'cloudflared.exe'
PASSWORD_FILE = BIN.parent / 'prototype_password.local'
ORIGIN = 'http://127.0.0.1:8000'
# Cloudflare 대시보드의 공개 경로와 일치해야 한다.
PUBLIC_URL = 'https://xmas.jjby.dpdns.org'
GATEWAY_PORT = 4714
VERSION = '2026.12.0'
DOWNLOAD_URL = f'https://github.com/cloudflare/cloudflared/releases/download/{VERSION}/cloudflared-windows-amd64.exe'
SHA256 = 'd0e5ea55d46d0d28e5b55029f5a960b08751594634eb75e43652aeeb0082bcba'
def check_server():
    # 시스템 프록시를 거치지 않고 로컬 서버의 정체성과 플레이어 응답만 확인한다.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(ORIGIN + '/', timeout=5) as response:
        data = json.load(response)
        if data.get('message') != 'Christmas Player Server' or data.get('status') != 'running':
            raise RuntimeError('8000번 포트에서 크리스마스 플레이어 서버를 확인하지 못했습니다.')
    with opener.open(ORIGIN + '/player/', timeout=5) as response:
        if response.status != 200 or response.headers.get_content_type() != 'text/html':
            raise RuntimeError('플레이어 페이지를 확인하지 못했습니다.')


def sha256_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def ensure_binary(path=BIN):
    # 공식 릴리스의 고정 SHA256을 확인한 파일만 실행한다. 기존 파일은 임의로 덮어쓰지 않는다.
    if path.exists():
        if not path.is_file() or sha256_file(path) != SHA256:
            raise RuntimeError(f'기존 실행 파일의 SHA256 불일치: {path}\n파일을 별도로 보관 또는 삭제한 뒤 다시 실행해 주세요.')
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f'공식 cloudflared {VERSION} 다운로드 및 SHA256 검증 중...', flush=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='cloudflared-', suffix='.part', delete=False) as output:
            temp = Path(output.name)
            request = urllib.request.Request(DOWNLOAD_URL, headers={'User-Agent': 'ChristmasPlayer-Prototype'})
            with urllib.request.urlopen(request, timeout=60) as response:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > 128 * 1024 * 1024:
                        raise RuntimeError('예상 다운로드 크기를 초과했습니다.')
                    output.write(chunk)
        if sha256_file(temp) != SHA256:
            raise RuntimeError('다운로드 SHA256 불일치. 실행하지 않습니다.')
        if path.exists():
            raise RuntimeError('다른 실행에서 파일이 생성되었습니다. 다시 실행해 주세요.')
        temp.rename(path)
        print(f'검증 완료: {path.stat().st_size / 1024**2:.1f} MiB', flush=True)
        return path
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def check_config():
    # 기존 cloudflared 설정과 Quick Tunnel의 충돌을 방지한다. 기존 설정은 변경하지 않는다.
    folders = [Path.home() / '.cloudflared', Path.home() / '.cloudflare-warp', Path.home() / 'cloudflare-warp']
    if os.environ.get('PROGRAMDATA'):
        folders.append(Path(os.environ['PROGRAMDATA']) / 'cloudflared')
    for folder in folders:
        for name in ('config.yml', 'config.yaml'):
            path = folder / name
            if path.exists():
                raise RuntimeError(f'기존 Cloudflare 설정이 있습니다: {path}\nQuick Tunnel과 충돌할 수 있으므로 별도 확인이 필요합니다. 설정은 변경하지 않았습니다.')
    # 기존 터널 관련 환경변수도 자동으로 재사용하지 않는다.
    if any(key.upper().startswith(('TUNNEL_', 'CLOUDFLARED_')) for key in os.environ):
        raise RuntimeError('기존 터널 관련 환경변수가 있습니다. 별도 확인 후 실행해 주세요.')


def build_command(binary, gateway):
    # 터널은 인증 프록시의 로컬 포트로만 연결한다. 운영 포트로 폴백하지 않는다.
    host, port = gateway.server_address
    if not isinstance(gateway, PasswordGateway) or host != '127.0.0.1' or port == 8000:
        raise RuntimeError('비밀번호 인증 프록시가 필요합니다.')
    return [str(binary), 'tunnel', '--no-autoupdate', '--url', f'http://{host}:{port}']


def load_password(path=None):
    # Git에서 제외된 로컬 설정 파일만 사용하며 비밀번호를 출력하지 않는다.
    path = PASSWORD_FILE if path is None else Path(path)
    try:
        with path.open('r', encoding='utf-8-sig') as stream:
            value = stream.read(1024).rstrip('\r\n')
    except FileNotFoundError:
        raise RuntimeError(f'로컬 비밀번호 설정 파일이 없습니다: {path}') from None
    except (OSError, UnicodeError):
        raise RuntimeError('로컬 비밀번호 설정 파일을 읽을 수 없습니다.') from None
    return validate_password(value)



def main():
    if os.name != 'nt' or os.environ.get('PROCESSOR_ARCHITEW6432', os.environ.get('PROCESSOR_ARCHITECTURE', '')).upper() != 'AMD64':
        raise RuntimeError('이 도구는 Windows x64 PC용입니다.')
    if __package__:
        from .prototype_tunnel_lifecycle import dispatch
    else:
        from prototype_tunnel_lifecycle import dispatch
    return dispatch(sys.argv[1:])


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt) as error:
        print(f'실행 중단: {error or "사용자 취소"}', file=sys.stderr)
        print('원본 서버 직접 공개로 대체하지 않습니다.', file=sys.stderr)
        sys.exit(1)
