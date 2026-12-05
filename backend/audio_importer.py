# ============================================================
# 파일명 : audio_importer.py
# 기능   : 음원 수신 파일 검증 및 단일 MP3 저장
# ============================================================

import hashlib
import os
from pathlib import Path

import numpy as np
import soundfile as sf


# 요청 한 건에서 허용하는 최대 음원 용량
MAX_AUDIO_BYTES = 100 * 1024 * 1024


class AudioImportError(ValueError):
    # 유효하지 않은 음원 데이터에 대한 예외
    pass


def validate_mp3(path: Path) -> dict:
    # 확장자가 아닌 실제 파일 형식과 전체 디코딩 결과를 확인
    size = path.stat().st_size
    if not 0 < size <= MAX_AUDIO_BYTES:
        raise AudioImportError('음원 용량이 허용 범위를 벗어났습니다.')

    try:
        with sf.SoundFile(str(path)) as audio:
            if audio.format != 'MP3' or audio.subtype != 'MPEG_LAYER_III':
                raise AudioImportError('실제 MP3 형식의 음원만 등록할 수 있습니다.')
            sample_rate = audio.samplerate
            channels = audio.channels
            expected_frames = audio.frames
            frames = 0
            for block in audio.blocks(blocksize=65536, dtype='float32', always_2d=True):
                if not np.isfinite(block).all():
                    raise AudioImportError('음원 디코딩 결과에 비정상적인 값이 있습니다.')
                frames += len(block)
            if sample_rate <= 0 or channels <= 0 or frames <= 0 or frames != expected_frames:
                raise AudioImportError('음원의 재생 길이 또는 디코딩 결과가 올바르지 않습니다.')
    except (RuntimeError, ValueError) as error:
        if isinstance(error, AudioImportError):
            raise
        raise AudioImportError(f'MP3 파일을 디코딩할 수 없습니다: {error}') from error

    # 파일 바이트를 변경하지 않고 무결성 확인용 해시 계산
    with path.open('rb') as file:
        sha256 = hashlib.file_digest(file, 'sha256').hexdigest()

    return {
        'format': 'MP3',
        'bytes': size,
        'sample_rate': sample_rate,
        'channels': channels,
        'duration': round(frames / sample_rate, 3),
        'sha256': sha256
    }


def publish_mp3(partial: Path, destination: Path) -> dict:
    # 검증 완료 파일만 최종 경로에 저장하며 기존 음원은 덮어쓰지 않음
    if partial.is_symlink() or destination.is_symlink():
        raise AudioImportError('심볼릭 링크는 음원 저장에 사용할 수 없습니다.')
    if partial.resolve().parent != destination.resolve().parent:
        raise AudioImportError('임시 파일과 최종 파일은 동일한 음원 폴더에 있어야 합니다.')
    metadata = validate_mp3(partial)

    # 동일 볼륨에서 하드 링크를 사용하여 원본 바이트 복사 없이 저장
    # 이미 목적지 파일이 존재하면 FileExistsError 발생
    # 임시 경로 제거는 호출부에서 담당
    os.link(partial, destination)
    return metadata
