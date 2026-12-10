"""격리 DB에서 누락 음원 진단의 읽기 전용 동작을 검증한다."""
import hashlib
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend import database_manager as dm, data_repository, playlist_manager as pm, playback_manager as playback
from tools.inspect_registered_song import inspect_song


def run():
    # 운영 DB와 무관한 임시 파일만 생성한다.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        audio = root / 'audio'
        audio.mkdir()
        db = root / 'data/christmas.db'
        dm.initialize_database(db)
        pid = pm.get_or_create_default_playlist(db_path=db)['id']
        sid = dm.generate_id('song', db)
        filename = f'{sid}_시험곡 - 가수+가수.mp3'
        source = audio / filename
        source.write_bytes(b'test-only')
        song = {'id': sid, 'title': '시험곡', 'artist': '가수+가수', 'source_url': None,
                'audio': {'filename': filename, 'duration': 12, 'format': 'mp3'},
                'analysis': {'analyzed': True, 'analyzed_at': 'test', 'bpm': 120, 'energy': .25},
                'highlight': None, 'review_status': 'pending'}
        with dm.transaction(db) as connection:
            data_repository.insert_song(connection, song)
        pm.add_song(pid, sid, db_path=db)
        playback.sync_queue(pid, 'A', auto_order=False, eligible_song_ids=[sid], db_path=db)
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        result = inspect_song(root, sid)
        assert result['expected_file_exists'] and len(result['active_queue_rows']) == 1
        assert result['analysis']['analyzed'] and result['analysis']['playback_modes'] is None
        assert hashlib.sha256(db.read_bytes()).hexdigest() == before
        print('PASS 정상 파일 및 기존 분석 정보 조회, DB 본체 불변')
        changed = audio / f'{sid}_시험곡 - 가수, 가수.mp3'
        source.rename(changed)
        result = inspect_song(root, sid)
        assert not result['expected_file_exists'] and result['matching_filename_candidates'] == [changed.name]
        print('PASS 파일명 변경 및 동일 ID 후보 감지')
        playback.sync_queue(pid, 'A', auto_order=False, eligible_song_ids=[], db_path=db)
        changed.rename(source)
        result = inspect_song(root, sid)
        assert result['expected_file_exists'] and result['playlist_membership'] and not result['active_queue_rows']
        print('PASS 파일명 복원 후 수록 관계는 유지되지만 대기열 행이 사라지는 현상 재현')
        playback.sync_queue(pid, 'A', auto_order=False, eligible_song_ids=[sid], db_path=db)
        assert len(inspect_song(root, sid)['active_queue_rows']) == 1
        print('PASS 대기열 동기화로 원래 ID의 대기 항목 복구')
        assert inspect_song(root, 'song_9999')['song'] is None
        print('PASS 미등록 음원 구분')


if __name__ == '__main__':
    run()
