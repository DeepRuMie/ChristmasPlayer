"""실제 검색만 검증한다. 음원·DB·FastAPI 운영 서버에는 접근하지 않는다."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from backend import external_music_search as search

# 앞선 실험의 목표 ID는 사용자가 이미 확인한 값만 지정한다.
CASES = [
    ('TWICE Merry & Happy', 'c_29BVsBMFg'),
    ('성시경 Winter Wonderland', '-O4xP6eMcvE'),
    ('SG워너비 Must Have Love', None),
    ('TWICE TT', None),
    ('아이유 밤편지', None),
    ('크리스마스니까', 'Mur4L2B2lwE'),
    ('성시경', None),
    ('Last Christmas Wham', None),
    ('Last Christmas cover', None),
]


def run_ytdlp(query, limit):
    started = time.monotonic()
    try:
        rows = search.fetch_ytdlp(query, limit)
        return {'status': 'returned', 'seconds': round(time.monotonic()-started, 3), 'candidates': rows}
    except search.SearchError as exc:
        return {'status': 'error', 'http_status': exc.status, 'message': str(exc), 'seconds': round(time.monotonic()-started, 3), 'candidates': []}


def run_album(query, python, max_albums, root):
    if not python:
        return {'status': 'not_requested', 'candidates': []}
    started = time.monotonic()
    try:
        p = subprocess.run([str(python), '-m', 'tools.probe_ytmusic_albums', '--query', query, '--max-albums', str(max_albums)],
                           cwd=root, capture_output=True, encoding='utf-8', errors='replace', timeout=15,
                           env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        data = json.loads(p.stdout)
        if p.returncode or not isinstance(data, dict) or 'error_type' in data:
            return {'status': 'error', 'error_type': data.get('error_type','ProcessError') if isinstance(data,dict) else 'ResponseError',
                    'seconds': round(time.monotonic()-started, 3), 'candidates': []}
        rows = [row for album in data['albums'] for t in album.get('tracks', []) if (row := search.album_candidate(t, album)) is not None]
        return {'status': 'returned' if not any('error_type' in a for a in data['albums']) else 'partial',
                'seconds': round(time.monotonic()-started, 3), 'details': data, 'candidates': rows}
    except (subprocess.TimeoutExpired, OSError, ValueError, TypeError, KeyError) as exc:
        return {'status': 'error', 'error_type': type(exc).__name__, 'seconds': round(time.monotonic()-started, 3), 'candidates': []}


def summarize(query, rows, limit, target):
    items = search.rank(query, rows, limit)
    ids = [r['video_id'] for r in items]
    return {'total': len(items), 'known_id_rank': ids.index(target)+1 if target in ids else None,
            'target_in_candidates': any(r['video_id'] == target for r in rows) if target else None,
            'items': items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--query', action='append', help='생략하면 기본 실험 목록을 검증함')
    parser.add_argument('--album-python', type=Path, help='별도 ytmusicapi 실험 가상환경 Python 실행 파일')
    parser.add_argument('--max-albums', type=int, default=3, choices=range(1, 6))
    parser.add_argument('--limit', type=int, default=10, choices=range(1, 26))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    base = root / 'tests' / 'temp'
    if base.is_symlink() or base.resolve().parent != (root / 'tests').resolve():
        raise RuntimeError('테스트 임시 경로 오류')
    base.mkdir(parents=True, exist_ok=True)
    if args.album_python:
        args.album_python = args.album_python.resolve()
        if not args.album_python.is_file():
            parser.error('실험 가상환경 Python 파일이 없습니다.')
    path = Path(tempfile.mkdtemp(prefix='external_music_search_', dir=base)) / 'report.json'
    for name in ('TMP', 'TEMP', 'TMPDIR'):
        os.environ[name] = str(path.parent)
    tempfile.tempdir = str(path.parent)
    cases = [(q, dict(CASES).get(q)) for q in args.query] if args.query else CASES
    report = {'test_type': 'actual_external_search', 'download': False, 'database_access': False,
              'cases': [], 'note': 'known_id_rank는 사용자 확인 영상 ID의 순위이며, 그 외 결과는 수동 확인 필요'}
    for query, target in cases:
        # 두 공급자 비교 시 병렬로 조회하되 각 공급자의 실패는 분리한다.
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(run_ytdlp, query, args.limit)
            b = pool.submit(run_album, query, args.album_python, args.max_albums, root)
            video, album = a.result(), b.result()
        row = {'query': query, 'known_video_id': target, 'yt_dlp': video, 'ytmusic_album': album,
               'combined_seconds': round(time.monotonic()-started, 3),
               'yt_dlp_ranked': summarize(query, video['candidates'], args.limit, target),
               'album_ranked': summarize(query, album['candidates'], args.limit, target),
               'combined_ranked': summarize(query, album['candidates']+video['candidates'], args.limit, target)}
        for provider, ranked in ((video, row['yt_dlp_ranked']), (album, row['album_ranked'])):
            if provider['status'] not in ('returned', 'partial'):
                ranked['target_in_candidates'] = None
        if video['status'] != 'returned' and album['status'] not in ('returned', 'partial'):
            row['combined_ranked']['target_in_candidates'] = None
        report['cases'].append(row)
        print(f"{query}: yt-dlp={video['status']} ({video['seconds']}초), 앨범={album['status']}, "
              f"상위 후보={row['combined_ranked']['total']}, 목표 ID 순위={row['combined_ranked']['known_id_rank']}", flush=True)
        # 중단되어도 완료된 실험 기록을 보존한다.
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        time.sleep(0.5)
    print(f'보고서: {path}')
    return 0 if any(c['yt_dlp']['status']=='returned' or c['ytmusic_album']['status'] in ('returned','partial') for c in report['cases']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
