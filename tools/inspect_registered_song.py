"""등록 음원의 DB·파일·대기열 상태를 읽기 전용으로 확인한다."""
import argparse
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def inspect_song(root, song_id):
    # 실제 운영 DB를 읽기 전용으로 열고, 파일과 레코드는 변경하지 않는다.
    db_path = (root / 'data' / 'christmas.db').resolve(strict=True)
    audio_dir = root / 'audio'
    connection = sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        song = connection.execute('SELECT * FROM songs WHERE song_id=?', (song_id,)).fetchone()
        analysis = connection.execute('SELECT analyzed, analyzed_at, playback_modes_json, playback_durations_json FROM audio_analysis WHERE song_id=?', (song_id,)).fetchone()
        members = connection.execute('SELECT playlist_id,item_id,position FROM playlist_songs WHERE song_id=? ORDER BY playlist_id,position', (song_id,)).fetchall()
        queue = connection.execute("SELECT playlist_id,playback_id,position,status,playback_mode FROM playback_items WHERE song_id=? AND status IN ('WAITING','PLAYING') ORDER BY playlist_id,position", (song_id,)).fetchall()
        controls = connection.execute('SELECT playlist_id,selected_mode,cycle_status,cycle_consumed_json FROM playback_state').fetchall()
        version = connection.execute('PRAGMA user_version').fetchone()[0]
    finally:
        connection.close()
    # 같은 ID 접두어를 가진 파일은 후보만 출력하며 자동 연결하지 않는다.
    candidates = [p.name for p in audio_dir.iterdir() if p.is_file() and not p.is_symlink() and p.name.casefold().startswith(song_id.casefold() + '_') and p.suffix.lower()=='.mp3'] if audio_dir.is_dir() else []
    filename = song['audio_filename'] if song else None
    expected = audio_dir / filename if filename and Path(filename).name == filename else None
    exact_exists = bool(expected and not audio_dir.is_symlink() and not expected.is_symlink() and expected.is_file() and expected.resolve().parent == audio_dir.resolve())
    modes = json.loads(analysis['playback_modes_json']) if analysis and analysis['playback_modes_json'] is not None else None
    durations = json.loads(analysis['playback_durations_json']) if analysis and analysis['playback_durations_json'] is not None else None
    return {
        'db_version': version, 'song_id': song_id,
        'song': dict(song) if song else None,
        'expected_file_exists': exact_exists,
        'matching_filename_candidates': sorted(candidates),
        'analysis': {'analyzed': bool(analysis['analyzed']), 'analyzed_at': analysis['analyzed_at'], 'playback_modes': modes, 'playback_durations': durations} if analysis else None,
        'playlist_membership': [dict(row) for row in members],
        'active_queue_rows': [dict(row) for row in queue],
        'playback_state': [{'playlist_id': row['playlist_id'], 'mode': row['selected_mode'], 'cycle_status': row['cycle_status'], 'cycle_consumed_contains_song': song_id in json.loads(row['cycle_consumed_json'])} for row in controls],
    }


def main():
    parser = argparse.ArgumentParser(description='등록 음원 읽기 전용 진단')
    parser.add_argument('song_id', help='확인할 고유 음원 ID')
    args = parser.parse_args()
    print(json.dumps(inspect_song(ROOT, args.song_id), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
