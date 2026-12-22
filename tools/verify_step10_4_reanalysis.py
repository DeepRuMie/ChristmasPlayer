"""운영 음원 복사본과 별도 DB에서 실제 등록곡 재분석을 검증한다."""
import argparse
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from unittest.mock import patch

from backend import main, database_manager as dm, data_repository, cover_manager
from tools.verify_music_pipeline import call_api


def verify(song_id, root, report):
    # 운영 DB는 읽기 전용으로 열고 기존 파일은 복사만 한다.
    main.validate_delete_id(song_id, 'song_')
    source = Path(main.DB_PATH).resolve()
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        song = next((s for s in data_repository.load_songs(source, db)['songs'] if s['id'] == song_id), None)
    if song is None:
        raise ValueError('등록 음원 없음')
    original = main.get_playable_audio_path(song)
    digest = main._file_digest(original)
    audio = root / 'audio'
    audio.mkdir()
    copy_path = audio / original.name
    shutil.copy2(original, copy_path)
    if main._file_digest(copy_path) != digest:
        raise ValueError('복사 도중 원본 음원 변경')
    cover_source = cover_manager.cover_path(main.PROJECT_DIR, song_id)
    cover_copy = cover_manager.cover_path(root, song_id)
    if cover_source.is_file() and not cover_source.is_symlink():
        cover_copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cover_source, cover_copy)
    cover_before = cover_copy.read_bytes() if cover_copy.is_file() else None
    db_path = root / 'data' / 'christmas.db'
    dm.initialize_database(db_path)
    with dm.transaction(db_path) as db:
        data_repository.insert_song(db, song)
        db.execute("UPDATE id_counters SET last_id=? WHERE entity_type='song'", (int(song_id.split('_')[1]),))
    report.update(song_id=song_id, database=str(db_path), source_read_only=True)
    real_analyze = main.analyze_integrated
    def analyze(path):
        return real_analyze(path, work_parent=root / 'analysis_work')
    def api(method, path, payload=None, expected=200):
        status, data, _ = asyncio.run(call_api(main.app, method, path, payload))
        if status != expected:
            raise ValueError(f'HTTP {status} ({path})')
        return data
    def rows():
        with dm.transaction(db_path, immediate=False) as db:
            return {name: [tuple(r) for r in db.execute(f'SELECT * FROM {name}')]
                    for name in ('songs', 'requests', 'id_counters', 'playlist_songs', 'playback_items')}
    # 실제 GPU 분석 함수는 그대로 실행하고 다운로드만 금지한다.
    with patch.multiple(main, PROJECT_DIR=root, DB_PATH=db_path, AUDIO_DIR=audio,
                        active_auto_requests=set(), reanalysis_jobs={}, legacy_analysis_pins={},
                        analyze_integrated=analyze), patch.object(main, 'download_mp3', side_effect=AssertionError('재다운로드 금지')) as download:
        api('POST','/api/playlist/songs',{'song_id':song_id},201)
        settings = api('GET','/api/playback/settings')
        q = api('PATCH','/api/playback/settings',{'expected_revision':settings['state_revision'],'selected_mode':'A'})
        target = q['waiting'][0]
        q = api('POST','/api/playback/start',{'playback_id':target['playback_id'],'created_at':target['created_at']})
        before = rows()
        snapshot = api('GET','/api/playback/snapshot')
        old_current = snapshot['current_playback_song']
        accepted = api('POST',f'/api/songs/{song_id}/reanalyze',expected=202)
        status = api('GET',f'/api/songs/{song_id}/reanalyze')
        report['job'] = status
        if status['status'] != 'succeeded':
            report['result'] = 'reanalysis_failed'
            return 1
        new_song = api('GET',f'/api/songs/{song_id}')['song']
        after = api('GET','/api/playback/snapshot')
        checks = {'job_succeeded': accepted['job_id'] == status['job_id'],
                  'analysis_available': new_song['analysis']['analyzed'] is True,
                  'registered_rows_unchanged': rows() == before,
                  'current_session_pinned': after['current_playback_song'] == old_current,
                  'current_identity_unchanged': after['queue']['current']['playback_id'] == q['current']['playback_id'],
                  'audio_unchanged': main._file_digest(copy_path) == digest and main._file_digest(original) == digest,
                  'cover_unchanged': (cover_copy.read_bytes() if cover_copy.is_file() else None) == cover_before,
                  'no_download': not download.called}
        current = after['queue']['current']
        next_q = api('POST','/api/playback/next',{'expected_revision':after['queue']['state_revision'],
                       'playback_id':current['playback_id'],'created_at':current['created_at'],'natural':True})
        next_song = api('GET','/api/playback/snapshot')['current_playback_song']
        checks['next_session_new_analysis'] = (next_q['current']['playback_id'] != current['playback_id'] and
            all(next_song.get(key) == new_song.get(key) for key in ('analysis','highlight','playback_modes','playback_durations')))
        with dm.transaction(db_path, immediate=False) as db:
            checks['database_integrity'] = db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok' and not db.execute('PRAGMA foreign_key_check').fetchall()
            checks['schema_version_current'] = db.execute('PRAGMA user_version').fetchone()[0] == dm.SCHEMA_VERSION
        report['checks'] = checks
        report['old_analyzed_at'] = song['analysis']['analyzed_at']
        report['new_analyzed_at'] = new_song['analysis']['analyzed_at']
        report['result'] = 'reanalysis_passed' if all(checks.values()) else 'verification_failed'
        return 0 if all(checks.values()) else 1


def cli():
    parser = argparse.ArgumentParser(description='운영 DB와 음원을 변경하지 않는 실제 재분석 검증')
    parser.add_argument('--song-id', required=True, help='기존 등록 곡 ID')
    args = parser.parse_args()
    project = Path(__file__).resolve().parent.parent
    base = project / 'tests' / 'temp'
    if base.is_symlink() or base.resolve().parent != (project / 'tests').resolve():
        parser.error('테스트 경로가 올바르지 않습니다.')
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='step10_4_reanalysis_', dir=base))
    runtime = root / 'runtime_temp'; runtime.mkdir()
    tempfile.tempdir = str(runtime)
    for name in ('TMP','TEMP','TMPDIR'):
        os.environ[name] = str(runtime)
    report = {'test_type':'actual_local_audio_gpu', 'result':'not_completed'}
    print(f'격리 테스트 경로: {root}', flush=True)
    try:
        code = verify(args.song_id, root, report)
    except (Exception, KeyboardInterrupt) as error:
        report.update(result='execution_failed', error_type=type(error).__name__)
        code = 1
    finally:
        path = root / 'report.json'
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print(f'검증 결과: {report["result"]}\n보고서: {path}')
    return code


if __name__ == '__main__':
    raise SystemExit(cli())
