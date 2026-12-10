"""음원 원본 URL의 대표 이미지를 확보하고 로컬 JPG로 관리함."""
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests

from backend.audio_downloader import normalize_youtube_url

COVER_SIZE = 512
MAX_IMAGE_BYTES = 8 * 1024 * 1024
LOGGER = logging.getLogger(__name__)
DEFAULT_COVER = b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="32" fill="#243b36"/><circle cx="256" cy="256" r="178" fill="#314e47"/><path d="M235 155v188a38 38 0 1 1-22-34V184l125-29v147a38 38 0 1 1-22-34v-86z" fill="#e4e9e6"/></svg>'''


class CoverError(RuntimeError):
    """이미지 확보 또는 파일 검증 실패."""


class MetadataUnavailable(CoverError):
    """외부 서비스에서 해당 영상을 사용할 수 없다고 응답함."""


class MetadataDependencyError(CoverError):
    """현재 Python 환경에서 yt-dlp를 사용할 수 없음."""


def cover_path(project_dir, song_id):
    # 사용자 입력을 파일 경로로 직접 사용하지 않음
    if not isinstance(song_id, str) or not re.fullmatch(r'song_[0-9]{4,}', song_id):
        raise CoverError('올바르지 않은 음원 ID입니다.')
    directory = Path(project_dir) / 'covers'
    path = directory / f'{song_id}.jpg'
    if directory.is_symlink() or path.is_symlink() or path.resolve().parent != directory.resolve():
        raise CoverError('커버 저장 경로가 올바르지 않습니다.')
    return path


def cover_url(song_id):
    return f'/api/songs/{song_id}/cover'


def read_cover(path):
    # 없는 이미지 또는 깨진 파일은 기본 이미지로 대체함
    try:
        with Path(path).open('rb') as stream:
            data = stream.read(MAX_IMAGE_BYTES + 1)
        if 4 <= len(data) <= MAX_IMAGE_BYTES and data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'):
            return data
    except OSError:
        pass
    return None


def allowed_thumbnail_url(url):
    # 추출기가 제공한 이미지 주소도 검증하여 임의 서버 접근을 제한함
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ''
        return (parsed.scheme == 'https' and parsed.username is None and parsed.password is None
                and parsed.port is None and (host in {'i.ytimg.com', 'i1.ytimg.com', 'i2.ytimg.com', 'i3.ytimg.com', 'i4.ytimg.com', 'i9.ytimg.com'}
                or host.endswith('.googleusercontent.com') or host.endswith('.ggpht.com')))
    except (ValueError, TypeError, AttributeError):
        return False


def metadata_thumbnail_urls(metadata):
    # 실제 정사각형 썸네일을 우선하고 동일 비율에서는 해상도가 큰 이미지를 우선함
    ranked = []
    thumbnails = metadata.get('thumbnails')
    for item in thumbnails if isinstance(thumbnails, list) else []:
        if not isinstance(item, dict) or not allowed_thumbnail_url(item.get('url')):
            continue
        w, h = item.get('width'), item.get('height')
        measured = type(w) is int and type(h) is int and w > 0 and h > 0
        square = measured and w == h
        ranked.append(((int(square), min(w, h) if measured else 0), item['url']))
    ranked.sort(reverse=True)
    urls = [url for _, url in ranked]
    if allowed_thumbnail_url(metadata.get('thumbnail')):
        urls.append(metadata['thumbnail'])
    return list(dict.fromkeys(urls))


def thumbnail_candidates(metadata, video_id):
    # 메타데이터 조회 실패 시에도 해당 영상의 대표 이미지 후보를 시도함
    urls = metadata_thumbnail_urls(metadata)
    fallback = f'https://i.ytimg.com/vi/{video_id}/hqdefault.jpg'
    candidates = urls[:3]
    if fallback not in candidates:
        candidates.append(fallback)
    return candidates


def get_metadata(normalized_url):
    # URL 조회와 커버 확보에서 공유하며 미디어 및 디스크 캐시를 생성하지 않음
    result = subprocess.run([sys.executable, '-m', 'yt_dlp', '--ignore-config', '--no-playlist',
                             '--simulate', '--skip-download', '--no-cache-dir',
                             '--dump-single-json', '--no-warnings', '--', normalized_url],
                            capture_output=True, encoding='utf-8', errors='replace', timeout=40,
                            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    if result.returncode:
        # 외부 프로그램 원문에는 내부 경로나 민감한 정보가 있을 수 있어 반환하지 않음
        detail = (result.stderr or '').lower()
        if 'no module named yt_dlp' in detail:
            raise MetadataDependencyError('현재 가상환경에 yt-dlp가 없습니다.')
        if any(marker in detail for marker in ('video unavailable', 'private video', 'this video has been removed',
                                                'this video is no longer available')):
            raise MetadataUnavailable('해당 영상을 조회할 수 없습니다.')
        raise CoverError('영상 메타데이터 조회 실패')
    metadata = json.loads(result.stdout)
    if not isinstance(metadata, dict):
        raise CoverError('썸네일 메타데이터 형식 오류')
    return metadata


def download_image(url, path):
    # 리다이렉트는 허용하지 않으며 응답 크기와 대기 시간을 제한함
    if not allowed_thumbnail_url(url):
        raise CoverError('지원하지 않는 이미지 주소입니다.')
    started = time.monotonic()
    with requests.get(url, stream=True, timeout=(4, 6), allow_redirects=False) as response:
        if response.status_code != 200:
            raise CoverError(f'썸네일 응답 오류: HTTP {response.status_code}')
        if not response.headers.get('Content-Type', '').lower().startswith('image/'):
            raise CoverError('이미지 응답이 아닙니다.')
        total = 0
        with Path(path).open('wb') as stream:
            for chunk in response.iter_content(65536):
                total += len(chunk)
                if total > MAX_IMAGE_BYTES or time.monotonic() - started > 12:
                    raise CoverError('이미지 다운로드 제한 초과')
                stream.write(chunk)
        if total == 0:
            raise CoverError('빈 이미지입니다.')


def convert_image(source, output):
    # 이미지 형식만 허용하고 중앙 정사각형을 기존 FFmpeg로 변환함
    with Path(source).open('rb') as stream:
        magic = stream.read(12)
    if magic.startswith(b'\xff\xd8\xff'):
        codec = 'mjpeg'
    elif magic.startswith(b'\x89PNG\r\n\x1a\n'):
        codec = 'png'
    elif magic[:4] == b'RIFF' and magic[8:12] == b'WEBP':
        codec = 'webp'
    else:
        raise CoverError('지원하지 않는 이미지 형식입니다.')
    result = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
                             '-protocol_whitelist', 'file,pipe', '-f', 'image2', '-c:v', codec,
                             '-i', str(source), '-vf', "crop=min(iw\\,ih):min(iw\\,ih),scale=512:512,setsar=1",
                             '-frames:v', '1', '-c:v', 'mjpeg', '-q:v', '3', '-threads', '1',
                             str(output)], capture_output=True, timeout=15)
    if result.returncode or read_cover(output) is None:
        raise CoverError('커버 이미지 변환 실패')


def prepare_cover(source_url, work_dir):
    # 임시 폴더에서 이미지를 확보하고 등록 여부 확인 후 호출부가 최종 저장함
    normalized = normalize_youtube_url(source_url)
    video_id = parse_qs(urlsplit(normalized).query)['v'][0]
    try:
        metadata = get_metadata(normalized)
        if metadata.get('id') != video_id:
            metadata = {}
    except (CoverError, OSError, ValueError, subprocess.SubprocessError):
        metadata = {}
    work = Path(work_dir)
    source, output = work / 'source.img', work / 'cover.jpg'
    for url in thumbnail_candidates(metadata, video_id):
        try:
            output.unlink(missing_ok=True)
            download_image(url, source)
            convert_image(source, output)
            return output
        except (CoverError, OSError, requests.RequestException, subprocess.SubprocessError):
            continue
    raise CoverError('사용 가능한 커버 이미지를 확보하지 못했습니다.')


def fetch_cover(project_dir, song_id, source_url):
    # 서버를 종료한 상태에서 기존 음원 이미지만 일괄 확보할 때 사용함
    path = cover_path(project_dir, song_id)
    if read_cover(path) is not None:
        return 'existing'
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.cover_', dir=path.parent) as work:
        prepared = prepare_cover(source_url, work)
        os.replace(prepared, cover_path(project_dir, song_id))
    return 'saved'
