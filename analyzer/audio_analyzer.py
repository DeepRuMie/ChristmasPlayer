# ============================================================
# 파일명    : audio_analyzer.py
# 기능      : Librosa 기반 음원 분석
# 수정일시  : 2026-12-04
# ============================================================

from pathlib import Path

import librosa
import numpy as np


# ============================================================
# 음원 분석 함수
# ============================================================

def analyze_audio(audio_path: Path) -> dict:
    # 음원 파일 존재 여부 확인
    if not audio_path.is_file():
        raise FileNotFoundError(
            f"음원 파일을 찾을 수 없습니다: {audio_path}"
        )

    # 음원을 모노 및 22050Hz로 로드
    waveform, sample_rate = librosa.load(
        str(audio_path),
        sr=22050,
        mono=True
    )

    # 음원 길이 계산
    duration = float(librosa.get_duration(
        y=waveform,
        sr=sample_rate
    ))

    if waveform.size == 0 or duration <= 0:
        raise ValueError("음원 데이터가 비어 있거나 재생 시간이 0입니다.")

    # RMS 에너지 계산
    rms = librosa.feature.rms(y=waveform)[0]
    energy = float(np.mean(rms))

    # BPM 추정
    tempo, _ = librosa.beat.beat_track(
        y=waveform,
        sr=sample_rate
    )

    # librosa 버전에 따라 배열 또는 스칼라가 반환될 수 있음
    bpm = float(np.asarray(tempo).reshape(-1)[0])

    # 하이라이트 후보 구간 계산
    highlight_candidates = find_highlight_candidates(
        waveform,
        sample_rate,
        duration
    )

    return {
        "duration": round(duration, 2),
        "bpm": round(bpm, 2),
        "energy": round(energy, 4),
        "highlight_candidates": highlight_candidates
    }


# ============================================================
# 하이라이트 후보 추출 함수
# ============================================================

def find_highlight_candidates(
    waveform: np.ndarray,
    sample_rate: int,
    duration: float,
    segment_duration: int = 30,
    candidate_count: int = 3
) -> list:
    # 음원이 짧은 경우 전체 구간을 후보로 사용
    if duration <= segment_duration:
        return [
            {
                "start": 0,
                "end": round(duration, 2)
            }
        ]

    # 구간별 RMS 에너지 계산
    hop_length = 512
    frame_length = 2048

    rms = librosa.feature.rms(
        y=waveform,
        frame_length=frame_length,
        hop_length=hop_length
    )[0]

    # 1초 단위로 구간을 이동하며 평균 에너지 계산
    max_start = int(duration - segment_duration)
    ranked_segments = []

    for start_seconds in range(0, max_start + 1):
        start_frame = int(
            start_seconds * sample_rate / hop_length
        )
        end_frame = int(
            (start_seconds + segment_duration) * sample_rate / hop_length
        )

        segment_rms = rms[start_frame:end_frame]

        if segment_rms.size == 0:
            continue

        # 구간 평균 RMS를 후보 점수로 사용
        score = float(np.mean(segment_rms))

        ranked_segments.append({
            "start": start_seconds,
            "end": start_seconds + segment_duration,
            "score": score
        })

    # 에너지가 높은 순서로 정렬
    ranked_segments.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    # 서로 지나치게 겹치는 후보는 제외
    selected_segments = []

    for segment in ranked_segments:
        overlaps = False

        for selected in selected_segments:
            # 후보 구간이 50% 이상 겹치는지 확인
            overlap_start = max(segment["start"], selected["start"])
            overlap_end = min(segment["end"], selected["end"])
            overlap_duration = max(0, overlap_end - overlap_start)

            if overlap_duration >= segment_duration * 0.5:
                overlaps = True
                break

        if not overlaps:
            selected_segments.append(segment)

        if len(selected_segments) >= candidate_count:
            break

    # 점수는 JSON에 저장하지 않고 시작·종료 시각만 반환
    return [
        {
            "start": item["start"],
            "end": item["end"]
        }
        for item in sorted(
            selected_segments,
            key=lambda item: item["start"]
        )
    ]
