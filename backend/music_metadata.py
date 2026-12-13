"""유튜브 검색 및 영상 메타데이터 조회. 음원 파일과 DB를 변경하지 않는다."""
import html
import os
import re
import subprocess
from urllib.parse import parse_qs, urlsplit

import requests

from backend import cover_manager, external_music_search
from backend.audio_downloader import normalize_youtube_url, UnsupportedAudioSource


class MusicLookupError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


BASE_URL = 'https://www.googleapis.com/youtube/v3/'
VIDEO_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')
# 영상 제목의 MV 표기 및 장시간·반복 재생 표기를 제외한다.
# 영문 표기는 단어 경계를 사용해 Christmas 같은 정상 곡명이 제외되지 않도록 한다.
MV_MARKER = re.compile(r'\[\s*mv\s*\]|\(\s*mv\s*\)', re.IGNORECASE)
REPEAT_MARKER = re.compile(r'시간|반복|(?<![a-z])(?:hours?|hrs?)(?![a-z])', re.IGNORECASE | re.ASCII)


# 검색 후보의 가수명 또는 채널명에 방송사 표기가 포함된 경우 제외한다.
BROADCASTER_MARKER = re.compile(r'KBS|MBC|SBS', re.IGNORECASE | re.ASCII)


def _has_mv_marker(row):
    # 기존 제목 필터를 유지하고, 가수명 및 채널명에 방송사 표기가 있는지도 검사한다.
    return (any(MV_MARKER.search(value) or REPEAT_MARKER.search(value)
                for key in ('title', 'video_title') if (value := _text(row.get(key))))
            or any(BROADCASTER_MARKER.search(_text(row.get(key)))
                   for key in ('artist', 'channel_name')))


def _query(endpoint, params):
    # 키는 서버 프로세스의 환경 변수에서만 읽으며 오류 응답에 포함하지 않는다.
    key = os.environ.get('YOUTUBE_API_KEY', '').strip()
    if not key:
        raise MusicLookupError(503, '음악 조회 API 키가 설정되지 않았습니다.')
    try:
        response = requests.get(BASE_URL + endpoint, params={**params, 'key': key},
                                timeout=(3, 8), allow_redirects=False)
    except requests.Timeout:
        raise MusicLookupError(504, '음악 조회 서버 응답 시간이 초과되었습니다.') from None
    except requests.RequestException:
        raise MusicLookupError(502, '음악 조회 서버 연결에 실패했습니다.') from None
    if response.status_code != 200:
        try:
            reasons = {entry.get('reason') for entry in response.json().get('error', {}).get('errors', [])}
        except (ValueError, TypeError, AttributeError):
            reasons = set()
        if response.status_code == 429 or reasons & {'quotaExceeded', 'dailyLimitExceeded', 'rateLimitExceeded', 'userRateLimitExceeded'}:
            raise MusicLookupError(429, '음악 조회 API 호출 한도를 초과했습니다.')
        if response.status_code in (401, 403) or reasons & {'keyInvalid', 'accessNotConfigured'}:
            raise MusicLookupError(503, '음악 조회 API의 서버 설정을 확인해야 합니다.')
        raise MusicLookupError(502, '음악 조회 서버에서 정상 응답을 받지 못했습니다.')
    try:
        items = response.json()['items']
        if not isinstance(items, list):
            raise ValueError
        return items
    except (ValueError, TypeError, KeyError):
        raise MusicLookupError(502, '음악 조회 응답 형식이 올바르지 않습니다.') from None


def _text(value):
    return html.unescape(value).strip() if isinstance(value, str) else ''


def _serialize(item, *, source_url=None):
    # 영상 제목/채널명은 음원 제목/가수명이 아닐 수 있으므로 추정값으로만 제공한다.
    if not isinstance(item, dict):
        raise MusicLookupError(502, '음악 조회 응답 형식이 올바르지 않습니다.')
    video_id = item.get('id')
    if isinstance(video_id, dict):
        video_id = video_id.get('videoId')
    snippet = item.get('snippet')
    if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id) or not isinstance(snippet, dict):
        raise MusicLookupError(502, '음악 조회 응답 형식이 올바르지 않습니다.')
    title, channel = _text(snippet.get('title')), _text(snippet.get('channelTitle'))
    artist = channel.removesuffix(' - Topic').strip()
    hints = []
    if channel.endswith(' - Topic'):
        hints.append('topic_channel_name')
    if re.search(r'official\s*(?:music\s*video|m\s*/?\s*v|audio|video)', title, re.I):
        hints.append('official_title_text')
    thumbnail = None
    thumbnails = snippet.get('thumbnails')
    if isinstance(thumbnails, dict):
        for name in ('maxres', 'standard', 'high', 'medium', 'default'):
            info = thumbnails.get(name)
            url = info.get('url') if isinstance(info, dict) else None
            if isinstance(url, str):
                try:
                    parsed = urlsplit(url)
                    if (parsed.scheme == 'https' and parsed.hostname in ('i.ytimg.com', 'img.youtube.com')
                            and parsed.username is None and parsed.password is None and parsed.port is None):
                        thumbnail = url
                        break
                except ValueError:
                    pass
    return {'video_id': video_id, 'title': title, 'artist': artist, 'channel_name': channel,
            'video_title': title, 'source_url': source_url or f'https://www.youtube.com/watch?v={video_id}',
            'thumbnail_url': thumbnail, 'metadata_status': 'inferred' if title and artist else 'incomplete',
            'official_hints': hints, 'official_verified': False, 'provider': 'youtube'}


def search_music(query, limit):
    # 기본은 기존 yt-dlp를 이용한 키 없는 조회. 공식 API는 명시적 선택 시에만 사용함.
    provider = os.environ.get('CHRISTMAS_MUSIC_SEARCH_PROVIDER', 'yt_dlp').strip().lower()
    if provider == 'yt_dlp':
        try:
            # 검색 엔진의 순위를 보존한다. 상세 조회는 후보 선택 이후에만 수행한다.
            enhanced_query = f'{query} "Provided to YouTube"'
            rows = external_music_search.fetch_ytdlp(enhanced_query, limit, exact_count=True)
            items, seen = [], set()
            for row in rows:
                video_id = row['video_id']
                if video_id in seen or _has_mv_marker(row):
                    continue
                seen.add(video_id)
                items.append({**row, 'source_url': f'https://music.youtube.com/watch?v={video_id}'})
                if len(items) >= limit:
                    break
        except external_music_search.SearchError as error:
            raise MusicLookupError(error.status, str(error)) from None
        return {'query': query, 'total': len(items), 'items': items}
    if provider != 'official':
        raise MusicLookupError(503, '음악 검색 공급자 설정이 올바르지 않습니다.')
    items = _query('search', {'part': 'snippet', 'type': 'video', 'videoCategoryId': '10',
                              'q': query, 'maxResults': limit, 'order': 'relevance'})
    serialized = [_serialize(item) for item in items]
    items = [row for row in serialized if not _has_mv_marker(row)]
    return {'query': query, 'total': len(items), 'items': items}


def lookup_metadata(url):
    # 검색 API와 분리: URL 조회에서는 공식 API 키나 검색 서비스를 사용하지 않음
    try:
        normalized = normalize_youtube_url(url.strip())
    except (UnsupportedAudioSource, AttributeError):
        raise MusicLookupError(400, '유튜브 또는 유튜브 뮤직의 개별 영상 URL만 지원합니다.') from None
    video_id = parse_qs(urlsplit(normalized).query)['v'][0]
    try:
        metadata = cover_manager.get_metadata(normalized)
    except cover_manager.MetadataUnavailable:
        raise MusicLookupError(404, '해당 영상의 메타데이터를 찾을 수 없습니다.') from None
    except cover_manager.MetadataDependencyError:
        raise MusicLookupError(503, '서버 가상환경의 yt-dlp 설치를 확인해 주세요.') from None
    except subprocess.TimeoutExpired:
        raise MusicLookupError(504, '음악 조회 서버 응답 시간이 초과되었습니다.') from None
    except (cover_manager.CoverError, ValueError, OSError, subprocess.SubprocessError):
        raise MusicLookupError(502, '영상 메타데이터 조회에 실패했습니다.') from None
    if (not isinstance(metadata, dict) or metadata.get('id') != video_id
            or metadata.get('_type') not in (None, 'video') or 'entries' in metadata):
        raise MusicLookupError(502, '음악 조회 응답 형식이 올바르지 않습니다.')

    # 제목과 가수는 구조화된 음원 정보를 우선하되 채널명은 추정값으로만 사용함
    track, video_title = _text(metadata.get('track')), _text(metadata.get('title'))
    channel = _text(metadata.get('channel'))
    artists = metadata.get('artists')
    names = list(dict.fromkeys(name for value in artists if (name := _text(value)))) if isinstance(artists, list) else []
    artist = _text(metadata.get('artist'))
    channel_artist = channel.removesuffix(' - Topic').strip()
    album = _text(metadata.get('album'))
    title_source = 'track' if track else 'title' if video_title else 'unknown'
    artist_source = 'artists' if names else 'artist' if artist else 'channel' if channel_artist else 'unknown'
    hints = []
    if channel.endswith(' - Topic'):
        hints.append('topic_channel_name')
    if re.search(r'official\s*(?:music\s*video|m\s*/?\s*v|audio|video)', video_title, re.I):
        hints.append('official_title_text')
    thumbnails = cover_manager.metadata_thumbnail_urls(metadata)
    # 기존 응답의 필드 및 상태 열거값 유지. 실제 정보 출처와 앨범명만 부가 제공함
    return {'video_id': video_id, 'title': track or video_title or '제목 미상',
            'artist': ', '.join(names) or artist or channel_artist or '아티스트 미상',
            'channel_name': channel, 'video_title': video_title, 'source_url': normalized,
            'thumbnail_url': thumbnails[0] if thumbnails else None,
            'metadata_status': 'incomplete' if 'unknown' in (title_source, artist_source) else 'inferred',
            'official_hints': hints, 'official_verified': False, 'provider': 'youtube',
            'album': album or '앨범 미상',
            'metadata_sources': {'title': title_source, 'artist': artist_source,
                                 'album': 'album' if album else 'unknown'}}
