# 파일명: analysis_pipeline_probe.py
# 기능: 기존 Librosa 분석, GPU 음악 구조 분석, 재생 구간 산출 통합
# 서버 및 독립 실행에서 공통 사용하며 원본 음원은 수정하지 않음
import argparse
import json
import math
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

# 서버에서 패키지로 불러오는 경우와 직접 실행하는 경우 모두 지원
if __package__:
    from .audio_analyzer import analyze_audio
    from .playback_mode_probe import build_playback_modes
else:
    from audio_analyzer import analyze_audio
    from playback_mode_probe import build_playback_modes

PROJECT_DIR = Path(__file__).resolve().parent.parent
AI_PYTHON = PROJECT_DIR / '.venv_structure' / 'Scripts' / 'python.exe'
MODEL = 'harmonix-all'

# AI 전용 가상환경에서만 실행하는 코드
AI_CODE = '''
import sys
from pathlib import Path
import torch
import allin1_infer

# GPU가 사용 불가능할 경우 CPU로 임의 전환하지 않음
if not torch.cuda.is_available():
    raise RuntimeError("CUDA is not available")
source = Path(sys.argv[1])
work = Path(sys.argv[2])
allin1_infer.analyze(
    str(source), model=sys.argv[3], device="cuda",
    out_dir=str(work / "result"),
    demix_dir=str(work / "demix"),
    spec_dir=str(work / "spec"), keep_byproducts=False,
)
'''


def run_ai_analysis(audio_path, work_dir, ai_python=AI_PYTHON):
    # 검증된 AI 가상환경을 별도 프로세스로 실행
    if not ai_python.is_file():
        raise FileNotFoundError(f'AI 가상환경을 찾을 수 없습니다: {ai_python}')
    subprocess.run(
        [str(ai_python), '-c', AI_CODE, str(audio_path), str(work_dir), MODEL],
        cwd=work_dir, check=True,
    )
    result_path = work_dir / 'result' / audio_path.with_suffix('.json').name
    with result_path.open('r', encoding='utf-8-sig') as file:
        result = json.load(file)
    if Path(result['path']).resolve() != audio_path.resolve():
        raise ValueError('AI 분석 결과의 음원 경로가 입력 음원과 일치하지 않습니다.')
    return result


def combine_results(audio_path, basic, ai_result, timings):
    # 기존 분석 결과 및 모델 원본 결과를 수정하지 않고 각각 보존
    playback = build_playback_modes(ai_result)
    duration = basic['duration']
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Librosa 음원 길이가 올바르지 않습니다.')
    warnings = list(playback['warnings'])
    difference = round(playback['duration'] - duration, 6)
    if difference != 0:
        warnings.append(f'AI와 Librosa 음원 길이 차이: {difference:+.6f}초. 실제 재생 전 확인이 필요합니다.')
    # 원본 모드 후보는 유지하되 실제 재생 시간 범위를 넘는 후보를 표시
    for mode in ('A', 'B'):
        ranges = playback['playback_modes'][mode]
        if ranges and any(s['end'] > duration for s in ranges):
            warnings.append(f'{mode} 모드 후보 종료점이 Librosa 음원 길이를 초과합니다.')
    return {
        'analysis_method': 'integrated_analysis_probe_v1',
        'audio_path': str(audio_path),
        'librosa': basic,
        'ai_model': MODEL,
        'ai_structure': ai_result,
        'playback': playback,
        'duration_difference': difference,
        'review_required': True,
        'warnings': warnings,
        'elapsed_seconds': timings,
    }


def analyze_integrated(audio_path, work_parent=None):
    # 서버와 독립 실험에서 공통으로 사용하는 분석 진입점
    audio_path = Path(audio_path).resolve()
    if not audio_path.is_file():
        raise FileNotFoundError(f'음원 파일을 찾을 수 없습니다: {audio_path}')
    if not AI_PYTHON.is_file():
        raise FileNotFoundError(f'AI 가상환경을 찾을 수 없습니다: {AI_PYTHON}')
    work_parent = Path(work_parent) if work_parent is not None else PROJECT_DIR / 'logs'
    work_parent.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    print('[1/3] Librosa 음향 분석', flush=True)
    basic = analyze_audio(audio_path)
    basic_end = time.perf_counter()
    print('[2/3] GPU 음악 구조 분석', flush=True)
    # 실행마다 격리된 임시 폴더를 사용하여 기존 AI JSON 재사용 및 덮어쓰기 방지
    with TemporaryDirectory(prefix='analysis_probe_', dir=work_parent) as temp:
        ai_result = run_ai_analysis(audio_path, Path(temp))
    ai_end = time.perf_counter()
    print('[3/3] 재생 구간 산출', flush=True)
    result = combine_results(audio_path, basic, ai_result, {
        'librosa': round(basic_end - start, 2),
        'ai': round(ai_end - basic_end, 2),
    })
    result['elapsed_seconds']['total'] = round(time.perf_counter() - start, 2)
    # 서버 저장 전에 유한한 JSON 값인지 확인
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    return result


def main():
    parser = argparse.ArgumentParser(description='음원 분석 파이프라인 통합 실험')
    parser.add_argument('audio', type=Path, help='분석할 음원 경로')
    parser.add_argument('--output', required=True, type=Path, help='신규 결과 JSON 경로')
    args = parser.parse_args()
    audio_path = args.audio.resolve()
    output = args.output.resolve()
    if not audio_path.is_file():
        parser.error('음원 파일이 존재하지 않습니다.')
    if output.exists() or output.suffix.lower() != '.json':
        parser.error('존재하지 않는 새 JSON 출력 경로를 지정하십시오.')
    if not AI_PYTHON.is_file():
        parser.error(f'AI 가상환경을 찾을 수 없습니다: {AI_PYTHON}')
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        result = analyze_integrated(audio_path, output.parent)
        basic = result['librosa']
        ai_result = result['ai_structure']
        content = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        # 모든 분석이 완료된 후 신규 결과만 저장
        with output.open('x', encoding='utf-8') as file:
            file.write(content + '\n')
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'통합 분석 실패: {error}\n')
    print(f'통합 분석 완료: {output}')
    print(f"BPM: Librosa={basic['bpm']}, AI={ai_result.get('bpm')}")
    for mode, ranges in result['playback']['playback_modes'].items():
        if ranges is None:
            print(f'{mode}: 산출 보류')
        else:
            text = ' -> '.join(f"{s['start']:.2f}~{s['end']:.2f}초" for s in ranges)
            print(f"{mode}: {text} / {result['playback']['playback_durations'][mode]:.2f}초")
    for warning in result['warnings']:
        print(f'검수 참고: {warning}')
    print(f"총 처리 시간: {result['elapsed_seconds']['total']:.2f}초")
    print('검수 필요: True')


if __name__ == '__main__':
    main()
