"""SQLite 연결, 스키마 초기화 및 ID 발급 관리."""
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_DIR / 'data' / 'christmas.db'
SCHEMA_VERSION = 6
SUPPORTED_VERSIONS = (5, SCHEMA_VERSION)

# 기존 버전 5의 전환은 백업 및 복제 검사를 마친 별도 도구에서만 허용한다.
V6_EXTENSIONS = (
    """CREATE TABLE audio_fingerprints (
        song_id TEXT PRIMARY KEY NOT NULL REFERENCES songs(song_id) ON DELETE CASCADE,
        algorithm TEXT NOT NULL, file_sha256 TEXT NOT NULL CHECK(length(file_sha256)=64),
        file_size INTEGER NOT NULL CHECK(file_size>0), file_mtime_ns INTEGER NOT NULL,
        duration REAL NOT NULL CHECK(duration>0), fingerprint BLOB NOT NULL
        CHECK(length(fingerprint)>0 AND length(fingerprint)%4=0),
        imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    "CREATE INDEX idx_fp_sha256 ON audio_fingerprints(file_sha256)",
    """CREATE TABLE song_sources (
        video_id TEXT PRIMARY KEY NOT NULL CHECK(length(video_id)=11 AND video_id NOT GLOB '*[^a-zA-Z0-9_-]*'),
        song_id TEXT NOT NULL REFERENCES songs(song_id) ON DELETE CASCADE,
        source_url TEXT NOT NULL, method TEXT NOT NULL CHECK(method IN ('original','confirmed','exact_file')),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    "CREATE INDEX idx_sources_song ON song_sources(song_id)",
    "CREATE UNIQUE INDEX idx_original_source ON song_sources(song_id) WHERE method='original'",
    """CREATE TABLE duplicate_decisions (
        decision_id INTEGER PRIMARY KEY, request_id TEXT REFERENCES requests(request_id) ON DELETE SET NULL,
        candidate_song_id TEXT REFERENCES songs(song_id) ON DELETE SET NULL,
        query_sha256 TEXT NOT NULL CHECK(length(query_sha256)=64),
        candidate_sha256 TEXT NOT NULL CHECK(length(candidate_sha256)=64),
        algorithm TEXT NOT NULL, score REAL CHECK(score BETWEEN 0 AND 1),
        decision TEXT NOT NULL CHECK(decision IN ('same','different','cancel')),
        decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    "CREATE INDEX idx_decision_request ON duplicate_decisions(request_id)",
    "CREATE INDEX idx_decision_song ON duplicate_decisions(candidate_song_id)",
)
PLAYLIST_UNIQUE_INDEX = 'CREATE UNIQUE INDEX idx_playlist_songs_unique ON playlist_songs(playlist_id, song_id)'
COUNTER_TARGETS = {
    'request': (('requests', 'request_id'),),
    'song': (('songs', 'song_id'), ('requests', 'reserved_song_id')),
    'playlist': (('playlists', 'playlist_id'),),
}

# 버전 2 기준 스키마를 생성한 뒤 버전별 갱신을 순차 적용함
SCHEMA = (
    '''CREATE TABLE songs (
        song_id TEXT PRIMARY KEY NOT NULL,
        title TEXT NOT NULL,
        artist TEXT NOT NULL DEFAULT '',
        source_url TEXT,
        audio_filename TEXT NOT NULL UNIQUE,
        duration REAL CHECK(duration >= 0),
        audio_format TEXT NOT NULL DEFAULT 'mp3',
        review_status TEXT NOT NULL DEFAULT 'pending'
    )''',
    '''CREATE TABLE audio_analysis (
        song_id TEXT PRIMARY KEY NOT NULL REFERENCES songs(song_id) ON DELETE CASCADE,
        analyzed INTEGER NOT NULL DEFAULT 0 CHECK(analyzed IN (0, 1)),
        analyzed_at TEXT,
        bpm REAL,
        energy REAL,
        analysis_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(analysis_json)),
        highlight_json TEXT CHECK(json_valid(highlight_json)),
        playback_modes_json TEXT CHECK(json_valid(playback_modes_json)),
        playback_durations_json TEXT CHECK(json_valid(playback_durations_json))
    )''',
    '''CREATE TABLE requests (
        request_id TEXT PRIMARY KEY NOT NULL,
        title TEXT NOT NULL,
        artist TEXT NOT NULL DEFAULT '',
        source_url TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'received' CHECK(status IN
            ('received', 'waiting_audio', 'importing', 'analyzing', 'registered')),
        requested_at TEXT NOT NULL,
        completed_at TEXT,
        song_id TEXT REFERENCES songs(song_id) ON DELETE CASCADE,
        reserved_song_id TEXT UNIQUE,
        audio_filename TEXT
    )''',
    '''CREATE TABLE playlists (
        playlist_id TEXT PRIMARY KEY NOT NULL,
        name TEXT NOT NULL,
        description TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )''',
    '''CREATE TABLE playlist_songs (
        item_id INTEGER PRIMARY KEY,
        playlist_id TEXT NOT NULL REFERENCES playlists(playlist_id) ON DELETE CASCADE,
        song_id TEXT NOT NULL REFERENCES songs(song_id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position >= 1),
        added_at TEXT NOT NULL,
        UNIQUE(playlist_id, position)
    )''',
    '''CREATE TABLE playback_items (
        playback_id INTEGER PRIMARY KEY,
        song_id TEXT NOT NULL REFERENCES songs(song_id) ON DELETE RESTRICT,
        playlist_id TEXT REFERENCES playlists(playlist_id) ON DELETE SET NULL,
        request_id TEXT REFERENCES requests(request_id) ON DELETE SET NULL,
        position INTEGER NOT NULL CHECK(position >= 1),
        status TEXT NOT NULL DEFAULT 'WAITING' CHECK(status IN
            ('WAITING', 'PLAYING', 'PLAYED', 'SKIPPED', 'ERROR')),
        playback_mode TEXT NOT NULL CHECK(playback_mode IN ('A', 'B', 'C')),
        created_at TEXT NOT NULL,
        started_at TEXT,
        ended_at TEXT
    )''',
    '''CREATE TABLE id_counters (
        entity_type TEXT PRIMARY KEY NOT NULL CHECK(entity_type IN ('request', 'song', 'playlist')),
        last_id INTEGER NOT NULL CHECK(typeof(last_id) = 'integer' AND last_id >= 0)
    )''',
    'CREATE INDEX idx_requests_song ON requests(song_id)',
    'CREATE INDEX idx_playlist_songs_song ON playlist_songs(song_id)',
    PLAYLIST_UNIQUE_INDEX,
    'CREATE INDEX idx_playback_song ON playback_items(song_id)',
    'CREATE INDEX idx_playback_playlist ON playback_items(playlist_id)',
    'CREATE INDEX idx_playback_request ON playback_items(request_id)',
    'CREATE INDEX idx_playback_queue ON playback_items(status, position)',
)


# 신규 재생 제어는 명시적으로 활성화할 때만 행을 생성한다.
PLAYBACK_STATE_SCHEMA = """CREATE TABLE playback_state (
    playlist_id TEXT PRIMARY KEY NOT NULL REFERENCES playlists(playlist_id) ON DELETE CASCADE,
    selected_mode TEXT NOT NULL CHECK(selected_mode IN ('A','B','C')),
    settings_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(settings_json) AND json_type(settings_json)='object'),
    cycle_id INTEGER NOT NULL CHECK(typeof(cycle_id)='integer' AND cycle_id>=0),
    cycle_status TEXT NOT NULL CHECK(cycle_status IN ('inactive','idle','active','ended')),
    cycle_song_ids_json TEXT NOT NULL CHECK(json_valid(cycle_song_ids_json) AND json_type(cycle_song_ids_json)='array'),
    cycle_consumed_json TEXT NOT NULL CHECK(json_valid(cycle_consumed_json) AND json_type(cycle_consumed_json)='array'),
    navigation_json TEXT NOT NULL CHECK(json_valid(navigation_json) AND json_type(navigation_json)='array'),
    navigation_cursor INTEGER NOT NULL CHECK(typeof(navigation_cursor)='integer' AND navigation_cursor>=-1),
    state_revision INTEGER NOT NULL CHECK(typeof(state_revision)='integer' AND state_revision>=1),
    updated_at TEXT NOT NULL
)"""


def connect_database(db_path=DB_PATH):
    # 연결마다 외래 키와 잠금 대기 시간을 설정함
    connection = sqlite3.connect(db_path, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    connection.execute('PRAGMA busy_timeout = 5000')
    return connection


@contextmanager
def transaction(db_path=DB_PATH, *, immediate=True):
    # 쓰기 작업은 선제적으로 쓰기 잠금을 확보함
    connection = connect_database(db_path)
    try:
        connection.execute('BEGIN IMMEDIATE' if immediate else 'BEGIN')
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(db_path=DB_PATH, *, new_version=SCHEMA_VERSION):
    # 기존 DB를 삭제하거나 카운터를 재설정하지 않음
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = connect_database(path)
    try:
        connection.execute('PRAGMA journal_mode = WAL')
        connection.execute('BEGIN IMMEDIATE')
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        create_v6 = version == 0 and new_version == 6
        if version == 0:
            if new_version not in SUPPORTED_VERSIONS:
                raise ValueError('신규 DB 버전 오류')
            existing = connection.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
            if existing:
                raise RuntimeError('버전이 없는 기존 DB입니다. 자동 초기화를 중단합니다.')
            for statement in SCHEMA:
                if create_v6 and statement.startswith('CREATE TABLE requests '):
                    statement = statement.replace("'registered'))", "'registered', 'fingerprinting', 'awaiting_confirmation', 'failed', 'cancelled'))")
                connection.execute(statement)
            connection.executemany('INSERT INTO id_counters VALUES (?, 0)',
                                   [(key,) for key in COUNTER_TARGETS])
            version = 2
        elif version == 1:
            # 기존 데이터를 임의 삭제하지 않고, 중복이 없을 때만 고유 인덱스를 추가함
            duplicate = connection.execute('''SELECT playlist_id, song_id FROM playlist_songs
                GROUP BY playlist_id, song_id HAVING COUNT(*) > 1 LIMIT 1''').fetchone()
            if duplicate is not None:
                raise RuntimeError(f'기존 중복 수록곡을 먼저 정리해야 합니다: {duplicate[0]} / {duplicate[1]}')
            connection.execute(PLAYLIST_UNIQUE_INDEX)
            version = 2
        elif version not in (2, 3, 4, *SUPPORTED_VERSIONS):
            raise RuntimeError(f'지원하지 않는 DB 스키마 버전: {version}')
        if version == 2:
            # 기존 수동 신청은 유지하고 자동 신청 여부와 실패 상태만 추가함
            connection.execute('ALTER TABLE requests ADD COLUMN auto_process INTEGER NOT NULL DEFAULT 0 CHECK(auto_process IN (0, 1))')
            connection.execute('ALTER TABLE requests ADD COLUMN processing_error TEXT')
            version = 3
        if version == 3:
            # 기존 재생 이력과 대기곡을 보존하고 수동 위치 고정 여부만 추가함
            connection.execute('ALTER TABLE playback_items ADD COLUMN is_locked INTEGER NOT NULL DEFAULT 0 CHECK(is_locked IN (0, 1))')
            version = 4
        if version == 4:
            # 기존 7개 테이블의 행과 카운터는 변경하지 않고 제어 상태 테이블만 추가함
            connection.execute(PLAYBACK_STATE_SCHEMA)
            version = 5
        if create_v6:
            for statement in V6_EXTENSIONS:
                connection.execute(statement)
            version = 6
        if version == 6:
            # 부분 적용 상태를 빈 테이블로 가리지 않고 중단한다.
            for statement in V6_EXTENSIONS:
                name = statement.split(' ON ')[0].split(' (')[0].split()[-1]
                found = connection.execute('SELECT sql FROM sqlite_master WHERE name=?', (name,)).fetchone()
                if not found or found[0] != statement:
                    raise RuntimeError(f'버전 6 스키마 확인 필요: {name}')
            ddl = connection.execute("SELECT sql FROM sqlite_master WHERE name='requests'").fetchone()
            if not ddl or any(f"'{v}'" not in ddl[0] for v in ('fingerprinting', 'awaiting_confirmation', 'failed', 'cancelled')):
                raise RuntimeError('버전 6 신청 상태 확인 필요')
        connection.execute(f'PRAGMA user_version = {version}')
        # 기존 카운터 누락 시 자동 복구하지 않음
        for entity_type in COUNTER_TARGETS:
            _validate_counter(connection, entity_type)
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
    return path


def _validate_counter(connection, entity_type):
    # 기존 ID 및 예약 ID보다 카운터가 작으면 발급을 중단함
    row = connection.execute('SELECT last_id FROM id_counters WHERE entity_type = ?', (entity_type,)).fetchone()
    if row is None or type(row[0]) is not int or row[0] < 0:
        raise RuntimeError(f'ID 카운터 오류: {entity_type}')
    last_id = row[0]
    for table, column in COUNTER_TARGETS[entity_type]:
        # 테이블 및 컬럼 이름은 내부 고정 목록에서만 가져옴
        for record in connection.execute(f'SELECT {column} FROM {table} WHERE {column} IS NOT NULL'):
            match = re.fullmatch(rf'{entity_type}_([0-9]{{4,}})', record[0])
            if not match or int(match.group(1)) > last_id:
                raise RuntimeError(f'ID 카운터 정합성 오류: {record[0]}')
    return last_id


def generate_id(entity_type, db_path=DB_PATH):
    # 독립 트랜잭션에서 발급 번호를 확정하여 이후 등록 실패 시에도 재사용하지 않음
    # 다른 쓰기 트랜잭션을 시작하기 전에 호출해야 함
    if entity_type not in COUNTER_TARGETS:
        raise ValueError(f'지원하지 않는 ID 유형: {entity_type}')
    with transaction(db_path) as connection:
        next_id = _validate_counter(connection, entity_type) + 1
        connection.execute('UPDATE id_counters SET last_id = ? WHERE entity_type = ?', (next_id, entity_type))
    return f'{entity_type}_{next_id:04d}'


if __name__ == '__main__':
    print(f'데이터베이스 초기화 완료: {initialize_database()}')
