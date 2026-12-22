"""기존 JSON 데이터를 SQLite로 1회 이전하고 정합성을 검증함."""
import argparse
import json
import re
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

from backend.database_manager import PROJECT_DIR, SUPPORTED_VERSIONS, transaction

FILES = ('songs.json', 'requests.json', 'playlists.json', 'id_counters.json')
TABLE_COLUMNS = {
    'songs': ('song_id', 'title', 'artist', 'source_url', 'audio_filename', 'duration', 'audio_format', 'review_status'),
    'audio_analysis': ('song_id', 'analyzed', 'analyzed_at', 'bpm', 'energy', 'analysis_json', 'highlight_json', 'playback_modes_json', 'playback_durations_json'),
    'requests': ('request_id', 'title', 'artist', 'source_url', 'status', 'requested_at', 'completed_at', 'song_id', 'reserved_song_id', 'audio_filename'),
    'playlists': ('playlist_id', 'name', 'description', 'created_at', 'updated_at'),
    'playlist_songs': ('playlist_id', 'song_id', 'position', 'added_at'),
}
COUNTERS = ('request', 'song', 'playlist')


class MigrationError(ValueError):
    """데이터 이전을 안전하게 중단해야 하는 오류."""


class DryRunRollback(Exception):
    """사전 검증이 성공했을 때도 모든 쓰기를 취소하기 위한 신호."""


def reject_duplicate_keys(pairs):
    # 중복 키가 존재하는 JSON을 조용히 덮어쓰지 않음
    result = {}
    for key, value in pairs:
        if key in result:
            raise MigrationError(f'JSON 중복 키: {key}')
        result[key] = value
    return result


def reject_constant(value):
    raise MigrationError(f'유효하지 않은 JSON 숫자: {value}')


def check_fields(obj, required, optional=(), label='레코드'):
    # 매핑되지 않는 필드가 있다면 누락시키지 않고 중단함
    if not isinstance(obj, dict):
        raise MigrationError(f'{label}: 객체 형식이 아닙니다.')
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    if missing or extra:
        raise MigrationError(f'{label}: 누락 필드={sorted(missing)}, 미지원 필드={sorted(extra)}')


def text(value, label, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        raise MigrationError(f'{label}: 문자열 형식 오류')
    return value


def number(value, label, nullable=False):
    if value is None and nullable:
        return None
    if type(value) not in (int, float):
        raise MigrationError(f'{label}: 숫자 형식 오류')
    # 지수 표현의 오버플로 등 비유한 숫자도 차단함
    json.dumps(value, allow_nan=False)
    return value


def json_column(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def validate_id(value, kind, counters):
    if not isinstance(value, str) or not re.fullmatch(rf'{kind}_[0-9]{{4,}}', value):
        raise MigrationError(f'{kind} ID 형식 오류: {value!r}')
    if not 0 < int(value.split('_')[1]) <= counters[kind]:
        raise MigrationError(f'ID 카운터 범위 오류: {value}')
    return value


def validate_filename(value, sid):
    # 기존 파일명을 새로 생성하지 않고 Windows 경로 안전성만 검사함
    text(value, '음원 파일명')
    if (not value.startswith(sid + '_') or not value.lower().endswith('.mp3')
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)):
        raise MigrationError(f'음원 파일명 형식 오류: {value!r}')
    return value


def load_sources(data_dir):
    # 원본 바이트를 별도로 유지하여 백업 및 변경 여부 검사에 사용함
    raw = {name: (data_dir / name).read_bytes() for name in FILES}
    docs = {}
    for name, content in raw.items():
        doc = json.loads(content.decode('utf-8-sig'), object_pairs_hook=reject_duplicate_keys,
                         parse_constant=reject_constant)
        keys = ('version', *(f'last_{k}_id' for k in COUNTERS)) if name == 'id_counters.json' else ('version', Path(name).stem)
        check_fields(doc, keys, label=name)
        if type(doc['version']) is not int or doc['version'] != 1:
            raise MigrationError(f'{name}: 지원하지 않는 버전')
        if name != 'id_counters.json' and not isinstance(doc[Path(name).stem], list):
            raise MigrationError(f'{name}: 목록 형식 오류')
        docs[name] = doc
    return raw, docs


def make_rows(docs):
    # 기존 ID와 파일명을 유지하며 스키마에 맞게 필드를 분리함
    counters = {k: docs['id_counters.json'][f'last_{k}_id'] for k in COUNTERS}
    for k, value in counters.items():
        if type(value) is not int or not 0 <= value <= 2**63 - 1:
            raise MigrationError(f'ID 카운터 오류: {k}')
    rows = {table: [] for table in TABLE_COLUMNS}
    songs = set()
    filenames = set()
    for song in docs['songs.json']['songs']:
        check_fields(song, ('id', 'title', 'artist', 'source_url', 'audio', 'analysis', 'highlight', 'review_status'),
                     ('playback_modes', 'playback_durations'), '음원')
        sid = validate_id(song['id'], 'song', counters)
        audio = song['audio']
        check_fields(audio, ('filename', 'duration', 'format'), label=sid + ' audio')
        filename = validate_filename(audio['filename'], sid)
        if sid in songs or filename.casefold() in filenames:
            raise MigrationError(f'음원 ID 또는 파일명 중복: {sid}')
        songs.add(sid)
        filenames.add(filename.casefold())
        rows['songs'].append((sid, text(song['title'], 'title'), text(song['artist'], 'artist'),
                              text(song['source_url'], 'source_url', True), filename,
                              number(audio['duration'], 'duration', True), text(audio['format'], 'format'),
                              text(song['review_status'], 'review_status')))
        analysis = song['analysis']
        if not isinstance(analysis, dict) or not {'analyzed', 'analyzed_at', 'bpm', 'energy'} <= analysis.keys():
            raise MigrationError(f'{sid}: 분석 필수 필드 누락')
        if type(analysis['analyzed']) is not bool:
            raise MigrationError(f'{sid}: analyzed 불리언 형식 오류')
        extracted = {'analyzed', 'analyzed_at', 'bpm', 'energy'}
        remaining = {k: v for k, v in analysis.items() if k not in extracted}
        rows['audio_analysis'].append((sid, int(analysis['analyzed']),
            text(analysis['analyzed_at'], 'analyzed_at', True), number(analysis['bpm'], 'bpm', True),
            number(analysis['energy'], 'energy', True), json_column(remaining),
            json_column(song['highlight']),
            json_column(song['playback_modes']) if 'playback_modes' in song else None,
            json_column(song['playback_durations']) if 'playback_durations' in song else None))
    reserved_ids = set()
    request_ids = set()
    for req in docs['requests.json']['requests']:
        check_fields(req, ('request_id', 'title', 'artist', 'source_url', 'status', 'requested_at', 'completed_at', 'song_id'),
                     ('reserved_song_id', 'audio_filename'), '신청')
        rid = validate_id(req['request_id'], 'request', counters)
        if rid in request_ids:
            raise MigrationError(f'신청 ID 중복: {rid}')
        request_ids.add(rid)
        sid = req['song_id']
        reserved = req.get('reserved_song_id')
        filename = req.get('audio_filename')
        status = req['status']
        if status in ('importing', 'analyzing'):
            raise MigrationError(f'{rid}: 진행 중인 작업이 있습니다. 기존 서버에서 작업을 정리한 뒤 다시 실행하세요.')
        if status not in ('received', 'waiting_audio', 'registered'):
            raise MigrationError(f'{rid}: 신청 상태 오류: {status}')
        if status == 'registered':
            if not isinstance(sid, str) or sid not in songs or reserved is not None or filename is not None or req['completed_at'] is None:
                raise MigrationError(f'{rid}: 등록 완료 상태의 연결 또는 예약 정보 오류')
        elif sid is not None or req['completed_at'] is not None:
            raise MigrationError(f'{rid}: 미등록 상태의 연결 정보 오류')
        if status == 'received' and (reserved is not None or filename is not None):
            raise MigrationError(f'{rid}: 접수 상태의 예약 정보 오류')
        if (reserved is None) != (filename is None):
            raise MigrationError(f'{rid}: 예약 ID와 파일명 중 하나가 누락됨')
        if reserved is not None:
            validate_id(reserved, 'song', counters)
            validate_filename(filename, reserved)
            if reserved in songs or reserved in reserved_ids or filename.casefold() in filenames:
                raise MigrationError(f'{rid}: 예약 ID 또는 파일명 충돌')
            reserved_ids.add(reserved)
            filenames.add(filename.casefold())
        rows['requests'].append((rid, text(req['title'], 'title'), text(req['artist'], 'artist'),
            text(req['source_url'], 'source_url'), status, text(req['requested_at'], 'requested_at'),
            text(req['completed_at'], 'completed_at', True), sid, reserved, filename))
    playlist_ids = set()
    for playlist in docs['playlists.json']['playlists']:
        # 실제 기존 목록은 비어 있음. 비어 있지 않은 경우 아래 지원 형식만 이전함
        check_fields(playlist, ('id', 'name', 'created_at', 'updated_at', 'song_ids'), ('description',), '플레이리스트')
        pid = validate_id(playlist['id'], 'playlist', counters)
        if pid in playlist_ids:
            raise MigrationError(f'플레이리스트 ID 중복: {pid}')
        playlist_ids.add(pid)
        created = text(playlist['created_at'], 'created_at')
        updated = text(playlist['updated_at'], 'updated_at')
        rows['playlists'].append((pid, text(playlist['name'], 'name'), text(playlist.get('description'), 'description', True), created, updated))
        if not isinstance(playlist['song_ids'], list):
            raise MigrationError(f'{pid}: song_ids 목록 형식 오류')
        seen_songs = set()
        for position, sid in enumerate(playlist['song_ids'], 1):
            if not isinstance(sid, str) or sid not in songs:
                raise MigrationError(f'{pid}: 존재하지 않는 수록곡: {sid}')
            if sid in seen_songs:
                raise MigrationError(f'{pid}: 중복 수록곡: {sid}')
            seen_songs.add(sid)
            # 기존 수록곡별 추가 시각은 없으므로 플레이리스트 수정 시각을 대체값으로 사용함
            rows['playlist_songs'].append((pid, sid, position, updated))
    return rows, counters


def ensure_sources_unchanged(data_dir, raw):
    if any((data_dir / name).read_bytes() != content for name, content in raw.items()):
        raise MigrationError('이전 중 원본 JSON이 변경되었습니다. 서버를 종료한 뒤 다시 실행하세요.')


def verify_target(db, rows, counters):
    # 테이블별 전체 필드 및 참조 무결성을 검증함
    for table, columns in TABLE_COLUMNS.items():
        actual = [tuple(r) for r in db.execute(f'SELECT {", ".join(columns)} FROM {table}')]
        # SQLite REAL 컬럼의 정수→실수 변환은 동일한 숫자값으로 간주함
        if Counter(actual) != Counter(rows[table]):
            raise MigrationError(f'{table}: 이전 전후 데이터 불일치')
    if dict(db.execute('SELECT entity_type, last_id FROM id_counters')) != counters:
        raise MigrationError('ID 카운터 이전 결과 불일치')
    if db.execute('SELECT count(*) FROM playback_items').fetchone()[0] != 0:
        raise MigrationError('재생 테이블 초기 상태 오류')
    if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise MigrationError('외래 키 검증 실패')
    if [r[0] for r in db.execute('PRAGMA integrity_check')] != ['ok']:
        raise MigrationError('SQLite 무결성 검증 실패')


def migrate(data_dir, db_path, *, dry_run=False, backup_root=None):
    data_dir, db_path = Path(data_dir), Path(db_path)
    if not db_path.is_file():
        raise MigrationError('대상 DB가 없습니다. STEP 03 초기화를 먼저 실행하세요.')
    if db_path.resolve() in {(data_dir / name).resolve() for name in FILES}:
        raise MigrationError('대상 DB가 원본 JSON과 동일합니다.')
    raw, docs = load_sources(data_dir)
    rows, counters = make_rows(docs)
    result = {'counts': {**{k: len(v) for k, v in rows.items()}, 'playback_items': 0, 'id_counters': 3},
              'counters': counters, 'backup': None, 'dry_run': dry_run}
    try:
        with transaction(db_path) as db:
            if db.execute('PRAGMA user_version').fetchone()[0] not in SUPPORTED_VERSIONS:
                raise MigrationError('대상 DB 스키마 버전이 올바르지 않습니다.')
            for table in (*TABLE_COLUMNS, 'playback_items'):
                if db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]:
                    raise MigrationError(f'대상 DB가 비어 있지 않습니다: {table}. 덮어쓰지 않습니다.')
            if dict(db.execute('SELECT entity_type, last_id FROM id_counters')) != dict.fromkeys(COUNTERS, 0):
                raise MigrationError('대상 DB 카운터가 초기 상태가 아닙니다. 덮어쓰지 않습니다.')
            # 외래 키 참조 순서에 맞춰 이전함. 모든 SQL은 하나의 트랜잭션에서 실행함
            for table, columns in TABLE_COLUMNS.items():
                placeholders = ', '.join('?' for _ in columns)
                db.executemany(f'INSERT INTO {table} ({", ".join(columns)}) VALUES ({placeholders})', rows[table])
            db.executemany('UPDATE id_counters SET last_id = ? WHERE entity_type = ?', [(v, k) for k, v in counters.items()])
            verify_target(db, rows, counters)
            ensure_sources_unchanged(data_dir, raw)
            if dry_run:
                raise DryRunRollback()
            # 원본과 동일한 바이트를 프로젝트 외부의 별도 폴더에 저장함
            root = Path(backup_root) if backup_root is not None else PROJECT_DIR.parent / (PROJECT_DIR.name + '_migration_backups')
            root.mkdir(parents=True, exist_ok=True)
            backup = Path(tempfile.mkdtemp(prefix='json_', dir=root))
            for name, content in raw.items():
                (backup / name).write_bytes(content)
                if (backup / name).read_bytes() != content:
                    raise MigrationError(f'백업 검증 실패: {name}')
            result['backup'] = backup
            ensure_sources_unchanged(data_dir, raw)
    except DryRunRollback:
        pass
    return result


def main():
    parser = argparse.ArgumentParser(description='기존 JSON을 빈 SQLite DB로 이전합니다. 서버 종료 후 실행하세요.')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--dry-run', action='store_true', help='실제 SQL 검증 후 롤백')
    modes.add_argument('--apply', action='store_true', help='검증 후 백업 및 DB 반영')
    args = parser.parse_args()
    try:
        result = migrate(PROJECT_DIR / 'data', PROJECT_DIR / 'data' / 'christmas.db', dry_run=args.dry_run)
    except (OSError, ValueError, TypeError, OverflowError, sqlite3.Error) as error:
        print(f'마이그레이션 중단: {error}')
        return 1
    print('사전 검증 완료 (DB 변경사항 롤백)' if args.dry_run else '마이그레이션 완료 (DB 반영)')
    for table, count in result['counts'].items():
        print(f'{table}: {count}행')
    for kind, value in result['counters'].items():
        print(f'{kind}: {value} / 다음 ID: {kind}_{value + 1:04d}')
    if result['backup'] is not None:
        print(f'JSON 원본 백업: {result["backup"]}')
    print('전체 필드 비교 및 SQLite 무결성 검증 통과')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
