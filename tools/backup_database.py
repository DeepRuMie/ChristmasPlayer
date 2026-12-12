"""스키마 갱신 전 운영 SQLite를 별도 디렉터리에 안전하게 복제한다."""
import argparse
import sqlite3
import tempfile
from pathlib import Path
from datetime import datetime

from backend import database_manager as dm


def backup_database(source, destination_dir):
    # 원본을 읽기 전용으로 열고 SQLite backup API로 WAL에 기록된 데이터까지 복제한다.
    source = Path(source).resolve(strict=True)
    if not source.is_file():
        raise ValueError('원본 DB 파일이 존재하지 않습니다.')
    destination_dir = Path(destination_dir).resolve()
    destination_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    with tempfile.NamedTemporaryFile(prefix=f'{source.stem}_{stamp}_', suffix='.db', dir=destination_dir, delete=False) as output:
        target = Path(output.name)
    try:
        src = sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=5)
        try:
            dst = sqlite3.connect(target, timeout=5)
            try:
                src.backup(dst)
                if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise RuntimeError('복제 DB 무결성 검사에 실패했습니다.')
                if dst.execute('PRAGMA foreign_key_check').fetchone() is not None:
                    raise RuntimeError('복제 DB 외래 키 검사에 실패했습니다.')
                # 백업 단일 파일을 복원에 사용할 수 있도록 저널 모드를 정리한다.
                dst.execute('PRAGMA journal_mode=DELETE')
            finally:
                dst.close()
        finally:
            src.close()
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def main():
    parser = argparse.ArgumentParser(description='SQLite 스키마 갱신 전 백업')
    parser.add_argument('--db', type=Path, default=dm.DB_PATH)
    parser.add_argument('--destination', type=Path, default=dm.PROJECT_DIR.parent / (dm.PROJECT_DIR.name + '_db_backups'))
    args = parser.parse_args()
    path = backup_database(args.db, args.destination)
    print(f'데이터베이스 백업 완료: {path}')


if __name__ == '__main__':
    main()
