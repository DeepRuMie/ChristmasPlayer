"""실제 FastAPI와 JS 공급자를 임시 DB로 검증한다. 운영 DB와 외부 API를 사용하지 않는다."""
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import uvicorn
from backend import main, database_manager as dm, data_repository, playlist_manager, music_metadata


def main_test():
    with tempfile.TemporaryDirectory(prefix="cp_provider_") as directory:
        root = Path(directory)
        audio = root / "audio"
        audio.mkdir()
        asset = root / "frontend" / "ui_preview" / "js" / "api_provider.js"
        asset.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "frontend" / "ui_preview" / "js" / "api_provider.js", asset)
        db = root / "data" / "christmas.db"
        dm.initialize_database(db)
        pid = playlist_manager.get_or_create_default_playlist(db_path=db)["id"]
        ids = []
        for i in range(5):
            sid = dm.generate_id("song", db)
            ids.append(sid)
            filename = f"{sid}_test.mp3"
            if i != 4:
                (audio / filename).write_bytes(b"test fixture, not a real audio file")
            song = {"id": sid, "title": f"검증곡 {i+1}", "artist": "검증 가수",
                    "source_url": None, "audio": {"filename": filename, "duration": 100, "format": "mp3"},
                    "analysis": {"analyzed": True, "analyzed_at": "t", "energy": .25, "bpm": 120,
                                 "structure": {"beats": [.2,.7], "downbeats": [.2], "beat_positions": [1,2]}},
                    "highlight": None, "review_status": "pending",
                    "playback_modes": {"A": [{"start": 1,"end": 80}], "B": [], "C": [{"start": 0,"end": 100}]},
                    "playback_durations": {"A": 79,"B": 0,"C": 100}}
            with dm.transaction(db) as conn:
                data_repository.insert_song(conn, song)
            if i != 3:
                playlist_manager.add_song(pid, sid, db_path=db)
        metadata = {"video_id": "abcdefghijk", "title": "시험곡", "artist": "가수", "source_url": "https://www.youtube.com/watch?v=abcdefghijk", "metadata_status": "inferred", "official_verified": False}
        # 실제 API 라우터는 사용하되 외부 검색 및 다운로드는 호출하지 않는다.
        async def fake_process(rid):
            with dm.transaction(db) as conn:
                conn.execute("UPDATE requests SET processing_error=? WHERE request_id=?", ("검증용 실패", rid))
            main.active_auto_requests.discard(rid)
        with patch.multiple(main, PROJECT_DIR=root, AUDIO_DIR=audio, DB_PATH=db, active_auto_requests=set()), \
             patch.object(main, "process_auto_request", fake_process), \
             patch.object(music_metadata, "search_music", side_effect=lambda q, n: {"query":q,"total":1,"items":[metadata]}), \
             patch.object(music_metadata, "lookup_metadata", return_value=metadata):
            # OS에서 할당한 임시 포트를 사용한다.
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(main.app, log_level="error", lifespan="off"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(500):
                    if server.started:
                        break
                    if not thread.is_alive():
                        raise RuntimeError("임시 서버 실행 실패")
                    time.sleep(.02)
                else:
                    raise RuntimeError("임시 서버 시작 시간 초과")
                env = {**os.environ, "CP_TEST_ORIGIN": f"http://127.0.0.1:{port}", "CP_TEST_IDS": json.dumps(ids)}
                subprocess.run(["node", "--test", str(Path(__file__).with_name("api_provider_live.mjs"))], env=env, check=True, timeout=90)
            finally:
                server.should_exit = True
                thread.join(timeout=10)
                sock.close()


if __name__ == "__main__":
    main_test()
