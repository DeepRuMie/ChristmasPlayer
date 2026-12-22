"""권한을 확보한 음원의 실제 외부 연동을 운영 DB와 분리하여 검증한다."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch


async def call_api(app, method, path, payload=None):
    # HTTP 서버를 별도 실행하지 않고 실제 FastAPI 라우터와 백그라운드 작업을 실행함
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else b''
    messages = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {'type': 'http.request', 'body': body, 'more_body': False}
        await asyncio.Event().wait()

    async def send(message):
        messages.append(message)

    scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'},
             'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path,
             'raw_path': path.encode(), 'query_string': b'', 'root_path': '',
             'headers': [(b'host', b'localhost')] + ([(b'content-type', b'application/json')] if body else []),
             'client': ('127.0.0.1', 12345), 'server': ('localhost', 80)}
    await app(scope, receive, send)
    start = next(item for item in messages if item['type'] == 'http.response.start')
    data = b''.join(item.get('body', b'') for item in messages if item['type'] == 'http.response.body')
    headers = dict(start['headers'])
    if b'application/json' in headers.get(b'content-type', b''):
        data = json.loads(data)
    return start['status'], data, headers


def run_verification(args, root, report):
    from backend import main, database_manager as dm, audio_importer, cover_manager
    from analyzer import analysis_pipeline

    db_path = root / 'data' / 'christmas.db'
    audio_dir = root / 'audio'
    audio_dir.mkdir()
    dm.initialize_database(db_path)
    report['database'] = str(db_path)
    real_download = main.download_mp3
    real_publish = main.publish_mp3
    real_analyze = main.analyze_integrated
    real_cover = main.ensure_registered_cover

    def stage(name, function, *a, **kw):
        print(f'[{name}] 실행', flush=True)
        report['stages'][name] = 'running'
        try:
            value = function(*a, **kw)
        except Exception as error:
            # 실제 서비스 원문이나 비밀정보를 결과 보고서에 그대로 기록하지 않음
            report['stages'][name] = {'status': 'failed', 'error_type': type(error).__name__}
            raise
        report['stages'][name] = 'passed'
        print(f'[{name}] 완료', flush=True)
        return value

    def download(*a, **kw):
        return stage('download_and_ffmpeg', real_download, *a, **kw)

    def publish(*a, **kw):
        result = stage('mp3_validation_and_save', real_publish, *a, **kw)
        report['mp3'] = result
        return result

    def analyze(path):
        # 기존 GPU 환경/모델을 그대로 사용하고 분석 부산물만 테스트 폴더로 지정함
        return stage('ai_analysis', real_analyze, path, work_parent=root / 'analysis_work')

    def cover(song):
        # 기존 커버 함수는 예외를 내부 처리하므로 실제 JPG 확보 여부를 추가 검사함
        stage('cover_attempt', real_cover, song)
        path = cover_manager.cover_path(root, song['id'])
        report['stages']['cover_image'] = 'passed' if cover_manager.read_cover(path) else 'default_fallback'

    def api(method, path, payload=None):
        return asyncio.run(call_api(main.app, method, path, payload))

    # 운영 경로만 독립 경로로 대체한다. 다운로드·변환·분석·등록 함수는 실제 실행한다.
    with patch.multiple(main, PROJECT_DIR=root, DB_PATH=db_path, AUDIO_DIR=audio_dir,
                        active_auto_requests=set(), download_mp3=download, publish_mp3=publish,
                        analyze_integrated=analyze, ensure_registered_cover=cover):
        status, meta, _ = api('POST', '/api/music/metadata', {'source_url': args.url})
        report['metadata_http_status'] = status
        report['metadata'] = meta
        with dm.transaction(db_path, immediate=False) as db:
            untouched = all(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0
                            for table in ('requests', 'songs', 'audio_analysis', 'playlists', 'playlist_songs', 'playback_items', 'playback_state'))
        report['stages']['metadata_read_only'] = 'passed' if untouched and not any(audio_dir.iterdir()) else 'failed'
        if status != 200 or report['stages']['metadata_read_only'] != 'passed':
            report['result'] = 'metadata_failed'
            print(f'메타데이터 조회 HTTP {status}: {meta}', flush=True)
            return 1
        report['stages']['metadata_lookup'] = 'passed'
        print(json.dumps(meta, ensure_ascii=False, indent=2), flush=True)
        if args.metadata_only:
            report['result'] = 'metadata_only_passed'
            return 0
        missing = [program for program in ('deno', 'ffmpeg', 'ffprobe') if shutil.which(program) is None]
        if not analysis_pipeline.AI_PYTHON.is_file():
            missing.append('.venv_structure/Scripts/python.exe')
        if missing:
            report['missing_dependencies'] = missing
            report['result'] = 'preflight_failed'
            print('기존 실행 환경 확인 필요: ' + ', '.join(missing))
            return 1
        title = input(f"곡명 [{meta['title']}]: ").strip() or meta['title']
        artist = input(f"가수명 [{meta['artist']}]: ").strip() or meta['artist']
        if not 1 <= len(title) <= 200 or len(artist) > 200:
            report['result'] = 'invalid_confirmed_metadata'
            print('곡명과 가수명은 최대 200자입니다.')
            return 1
        if input('다운로드 및 이용 권한이 있는 음원입니다. 실제 신청을 진행할까요? (y/N): ').strip().lower() != 'y':
            report['result'] = 'cancelled'
            return 2
        report['confirmed_metadata'] = {'title': title, 'artist': artist}
        # ASGI 호출이 반환될 때 기존 백그라운드 작업까지 종료되어 실제 등록 상태를 확인할 수 있음
        status, submitted, _ = api('POST', '/api/requests', {'title': title, 'artist': artist, 'source_url': meta['source_url']})
        report['request_http_status'] = status
        if status != 201:
            report['result'] = 'request_failed'
            report['request_response'] = submitted
            return 1
        rid = submitted['request']['request_id']
        report['request_id'] = rid
        status, records, _ = api('GET', '/api/requests')
        row = next((item for item in records['requests'] if item['request_id'] == rid), None) if status == 200 else None
        report['request'] = row
        if not row or row['status'] != 'registered' or not row.get('song_id'):
            report['result'] = 'registration_failed'
            print('음원 신청이 등록 완료 상태에 도달하지 못했습니다. 보고서를 확인해 주세요.')
            return 1
        sid = row['song_id']
        report['song_id'] = sid
        status, song_response, _ = api('GET', f'/api/songs/{sid}')
        song = song_response['song'] if status == 200 else {}
        playlist_status, playlist, _ = api('GET', '/api/playlist')
        queue_status, queue, _ = api('GET', '/api/playback/queue')
        cover_status, image, headers = api('GET', f'/api/songs/{sid}/cover')
        audio_status, audio_bytes, _ = api('GET', f'/api/songs/{sid}/audio')
        audio_path = audio_dir / song.get('audio', {}).get('filename', '')
        with dm.transaction(db_path, immediate=False) as db:
            integrity = db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            foreign_keys = not db.execute('PRAGMA foreign_key_check').fetchall()
            schema = db.execute('PRAGMA user_version').fetchone()[0]
            counts = {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                      for table in ('songs', 'requests', 'audio_analysis', 'playlist_songs', 'playback_items')}
        checks = {
            'registered_song': song.get('title') == title and song.get('artist') == artist,
            'actual_ai_analysis': report['stages'].get('ai_analysis') == 'passed' and song.get('analysis', {}).get('analyzed') is True,
            'mp3_available': audio_status == 200 and audio_path.is_file() and audio_path.read_bytes() == audio_bytes,
            'playlist_membership': playlist_status == 200 and playlist['playlist']['song_ids'] == [sid] and not playlist['pending_requests'],
            'waiting_queue': queue_status == 200 and [item['song_id'] for item in queue['waiting']] == [sid],
            'database_integrity': integrity and foreign_keys and schema == dm.SCHEMA_VERSION and all(value == 1 for value in counts.values()),
            'cover_response': cover_status == 200 and isinstance(image, bytes) and bool(image) and headers.get(b'content-type') in (b'image/jpeg', b'image/svg+xml'),
        }
        report['checks'] = checks
        report['table_counts'] = counts
        report['schema_version'] = schema
        report['cover_content_type'] = headers.get(b'content-type', b'').decode('ascii', errors='replace')
        if checks['mp3_available']:
            report['verified_mp3'] = audio_importer.validate_mp3(audio_path)
        if not all(checks.values()):
            report['result'] = 'post_registration_check_failed'
            return 1
        if report['stages'].get('cover_image') != 'passed' or report['cover_content_type'] != 'image/jpeg':
            report['result'] = 'registered_with_default_cover'
            return 2
        report['result'] = 'full_pipeline_passed'
        return 0


def main():
    parser = argparse.ArgumentParser(description='격리된 DB에서 음악 URL의 실제 백엔드 연동 검증')
    parser.add_argument('--url', required=True, help='유튜브 또는 유튜브 뮤직 개별 영상 URL')
    parser.add_argument('--metadata-only', action='store_true', help='다운로드 없이 URL 정보 조회만 검증')
    parser.add_argument('--confirm-authorized', action='store_true', help='다운로드 및 이용 권한이 있는 콘텐츠임을 확인')
    args = parser.parse_args()
    if not args.metadata_only and not args.confirm_authorized:
        parser.error('실제 음원 확보에는 --confirm-authorized 옵션이 필요합니다.')
    project = Path(__file__).resolve().parent.parent
    base = project / 'tests' / 'temp'
    if base.is_symlink() or base.resolve().parent != (project / 'tests').resolve():
        parser.error('테스트 임시 경로가 올바르지 않습니다.')
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='live_pipeline_', dir=base))
    runtime_temp = root / 'runtime_temp'
    runtime_temp.mkdir()
    tempfile.tempdir = str(runtime_temp)
    for name in ('TMP', 'TEMP', 'TMPDIR'):
        os.environ[name] = str(runtime_temp)
    # 이 검증 프로세스에서만 공식 키를 제거하며 사용자 환경이나 .env 파일은 수정하지 않음
    os.environ.pop('YOUTUBE_API_KEY', None)
    report = {'test_type': 'actual_external_service', 'api_key_present': False, 'stages': {}, 'result': 'not_completed'}
    print(f'격리 테스트 경로: {root}', flush=True)
    try:
        code = run_verification(args, root, report)
    except (Exception, KeyboardInterrupt) as error:
        report['result'] = 'execution_failed'
        report['error_type'] = type(error).__name__
        code = 1
        print(f'검증 중단: {type(error).__name__}', file=sys.stderr)
    finally:
        path = root / 'report.json'
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'검증 결과: {report["result"]}\n보고서: {path}', flush=True)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
