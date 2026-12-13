"""외부 음악 검색 후보의 조회 및 정렬. 다운로드·DB 접근은 수행하지 않는다."""
import html
import json
import math
import os
import re
import subprocess
import sys
import unicodedata

from backend import cover_manager

VIDEO_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')
# 유형은 추정값이며 공식 음원 여부 또는 이용 권한을 인증하지 않는다.
LOW_TYPES = (
    ('dance', r'\bdance\s*(?:practice|performance)\b|안무|댄스|choreography'),
    ('lyrics', r'\blyrics?\b|가사|가사영상|lyric\s*video'),
    ('performance', r'\blive\b|\bfancam\b|직캠|라이브|무대|방송|음악중심|뮤직뱅크|인기가요|엠카운트다운'),
    ('cover', r'\bcover\b|커버'),
    ('version', r'\bremix\b|\bremake\b|리믹스|리메이크|sped\s*up|slowed|노래방|karaoke|instrumental'),
)
AUDIO = re.compile(r'\bofficial\s*audio\b|\bprovided\s+to\s+youtube\b', re.I)
MV = re.compile(r'\bofficial\s*(?:music\s*video|m\s*/?\s*v|video)\b|\bmv\b|뮤직비디오', re.I)


class SearchError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def text(value):
    return html.unescape(value).strip() if isinstance(value, str) else ''


def artist_names(value):
    if not isinstance(value, list):
        return ''
    return ', '.join(dict.fromkeys(name for row in value if (name := text(row.get('name') if isinstance(row, dict) else row))))


def seconds(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return value
    if isinstance(value, str) and re.fullmatch(r'\d{1,4}(?::\d{2}){1,2}', value):
        parts = [int(x) for x in value.split(':')]
        if all(x < 60 for x in parts[1:]):
            return sum(x * 60 ** i for i, x in enumerate(reversed(parts))) or None
    return None


def thumbnail(row):
    urls = cover_manager.metadata_thumbnail_urls(row)
    return urls[0] if urls else None


def classify(title, channel, structured=False):
    for kind, pattern in LOW_TYPES:
        if re.search(pattern, title, re.I):
            return kind
    if structured or channel.casefold().endswith(' - topic') or AUDIO.search(title):
        return 'audio'
    if MV.search(title):
        return 'music_video'
    return 'video'


def video_candidate(row):
    if not isinstance(row, dict):
        return None
    vid = row.get('id')
    if not isinstance(vid, str) or not VIDEO_ID.fullmatch(vid):
        return None
    if row.get('_type') not in (None, 'video', 'url', 'url_transparent') or row.get('ie_key') not in (None, 'Youtube'):
        return None
    if (row.get('live_status') in ('is_live', 'is_upcoming') or row.get('is_live') is True
            or row.get('availability') in ('private', 'premium_only', 'subscriber_only', 'needs_auth')):
        return None
    title = text(row.get('title'))
    if not title or title in ('[Private video]', '[Deleted video]'):
        return None
    channel = text(row.get('channel')) or text(row.get('uploader'))
    track = text(row.get('track'))
    artist = artist_names(row.get('artists')) or text(row.get('artist')) or channel.removesuffix(' - Topic').strip()
    kind = classify(title, channel, bool(track and row.get('artists')))
    hints = []
    if channel.casefold().endswith(' - topic'):
        hints.append('topic_channel_name')
    if AUDIO.search(title) or MV.search(title):
        hints.append('official_title_text')
    return {'video_id': vid, 'title': track or title, 'artist': artist, 'channel_name': channel,
            'video_title': title, 'source_url': f'https://www.youtube.com/watch?v={vid}',
            'thumbnail_url': thumbnail(row), 'metadata_status': 'inferred' if artist else 'incomplete',
            'official_hints': hints, 'official_verified': False, 'provider': 'youtube',
            'album': text(row.get('album')) or None, 'duration': seconds(row.get('duration')),
            'media_type': kind, 'search_source': 'yt_dlp'}


def album_candidate(track, album):
    # 실험용 앨범 응답을 동일한 검색 결과 규격으로 변환한다.
    if not isinstance(track, dict) or not isinstance(album, dict):
        return None
    vid = track.get('videoId')
    title = text(track.get('title'))
    if not isinstance(vid, str) or not VIDEO_ID.fullmatch(vid) or not title or track.get('isAvailable') is False:
        return None
    artist = artist_names(track.get('artists')) or artist_names(album.get('artists'))
    kind = classify(title, '', True)
    return {'video_id': vid, 'title': title, 'artist': artist, 'channel_name': '',
            'video_title': title, 'source_url': f'https://music.youtube.com/watch?v={vid}',
            'thumbnail_url': thumbnail(track) or thumbnail(album),
            'metadata_status': 'inferred' if artist else 'incomplete',
            'official_hints': ['album_track'], 'official_verified': False, 'provider': 'youtube',
            'album': text(album.get('title')) or None,
            'duration': seconds(track.get('duration_seconds')) or seconds(track.get('duration')),
            'media_type': kind, 'search_source': 'ytmusic_album'}


def tokens(value):
    # 비교 전용 정규화. 원본 곡명과 가수명은 절대 수정하지 않는다.
    return re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', value).casefold(), re.UNICODE)


def rank(query, candidates, limit):
    terms = list(dict.fromkeys(tokens(query)))
    requested = {kind for kind, pattern in LOW_TYPES if re.search(pattern, query, re.I)}
    weights = {'audio': 4, 'music_video': 3, 'video': 2, 'cover': 0, 'version': 0, 'performance': -2, 'lyrics': -3, 'dance': -4}

    def score(row):
        # 제목/가수 일치도를 앨범명보다 우선하고 명시적으로 요청한 버전은 감점하지 않는다.
        core = ''.join(tokens(row['title'] + ' ' + row['artist']))
        extra = ''.join(tokens((row.get('album') or '') + ' ' + row.get('channel_name', '')))
        hits = sum(term in core for term in terms)
        album_hits = sum(term not in core and term in extra for term in terms)
        kind = row.get('media_type', 'video')
        kind_weight = 5 if kind in requested else weights.get(kind, 0)
        return (hits, album_hits, kind_weight, row.get('search_source') == 'ytmusic_album')

    # 같은 영상 ID만 중복 제거. 같은 제목/가수라도 ID가 다른 버전은 유지한다.
    ordered = sorted((row for row in candidates if row), key=score, reverse=True)
    seen = set()
    result = []
    for row in ordered:
        if row['video_id'] not in seen:
            seen.add(row['video_id'])
            result.append(row)
            if len(result) >= limit:
                break
    return result


def fetch_ytdlp(query, limit, *, exact_count=False):
    # 검색 전용 추출: 개별 영상 재조회와 음원 다운로드 없이 후보만 수집한다.
    # 기존 호출의 여유 후보 수는 유지하고 새 검색 방식에서만 정확한 수를 요청한다.
    count = limit if exact_count else min(50, max(15, limit * 3))
    command = [sys.executable, '-m', 'yt_dlp', '--ignore-config', '--flat-playlist',
               '--simulate', '--skip-download', '--no-cache-dir', '--dump-single-json',
               '--no-warnings', '--socket-timeout', '4', '--retries', '0', '--extractor-retries', '0',
               '--', f'ytsearch{count}:{query}']
    try:
        result = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace',
                                timeout=12, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    except subprocess.TimeoutExpired:
        raise SearchError(504, '음악 검색 응답 시간이 초과되었습니다. URL 입력을 이용해 주세요.') from None
    except (OSError, subprocess.SubprocessError):
        raise SearchError(503, '음악 검색 실행 환경을 확인해 주세요.') from None
    if result.returncode:
        err = (result.stderr or '').lower()
        if 'no module named yt_dlp' in err:
            raise SearchError(503, '서버 가상환경의 yt-dlp 설치를 확인해 주세요.')
        if 'http error 429' in err or 'too many requests' in err:
            raise SearchError(429, '음악 검색 요청이 제한되었습니다. 잠시 후 다시 시도해 주세요.')
        raise SearchError(502, '외부 음악 검색에 실패했습니다. URL 입력을 이용해 주세요.')
    try:
        payload = json.loads(result.stdout)
        entries = payload['entries']
        if not isinstance(entries, list):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise SearchError(502, '음악 검색 응답 형식이 올바르지 않습니다.') from None
    rows = [candidate for row in entries if (candidate := video_candidate(row)) is not None]
    if entries and not any(isinstance(row, dict) and isinstance(row.get('id'), str) and VIDEO_ID.fullmatch(row['id']) for row in entries):
        raise SearchError(502, '검색 결과에서 유효한 영상 정보를 확보하지 못했습니다.')
    return rows
