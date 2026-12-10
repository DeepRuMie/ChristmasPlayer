"""TEST 07: 실험 가상환경에서만 실행하는 앨범 수록곡 조회 도구."""
import argparse
import json
import sys
import time


def probe(query, max_albums=3):
    from ytmusicapi import YTMusic
    start = time.monotonic()
    client = YTMusic(language='ko')
    found = client.search(query, filter='albums', limit=max_albums)
    search_seconds = time.monotonic() - start
    rows, seen = [], set()
    for entry in found:
        bid = entry.get('browseId') if isinstance(entry, dict) else None
        if not isinstance(bid, str) or not bid.startswith('MPRE') or bid in seen:
            continue
        seen.add(bid)
        tick = time.monotonic()
        try:
            album = client.get_album(bid)
            # 필요한 정보만 반환하며 인증값, 원본 서비스 응답 전체는 저장하지 않는다.
            tracks = album.get('tracks', [])
            if not isinstance(tracks, list):
                raise ValueError('수록곡 형식 오류')
            rows.append({'browseId': bid, 'title': album.get('title'), 'artists': album.get('artists'),
                         'thumbnails': album.get('thumbnails'), 'seconds': round(time.monotonic()-tick, 3),
                         'tracks': [{k: t.get(k) for k in ('videoId','title','artists','duration','duration_seconds','isAvailable','thumbnails')} for t in tracks if isinstance(t, dict)]})
        except Exception as exc:
            rows.append({'browseId': bid, 'title': entry.get('title'), 'error_type': type(exc).__name__, 'seconds': round(time.monotonic()-tick, 3)})
        if len(rows) >= max_albums:
            break
    return {'query': query, 'album_search_seconds': round(search_seconds, 3), 'albums': rows,
            'seconds': round(time.monotonic()-start, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--query', required=True)
    parser.add_argument('--max-albums', type=int, default=3, choices=range(1, 6))
    args = parser.parse_args()
    try:
        result = probe(args.query, args.max_albums)
    except Exception as exc:
        result = {'query': args.query, 'error_type': type(exc).__name__}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return int('error_type' in result)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
