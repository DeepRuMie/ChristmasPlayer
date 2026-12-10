"""현재 인증 터널을 가리키는 Cloudflare Pages 직접 업로드용 ZIP 생성."""
import argparse
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

if __package__:
    from . import prototype_tunnel_lifecycle as life
else:
    import prototype_tunnel_lifecycle as life

OUTPUT = life.RUNTIME / 'prototype_tunnel_pages.zip'


def active_target():
    # 이미 실행된 터널만 사용하며, 주소 발급이나 서버 상태 변경은 하지 않는다.
    with life.exclusive(life.COMMAND_LOCK):
        state = life.read_json(life.STATE)
        url = state.get('url')
        if state.get('status') != 'registered' or not life.valid_url(url) or not life.worker_alive():
            raise RuntimeError('실행 중인 인증 터널이 없습니다. start_prototype_tunnel.bat을 확인해 주세요.')
        target = url + '/player/'
        if life.URL_FILE.read_text(encoding='utf-8').strip() != target:
            raise RuntimeError('저장된 접속 주소와 현재 터널이 일치하지 않습니다.')
        # 기존 공개 주소 검사로 로그인 화면과 비인증 API 차단을 다시 확인한다.
        if not life.probe_public(url):
            raise RuntimeError('공개 주소 또는 비인증 차단을 확인하지 못했습니다.')
        if life.read_json(life.STATE) != state or not life.worker_alive():
            raise RuntimeError('검사 도중 터널 상태가 변경되었습니다.')
        return target


def build_zip(output, target=None):
    # ZIP에는 공개 주소 외에 비밀번호, 토큰, 음원 및 로컬 경로를 넣지 않는다.
    if target is not None and (not isinstance(target, str) or not re.fullmatch(r'https://[a-z0-9-]+\.trycloudflare\.com/player/', target)):
        raise ValueError('허용되지 않은 연결 주소입니다.')
    message = '플레이어로 이동합니다.' if target else '현재 플레이어가 운영 중이 아닙니다.'
    page = ('<!doctype html>\n<html lang="ko"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="robots" content="noindex,nofollow">'
            '<title>JJBY’s X-Mas</title>'
            '<style>body{margin:0;min-height:100vh;display:grid;place-items:center;'
            'background:#142c23;color:#e8d8b2;font:16px system-ui,sans-serif}'
            'main{text-align:center;padding:24px}</style>'
            '<main><h1>JJBY’s X-Mas</h1><p>' + message + '</p></main></html>\n')
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=output.stem + '-', suffix='.tmp', dir=output.parent)
    os.close(fd)
    temp = Path(name)
    try:
        with zipfile.ZipFile(temp, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('index.html', page)
            archive.writestr('_headers', '/*\n  Cache-Control: no-store\n  X-Robots-Tag: noindex, nofollow\n')
            if target:
                # 영구 리디렉션 대신 임시 리디렉션을 사용한다.
                archive.writestr('_redirects', '/ ' + target + ' 302\n/player/ ' + target + ' 302\n')
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true', help='운영 종료 안내 페이지 생성(별도 업로드 필요)')
    args = parser.parse_args()
    try:
        target = None if args.offline else active_target()
        output = build_zip(OUTPUT, target)
        print(f'연결 페이지 ZIP 생성 완료: {output}')
        print('Cloudflare Pages에 이 ZIP만 업로드해 주세요. 자동 배포되지는 않습니다.')
        if target:
            print(f'이동 대상: {target}')
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        print(f'생성 중단: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
