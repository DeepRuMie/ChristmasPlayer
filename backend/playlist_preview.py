"""공개 재생목록의 메타데이터만 원본 순서대로 조회한다."""
import json
import os
import re
import subprocess
import sys
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit

from backend.audio_downloader import YOUTUBE_HOSTS
from backend.external_music_search import artist_names, seconds, text
from backend.music_metadata import MusicLookupError, VIDEO_ID


# 동시에 실행하는 목록 조회용 yt-dlp 프로세스를 두 개로 제한한다.
_SLOTS = BoundedSemaphore(2)
_LIST_ID = re.compile(r'[a-zA-Z0-9_-]{10,128}')
_MISSING = {
    '[private video]': '비공개', 'private video': '비공개', '[비공개 동영상]': '비공개',
    '[deleted video]': '삭제됨', 'deleted video': '삭제됨', '[삭제된 동영상]': '삭제됨',
    '[unavailable video]': '접근 불가', '[video unavailable]': '접근 불가',
    '[동영상을 볼 수 없음]': '접근 불가', '비공개 동영상': '비공개', '삭제된 동영상': '삭제됨'
}
_RESTRICTED = {
    'private': '비공개', 'premium_only': '프리미엄 전용', 'subscriber_only': '회원 전용',
    'needs_auth': '로그인 필요', 'unavailable': '접근 불가', 'deleted': '삭제됨'
}


def playlist_id(source_url: str) -> str:
    # 공유 링크의 추적 매개변수와 시작 위치는 버리고 목록 ID만 재사용한다.
    url = source_url.strip()
    invalid = 'YouTube Music 또는 YouTube의 재생목록 공유 URL을 입력해 주세요.'
    try:
        if len(url) > 2048 or any(ord(c) <= 32 or ord(c) == 127 for c in url):
            raise ValueError
        parsed = urlsplit(url)
        if parsed.scheme not in ('https', 'http') or parsed.netloc.lower() != parsed.hostname:
            raise ValueError
        path = parsed.path.rstrip('/')
        if parsed.hostname == 'youtu.be':
            if not VIDEO_ID.fullmatch(path.lstrip('/')):
                raise ValueError
        elif parsed.hostname not in YOUTUBE_HOSTS or path not in ('/playlist', '/watch'):
            raise ValueError
        values = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=64).get('list', [])
    except ValueError:
        raise MusicLookupError(400, invalid) from None
    if len(values) != 1:
        raise MusicLookupError(400, '목록 ID(list)가 하나 포함된 재생목록 공유 링크를 붙여넣어 주세요.')
    key = values[0]
    if key in ('WL', 'LL', 'HL', 'LM'):
        raise MusicLookupError(400, '로그인이 필요한 개인 목록은 조회할 수 없습니다.')
    if key.startswith('RD') and not key.startswith('RDCLAK'):
        raise MusicLookupError(400, '자동 생성 라디오 대신 고정된 재생목록의 공유 링크를 사용해 주세요.')
    if not _LIST_ID.fullmatch(key):
        raise MusicLookupError(400, invalid)
    return key


def _fetch(key):
    # 사용자 URL을 그대로 실행하지 않는다. 개별 영상 조회, 음원 다운로드, 캐시 쓰기를 막는다.
    cmd = [sys.executable, '-m', 'yt_dlp', '--ignore-config', '--flat-playlist', '--yes-playlist',
           '--simulate', '--skip-download', '--no-cache-dir', '--no-progress', '--dump-single-json',
           '--socket-timeout', '8', '--retries', '1', '--extractor-retries', '1',
           '--', f'https://www.youtube.com/playlist?list={key}']
    try:
        result = subprocess.run(cmd, capture_output=True, encoding='utf-8', errors='replace',
                                timeout=65, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    except subprocess.TimeoutExpired:
        raise MusicLookupError(504, '목록 조회 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.') from None
    except (OSError, subprocess.SubprocessError):
        raise MusicLookupError(503, '서버의 yt-dlp 실행 환경을 확인해 주세요.') from None
    error = result.stderr.lower()
    try:
        data = json.loads(result.stdout)
    except (ValueError, TypeError):
        data = None
    valid = (isinstance(data, dict) and data.get('_type') == 'playlist'
             and isinstance(data.get('entries'), list))
    if not valid or (result.returncode and not data['entries']):
        if 'no module named yt_dlp' in error:
            raise MusicLookupError(503, '서버 가상환경에 yt-dlp가 설치되어 있는지 확인해 주세요.')
        if 'certificate_verify_failed' in error:
            raise MusicLookupError(502, '서버에서 YouTube 인증서를 확인하지 못했습니다. 서버의 시간과 네트워크 설정을 확인해 주세요.')
        if '429' in error or 'too many requests' in error:
            raise MusicLookupError(429, 'YouTube 요청이 제한되었습니다. 잠시 후 다시 시도해 주세요.')
        if 'private' in error or 'sign in' in error or 'login required' in error:
            raise MusicLookupError(403, '비공개 목록이거나 로그인이 필요합니다. 공유 설정을 확인해 주세요.')
        raise MusicLookupError(502, '목록을 불러올 수 없습니다. 주소와 공개 여부를 확인해 주세요.')
    if data.get('id') not in (key, 'VL' + key):
        raise MusicLookupError(502, '요청한 재생목록과 응답의 목록 ID가 다릅니다.')
    if data.get('availability') in ('private', 'needs_auth'):
        raise MusicLookupError(403, '비공개 목록이거나 로그인이 필요합니다. 공유 설정을 확인해 주세요.')
    # 정상 종료하더라도 다음 페이지 조회가 중단되면 불완전한 목록일 수 있다.
    partial = bool(result.returncode) or any(hint in error for hint in (
        'incomplete data', 'unable to download', 'giving up', 'incomplete playlist',
        'failed to download', 'missing videos', 'unable to retrieve', 'error:'))
    return data, partial


def _positive_int(value):
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 1_000_000_000:
        return value
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,9}', value):
        return int(value) or None
    return None


def _entry(raw, position):
    row = raw if isinstance(raw, dict) else {}
    video = row.get('id')
    if not isinstance(video, str) or not VIDEO_ID.fullmatch(video):
        video = None
    title = text(row.get('title'))
    artist = artist_names(row.get('artists')) or text(row.get('artist'))
    channel = text(row.get('channel')) or text(row.get('uploader'))
    reason = _MISSING.get(title.casefold()) or _RESTRICTED.get(text(row.get('availability')))
    if not reason and (row.get('is_playable') is False or row.get('is_available') is False):
        reason = '접근 불가'
    if not reason and (row.get('is_live') or row.get('live_status') in ('is_live', 'is_upcoming')):
        reason = '라이브 또는 예정'
    if not reason and (not video or row.get('_type') not in (None, 'video', 'url', 'url_transparent')
                       or row.get('ie_key') not in (None, 'Youtube') or row.get('is_unavailable')):
        reason = '정보 없음'
    if title.casefold() in _MISSING:
        title = ''
    track = text(row.get('track')) or title
    duration = seconds(row.get('duration')) or seconds(row.get('duration_string'))
    return {
        'position': position, 'video_id': video,
        'title': track or ('조회할 수 없는 항목' if reason else '제목 미상'),
        'artist': artist or channel.removesuffix(' - Topic').strip(),
        'artist_source': 'artist' if artist else 'channel' if channel else 'unknown',
        'duration': duration, 'unavailable_reason': reason,
        'source_url': f'https://music.youtube.com/watch?v={video}' if video else None,
    }


def preview(source_url: str):
    key = playlist_id(source_url)
    if not _SLOTS.acquire(blocking=False):
        raise MusicLookupError(429, '다른 목록을 조회 중입니다. 잠시 후 다시 시도해 주세요.')
    try:
        data, partial = _fetch(key)
        entries = []
        previous = 0
        # 검색의 필터링과 순위 정렬은 적용하지 않는다. 같은 영상도 원본 위치마다 남긴다.
        for raw in data['entries']:
            index = _positive_int(raw.get('playlist_index')) if isinstance(raw, dict) else None
            if index is not None and index != previous + 1:
                partial = True
            previous = max(previous + 1, index or 0)
            entries.append(_entry(raw, previous))
        declared = _positive_int(data.get('playlist_count'))
        if declared is not None and declared != len(entries):
            partial = True
        return {
            'playlist_id': key, 'source_url': f'https://music.youtube.com/playlist?list={key}',
            'title': text(data.get('title')) or '제목 없는 재생목록',
            'owner': text(data.get('channel')) or text(data.get('uploader')),
            'count': len(entries), 'reported_count': declared, 'partial': partial,
            'unavailable_count': sum(bool(item['unavailable_reason']) for item in entries),
            'items': entries,
        }
    finally:
        _SLOTS.release()
