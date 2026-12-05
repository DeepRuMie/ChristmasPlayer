# 파일명: playback_mode_probe.py
# 기능: AI 음악 구조 분석 JSON으로 A/B/C 재생 구간 후보 산출
# 기존 서버, 원본 음원 및 운영 JSON을 수정하지 않는 독립 실험 모듈
from pathlib import Path
import argparse
import json
import math


def validate_time(value, name):
    # 불리언, 문자열, 무한대, 음수 등 유효하지 않은 시간값을 거부
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name}: 숫자 형식의 시간이 필요합니다.')
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f'{name}: 0 이상의 유한한 시간이 필요합니다.')
    return value


def merge_segments(segments):
    # 입력 순서를 임의로 바꾸지 않고 시간 범위의 연속성을 먼저 검증
    if not isinstance(segments, list) or not segments:
        raise ValueError('segments 배열이 비어 있거나 올바르지 않습니다.')
    merged = []
    previous_end = 0.0
    for index, item in enumerate(segments):
        if not isinstance(item, dict):
            raise ValueError(f'segments[{index}]: 객체 형식이 필요합니다.')
        start = validate_time(item.get('start'), f'segments[{index}].start')
        end = validate_time(item.get('end'), f'segments[{index}].end')
        label = item.get('label')
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f'segments[{index}]: 분류값이 없습니다.')
        if not math.isclose(start, previous_end, rel_tol=0, abs_tol=1e-6):
            raise ValueError(f'segments[{index}]: 구간 사이에 공백 또는 중첩이 있습니다.')
        start = previous_end
        if end <= start:
            raise ValueError(f'segments[{index}]: 종료점이 시작점보다 커야 합니다.')
        # 같은 분류의 연속 구간만 병합하며 원본 JSON은 수정하지 않음
        if merged and merged[-1]['label'] == label:
            merged[-1]['end'] = end
        else:
            merged.append({'start': start, 'end': end, 'label': label})
        previous_end = end
    return merged


def make_range(start, end):
    return {'start': start, 'end': end}


def build_playback_modes(ai_result):
    # 모델의 원래 분류값을 유지하고 후처리 결과를 별도로 생성
    if not isinstance(ai_result, dict):
        raise ValueError('AI 분석 결과는 JSON 객체여야 합니다.')
    segments = merge_segments(ai_result.get('segments'))
    # 원곡 길이는 AI 분석 결과의 마지막 종료점 기준(모델의 반올림 포함)
    duration = segments[-1]['end']
    vocal = next((s for s in segments if s['label'] in ('verse', 'chorus')), None)
    first_verse = next((s for s in segments if s['label'] == 'verse'), None)
    choruses = [s for s in segments if s['label'] == 'chorus']
    last_chorus = choruses[-1] if choruses else None
    verse_chorus = None
    if first_verse is not None:
        verse_chorus = next((s for s in choruses if s['start'] >= first_verse['end']), None)

    modes = {'A': None, 'B': None, 'C': [make_range(0.0, duration)]}
    warnings = []

    # A: 첫 절 또는 후렴부터 마지막 연속 후렴 종료점까지 재생
    if vocal is None or last_chorus is None:
        warnings.append('절 또는 후렴의 시작점과 마지막 후렴을 모두 확인할 수 없어 A/B 구간을 확정하지 않습니다.')
    elif first_verse is not None and first_verse['start'] >= last_chorus['end']:
        warnings.append('첫 절이 마지막 후렴 이후에 있어 A/B 구간 산출을 보류합니다.')
    else:
        modes['A'] = [make_range(vocal['start'], last_chorus['end'])]
        # B: 첫 가창부터 첫 절 이후 첫 후렴까지 연속 유지하고 마지막 후렴을 연결
        # 후렴으로 시작하는 곡은 첫 간주와 첫 절까지 자연스럽게 포함됨
        if first_verse is None:
            warnings.append('절이 검출되지 않아 B 구간 산출을 보류합니다. A도 검수가 필요합니다.')
        elif verse_chorus is None:
            warnings.append('첫 절 이후의 후렴을 확인할 수 없어 B 구간 산출을 보류합니다.')
        else:
            modes['B'] = [make_range(vocal['start'], verse_chorus['end'])]
            # 첫 절 후렴과 마지막 후렴이 동일하면 동일 구간을 반복하지 않음
            if last_chorus['start'] > verse_chorus['end']:
                modes['B'].append(make_range(last_chorus['start'], last_chorus['end']))
            else:
                warnings.append('첫 절 이후 후렴과 마지막 후렴이 동일하여 B를 중복 없는 단일 구간 후보로 산출했습니다.')

    # 마지막 후렴 뒤에 절이 있다면 곡 구조의 예외 여부를 사용자에게 알림
    if last_chorus is not None and any(
        s['label'] == 'verse' and s['start'] >= last_chorus['end'] for s in segments
    ):
        warnings.append('마지막 후렴 이후에도 절이 검출되었습니다. 종료점의 적절성을 확인하십시오.')

    # 원본 분류를 보정하거나 실제 재생 모드로 강제 적용하지 않음
    return {
        'analysis_method': 'ai_playback_mode_probe_v1',
        'audio_path': ai_result.get('path'),
        'duration': duration,
        'duration_source': 'ai_segments_last_end',
        'bpm': ai_result.get('bpm'),
        'merged_segments': segments,
        'anchors': {
            'first_vocal': vocal,
            'first_verse': first_verse,
            'first_verse_chorus': verse_chorus,
            'last_chorus': last_chorus,
        },
        'playback_modes': modes,
        'playback_durations': {
            mode: round(sum(s['end'] - s['start'] for s in ranges), 6)
            if ranges is not None else None
            for mode, ranges in modes.items()
        },
        'review_required': True,
        'warnings': warnings,
    }


def main():
    # 기존 파일 덮어쓰기를 방지하고 별도의 실험 결과만 생성
    parser = argparse.ArgumentParser(description='AI 분석 기반 재생 모드 구간 산출 실험')
    parser.add_argument('ai_json', type=Path, help='All-In-One 분석 결과 JSON')
    parser.add_argument('--output', type=Path, required=True, help='신규 결과 JSON 경로')
    args = parser.parse_args()
    if not args.ai_json.is_file():
        parser.error('AI 분석 JSON 파일이 존재하지 않습니다.')
    if args.output.exists() or args.output.suffix.lower() != '.json':
        parser.error('존재하지 않는 새 JSON 출력 경로를 지정하십시오.')
    try:
        with args.ai_json.open('r', encoding='utf-8-sig') as file:
            ai_result = json.load(file)
        result = build_playback_modes(ai_result)
        # 직렬화 검증이 끝난 후에만 출력 파일 생성
        content = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as file:
            file.write(content + '\n')
    except (OSError, ValueError, TypeError) as error:
        parser.exit(1, f'구간 산출 실패: {error}\n')
    print(f'구간 산출 완료: {args.output}')
    for mode, name in [('A', '리믹스 모드'), ('B', '하이라이트 모드'), ('C', '원곡모드')]:
        ranges = result['playback_modes'][mode]
        if ranges is None:
            print(f'{mode} ({name}): 산출 보류')
        else:
            text = ' -> '.join(f"{s['start']:.2f}~{s['end']:.2f}초" for s in ranges)
            print(f"{mode} ({name}): {text} / {result['playback_durations'][mode]:.2f}초")
    for warning in result['warnings']:
        print(f'검수 참고: {warning}')
    print('검수 필요: True')


if __name__ == '__main__':
    main()
