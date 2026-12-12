-- STEP 10-3-1 참조용 실제 생성 스키마. 운영 DB에 직접 실행하지 마십시오.
-- 기존 DB는 database_manager.initialize_database로 마이그레이션합니다.

CREATE TABLE audio_analysis (
        song_id TEXT PRIMARY KEY NOT NULL REFERENCES songs(song_id) ON DELETE CASCADE,
        analyzed INTEGER NOT NULL DEFAULT 0 CHECK(analyzed IN (0, 1)),
        analyzed_at TEXT,
        bpm REAL,
        energy REAL,
        analysis_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(analysis_json)),
        highlight_json TEXT CHECK(json_valid(highlight_json)),
        playback_modes_json TEXT CHECK(json_valid(playback_modes_json)),
        playback_durations_json TEXT CHECK(json_valid(playback_durations_json))
    );

CREATE TABLE id_counters (
        entity_type TEXT PRIMARY KEY NOT NULL CHECK(entity_type IN ('request', 'song', 'playlist')),
        last_id INTEGER NOT NULL CHECK(typeof(last_id) = 'integer' AND last_id >= 0)
    );

CREATE TABLE playback_items (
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
    , is_locked INTEGER NOT NULL DEFAULT 0 CHECK(is_locked IN (0, 1)));

CREATE TABLE playback_state (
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
);

CREATE TABLE playlist_songs (
        item_id INTEGER PRIMARY KEY,
        playlist_id TEXT NOT NULL REFERENCES playlists(playlist_id) ON DELETE CASCADE,
        song_id TEXT NOT NULL REFERENCES songs(song_id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position >= 1),
        added_at TEXT NOT NULL,
        UNIQUE(playlist_id, position)
    );

CREATE TABLE playlists (
        playlist_id TEXT PRIMARY KEY NOT NULL,
        name TEXT NOT NULL,
        description TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

CREATE TABLE requests (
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
    , auto_process INTEGER NOT NULL DEFAULT 0 CHECK(auto_process IN (0, 1)), processing_error TEXT);

CREATE TABLE songs (
        song_id TEXT PRIMARY KEY NOT NULL,
        title TEXT NOT NULL,
        artist TEXT NOT NULL DEFAULT '',
        source_url TEXT,
        audio_filename TEXT NOT NULL UNIQUE,
        duration REAL CHECK(duration >= 0),
        audio_format TEXT NOT NULL DEFAULT 'mp3',
        review_status TEXT NOT NULL DEFAULT 'pending'
    );

CREATE INDEX idx_playback_playlist ON playback_items(playlist_id);

CREATE INDEX idx_playback_queue ON playback_items(status, position);

CREATE INDEX idx_playback_request ON playback_items(request_id);

CREATE INDEX idx_playback_song ON playback_items(song_id);

CREATE INDEX idx_playlist_songs_song ON playlist_songs(song_id);

CREATE UNIQUE INDEX idx_playlist_songs_unique ON playlist_songs(playlist_id, song_id);

CREATE INDEX idx_requests_song ON requests(song_id);

PRAGMA user_version = 5;
