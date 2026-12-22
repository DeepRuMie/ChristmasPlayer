"""서버 종료 상태에서 기존 등록 음원의 커버만 확보하는 도구."""
import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from backend import cover_manager, database_manager


def fetch_registered_covers(project_dir, db_path, song_id=None):
    # DB를 읽기 전용으로 열고 음원·분석·ID 카운터를 수정하지 않음
    path = Path(db_path).resolve()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA user_version').fetchone()[0] not in database_manager.SUPPORTED_VERSIONS:
            raise RuntimeError('지원하는 DB 스키마 버전이 아닙니다.')
        rows = db.execute('SELECT song_id, source_url FROM songs ORDER BY rowid').fetchall()
    if song_id is not None:
        rows = [row for row in rows if row[0] == song_id]
        if not rows:
            raise ValueError('해당 등록 음원이 없습니다.')
    counts = {'saved': 0, 'existing': 0, 'failed': 0}
    for sid, source_url in rows:
        try:
            result = cover_manager.fetch_cover(project_dir, sid, source_url)
        except Exception as error:
            result = 'failed'
            print(f'{sid}: 확보 실패 ({type(error).__name__}) - 기본 이미지 사용')
        else:
            print(f'{sid}: {"저장 완료" if result == "saved" else "기존 이미지 유지"}')
        counts[result] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description='기존 등록 음원의 커버 이미지 확보 (서버 종료 후 실행)')
    parser.add_argument('--song-id', help='특정 등록 음원만 처리')
    parser.add_argument('--server-stopped', action='store_true', help='서버를 종료했음을 확인')
    args = parser.parse_args()
    if not args.server_stopped:
        parser.error('서버 종료 후 --server-stopped 옵션을 지정하세요.')
    try:
        counts = fetch_registered_covers(database_manager.PROJECT_DIR, database_manager.DB_PATH, args.song_id)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as error:
        parser.exit(1, f'커버 확보 중단: {error}\n')
    print(f"저장: {counts['saved']}건 / 유지: {counts['existing']}건 / 실패: {counts['failed']}건")
    return 1 if counts['failed'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
