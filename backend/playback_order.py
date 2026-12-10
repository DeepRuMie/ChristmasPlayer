"""재생 이력·Energy·BPM 기반 재생 순서 결정 (DB 및 웹 프레임워크 비종속)."""
import math
from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class OrderPolicy:
    # 재생 이력의 동일 그룹 내에서 Energy와 BPM을 비교함
    recent_group_size: int = 3
    energy_threshold: float = 0.03
    bpm_threshold: float = 15.0

    def __post_init__(self):
        if type(self.recent_group_size) is not int or self.recent_group_size < 1:
            raise ValueError('재생 이력 그룹 크기는 양의 정수여야 합니다.')
        for name in ('energy_threshold', 'bpm_threshold'):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f'{name}: 유한한 0 이상의 숫자가 필요합니다.')


DEFAULT_POLICY = OrderPolicy()


def _valid_feature(value, *, positive=False):
    # 분석값이 없거나 비정상적이면 0으로 치환하지 않음
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    if value < 0 or (positive and value == 0):
        return None
    return float(value)


@dataclass(frozen=True)
class SongFeatures:
    song_id: str
    energy: float | None = None
    bpm: float | None = None
    is_locked: bool = False

    def __post_init__(self):
        if not isinstance(self.song_id, str) or not self.song_id.strip():
            raise ValueError('음원 ID는 비어 있지 않은 문자열이어야 합니다.')
        if type(self.is_locked) is not bool:
            raise ValueError('위치 고정 여부는 bool이어야 합니다.')
        object.__setattr__(self, 'energy', _valid_feature(self.energy))
        object.__setattr__(self, 'bpm', _valid_feature(self.bpm, positive=True))


def _recent_ranks(history: Iterable[str]) -> dict[str, int]:
    # 재생 완료 순서(오래된 곡 → 최근 곡)에서 각 곡의 마지막 재생만 반영함
    ranks = {}
    for song_id in reversed(tuple(history)):
        if not isinstance(song_id, str) or not song_id.strip():
            raise ValueError('재생 이력에는 유효한 음원 ID만 포함해야 합니다.')
        if song_id not in ranks:
            ranks[song_id] = len(ranks)
    return ranks


def _feature_priority(previous, candidate, threshold):
    # 직전 곡의 분석값이 없으면 해당 특성은 판단 기준에서 제외함
    if previous is None:
        return 0
    if candidate is None:
        return 2
    difference = abs(previous - candidate)
    # 임계값 경계에서 부동소수점 반올림 오차만 허용함
    return 0 if difference <= threshold or math.isclose(
        difference, threshold, rel_tol=1e-12, abs_tol=1e-12) else 1


def recommend_order(
    waiting: Sequence[SongFeatures],
    history: Iterable[str] = (),
    *,
    previous: SongFeatures | None = None,
    policy: OrderPolicy = DEFAULT_POLICY,
) -> list[SongFeatures]:
    """현재 대기열을 재배치하고 원본 입력은 변경하지 않음.

    waiting: 재생 중인 곡을 제외한 대기곡(기존 순서, 중복 없음).
    history: 실제 재생 이력의 음원 ID(오래된 순서부터).
    previous: 현재 재생 중이거나 직전에 재생한 음원의 특성.
    is_locked: 현재 대기열의 해당 인덱스를 자동 재배치에서 보존함.
    """
    waiting = list(waiting)
    if not isinstance(policy, OrderPolicy):
        raise ValueError('유효한 순서 결정 정책이 필요합니다.')
    if previous is not None and not isinstance(previous, SongFeatures):
        raise ValueError('직전 음원 특성 형식이 올바르지 않습니다.')
    if any(not isinstance(song, SongFeatures) for song in waiting):
        raise ValueError('대기열의 음원 특성 형식이 올바르지 않습니다.')
    if len({song.song_id for song in waiting}) != len(waiting):
        raise ValueError('재생 대기열에 중복 음원이 존재합니다.')

    ranks = _recent_ranks(history)
    # 직전 재생곡이 대기열에도 있으면 방금 재생된 것으로 간주함
    # (현재 재생 중인 곡 자체의 제외는 호출자가 담당함)
    if previous is not None:
        # 기존 딕셔너리는 최근 순서대로 삽입되어 있음
        ranks = {song_id: index + 1 for index, song_id in enumerate(
                 key for key in ranks if key != previous.song_id)}
        ranks[previous.song_id] = 0

    def key(song, reference):
        rank = ranks.get(song.song_id)
        # 미재생곡 우선, 이후 최근 재생 순위를 그룹으로 묶어 오래된 그룹 우선
        # 가장 최근 곡은 별도 최후순위로 두어 연속 반복을 방지함
        if rank is None:
            recency = (0, 0)
        elif rank == 0:
            recency = (2, 0)
        else:
            recency = (1, -(rank // policy.recent_group_size))
        energy = _feature_priority(reference.energy if reference else None,
                                   song.energy, policy.energy_threshold)
        bpm = _feature_priority(reference.bpm if reference else None,
                                song.bpm, policy.bpm_threshold)
        # BPM 및 Energy는 정렬 우선순위일 뿐 후보 제외 조건은 아님
        return (*recency, energy, bpm)

    # 고정된 슬롯은 그대로 두고 비고정 슬롯만 순차적으로 결정함
    # 다음 슬롯은 실제로 앞에 배치된 곡의 특성을 기준으로 비교함
    remaining = [song for song in waiting if not song.is_locked]
    result = []
    reference = previous
    for slot in waiting:
        if slot.is_locked:
            chosen = slot
        else:
            # 동일한 우선순위에서는 min의 첫 항목 선택으로 기존 순서 유지
            chosen = min(remaining, key=lambda song: key(song, reference))
            remaining.remove(chosen)
        result.append(chosen)
        reference = chosen
    return result
