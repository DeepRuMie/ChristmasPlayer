"""음원 지문 추출과 정렬 비교. 기존 음원 등록·재생 로직에 의존하지 않는다."""
from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ALGORITHM = "chromaprint-1-raw-v1"
MAX_AUDIO_BYTES = 100 * 1024 * 1024
MAX_DURATION_SECONDS = 3600
MIN_COMPARE_SECONDS = 20
MAX_SHIFT_FRAMES = 80
STRONG_SCORE = 0.92
STRONG_WINDOW_SCORE = 0.86
REVIEW_SCORE = 0.80
POPCOUNT = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)


class FingerprintError(RuntimeError):
    """음원 지문을 생성하거나 검증할 수 없을 때 사용한다."""


@dataclass(frozen=True)
class Fingerprint:
    sha256: str
    duration: float
    raw: bytes
    algorithm: str = ALGORITHM

    def codes(self) -> np.ndarray:
        if not self.raw or len(self.raw) % 4:
            raise FingerprintError("지문 데이터의 길이가 올바르지 않습니다.")
        return np.frombuffer(self.raw, dtype="<u4")


@dataclass(frozen=True)
class Comparison:
    classification: str
    score: float | None
    coverage: float
    window_score: float | None
    offset_frames: int
    duration_difference: float
    weakest_window: float | None = None


def _run(command: list[str], timeout: int) -> bytes:
    # 셸을 거치지 않고 파일 경로를 인자로 전달한다.
    try:
        result = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL, timeout=timeout, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise FingerprintError(f"음원 지문 실행 실패: {error}") from error
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[-600:]
        raise FingerprintError(f"음원 지문 처리 실패: {detail}")
    return result.stdout


def check_tools() -> tuple[str, str]:
    # 기존 FFmpeg 빌드가 Chromaprint 출력을 지원하는지 실제로 확인한다.
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise FingerprintError("PATH에서 FFmpeg 또는 FFprobe를 찾을 수 없습니다.")
    out = _run([ffmpeg, "-hide_banner", "-formats"], 15)
    if not any("chromaprint" in line.split()[1:2] and "E" in line.split()[0]
               for line in out.decode("utf-8", errors="replace").splitlines() if line.split()):
        raise FingerprintError("현재 FFmpeg 빌드는 Chromaprint 출력을 지원하지 않습니다.")
    # 목록만 확인하지 않고 짧은 테스트 음원을 실제로 인코딩한다.
    raw = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                "-i", "sine=frequency=440:duration=8", "-c:a", "pcm_s16le",
                "-f", "chromaprint", "-algorithm", "1", "-fp_format", "raw", "pipe:1"], 30)
    if not raw or len(raw) % 4:
        raise FingerprintError("FFmpeg의 Chromaprint 테스트 출력이 올바르지 않습니다.")
    return ffmpeg, ffprobe


def file_signature(path: Path) -> tuple[int, int]:
    st = path.stat()
    if not path.is_file() or path.is_symlink() or st.st_size <= 0 or st.st_size > MAX_AUDIO_BYTES:
        raise FingerprintError("비정상 파일이거나 100 MiB를 초과하는 음원입니다.")
    return st.st_size, st.st_mtime_ns


def file_sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def extract(path: Path | str, *, tools: tuple[str, str] | None = None) -> Fingerprint:
    """전체 음원을 디코딩하여 지문을 생성한다. 원본은 변경하지 않는다."""
    path = Path(os.path.abspath(path))
    before = file_signature(path)
    digest = file_sha256(path)
    ffmpeg, ffprobe = tools or check_tools()
    out = _run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path)], 30)
    try:
        duration = float(out.decode("ascii").strip())
    except (ValueError, UnicodeError) as error:
        raise FingerprintError("음원의 재생시간을 확인할 수 없습니다.") from error
    if not math.isfinite(duration) or not 0 < duration <= MAX_DURATION_SECONDS:
        raise FingerprintError("지원하지 않는 음원 재생시간입니다.")
    raw = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path),
                "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "1", "-c:a", "pcm_s16le",
                "-f", "chromaprint", "-algorithm", "1", "-fp_format", "raw", "pipe:1"], 180)
    if not raw or len(raw) % 4:
        raise FingerprintError("음원에서 유효한 지문을 추출하지 못했습니다.")
    if file_signature(path) != before or file_sha256(path) != digest:
        raise FingerprintError("지문 생성 중 음원 파일이 변경되었습니다.")
    return Fingerprint(digest, duration, raw)


def informative(fp: Fingerprint) -> bool:
    # 지나치게 짧거나 반복되는 저정보량 지문은 자동 일치 후보에서 제외한다.
    codes = fp.codes()
    return (fp.duration >= MIN_COMPARE_SECONDS and len(codes) >= 100
            and len(np.unique(codes)) >= 32
            and np.count_nonzero(codes[1:] != codes[:-1]) >= 0.08 * (len(codes) - 1))


def _agree(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    bits = np.bitwise_xor(a, b).view(np.uint8).reshape(-1, 4)
    return 1.0 - POPCOUNT[bits].sum(axis=1) / 32.0


def compare(a: Fingerprint, b: Fingerprint) -> Comparison:
    """정렬 가능한 전체 구간을 비교한다. 강한 후보도 아직 자동 병합하지 않는다."""
    duration_difference = abs(a.duration - b.duration)
    if a.sha256 == b.sha256:
        return Comparison("identical_file", 1.0, 1.0, 1.0, 0, duration_difference)
    if a.algorithm != b.algorithm or not informative(a) or not informative(b):
        return Comparison("insufficient", None, 0.0, None, 0, duration_difference)

    x, y = a.codes(), b.codes()
    # 큰 길이 차이는 짧은 일부 구간이 일치해도 동일 음원으로 판정하지 않는다.
    if duration_difference > max(15, 0.12 * max(a.duration, b.duration)):
        return Comparison("different", None, 0.0, None, 0, duration_difference)
    best = None
    shorter = min(len(x), len(y))
    longer = max(len(x), len(y))
    for offset in range(-MAX_SHIFT_FRAMES, MAX_SHIFT_FRAMES + 1):
        ix, iy = max(offset, 0), max(-offset, 0)
        n = min(len(x) - ix, len(y) - iy)
        if n < max(100, math.ceil(0.85 * shorter)):
            continue
        values = _agree(x[ix:ix + n], y[iy:iy + n])
        score = float(values.mean())
        coverage = n / longer
        # 짧은 일부분의 우연한 일치보다 전체 구간의 일치율을 우선한다.
        key = (score * (0.85 + 0.15 * coverage), coverage, -abs(offset))
        if best is None or key > best[0]:
            best = (key, score, coverage, offset, values)
    if best is None:
        return Comparison("different", None, 0.0, None, 0, duration_difference)

    _, score, coverage, offset, values = best
    # 약 5초 단위의 구간 일치율을 평가해 중간 편곡·광고·컷 차이를 감지한다.
    blocks = [float(values[i:i + 40].mean()) for i in range(0, len(values), 40)
              if len(values[i:i + 40]) >= 20]
    window_score = float(np.percentile(blocks, 10)) if blocks else 0.0
    # 긴 곡에서 일부만 바뀌면 하위 10% 기준만으로는 짧은 편집을 놓칠 수 있다.
    # 끝 구간을 포함한 겹치는 구간도 확인해 강한 후보를 검토 대상으로 낮춘다.
    sums = np.concatenate(([0.0], np.cumsum(values)))
    weakest = float(np.min((sums[40:] - sums[:-40]) / 40))
    if weakest >= 0.75 and score >= STRONG_SCORE and window_score >= STRONG_WINDOW_SCORE and coverage >= 0.94 and duration_difference <= 3.5:
        classification = "strong_candidate"
    elif score >= REVIEW_SCORE and coverage >= 0.80:
        classification = "review_candidate"
    else:
        classification = "different"
    return Comparison(classification, score, coverage, window_score, offset, duration_difference, weakest)
