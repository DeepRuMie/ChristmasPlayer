# 파일명: structure_probe.py
# 기능: 운영 서버와 분리된 음악 구조 분석 실험
from pathlib import Path
import argparse
import json
import time

import librosa
import numpy as np
from scipy.signal import find_peaks

HOP = 512
SR = 22050


def normalize_columns(x):
    # 각 특징 벡터의 크기 정규화
    return x / np.maximum(np.linalg.norm(x, axis=0), 1e-10)


def analyze_structure(path):
    # 음원을 읽기만 하고 원본 파일을 변경하지 않음
    y, sr = librosa.load(str(path), sr=SR, mono=True)
    duration = len(y) / sr
    if duration < 8 or not np.all(np.isfinite(y)) or np.max(np.abs(y)) < 1e-7:
        raise ValueError('8초 이상의 유효한 비무음 음원이 필요합니다.')
    # 스펙트럼 기반 음향 특징과 박자 추출
    power = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP)) ** 2
    mel = librosa.feature.melspectrogram(S=power, sr=sr, n_fft=2048)
    db = librosa.power_to_db(mel, ref=np.max)
    mfcc = librosa.feature.mfcc(S=db, n_mfcc=13)[1:]
    chroma = librosa.feature.chroma_stft(S=power, sr=sr, n_fft=2048, hop_length=HOP)
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    onset = librosa.onset.onset_strength(S=db, sr=sr, hop_length=HOP)
    tempo, beats = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=HOP, trim=False)
    bpm = float(np.asarray(tempo).reshape(-1)[0])
    n = min(mfcc.shape[1], chroma.shape[1], len(rms))
    mfcc, chroma, rms = mfcc[:, :n], chroma[:, :n], rms[:n]
    beats = np.unique(np.asarray(beats, dtype=int))
    beats = beats[(beats > 0) & (beats < n) & (beats * HOP / sr < duration)]
    beat_times = librosa.frames_to_time(beats, sr=sr, hop_length=HOP)
    # 0.5초 간격으로 집계하고 전후 4초의 특징 차이로 경계 후보 추출
    times = np.arange(0, duration, 0.5)
    frames = np.minimum(np.floor(times * sr / HOP).astype(int), n-1)
    ends = np.r_[frames[1:], n]
    z = (mfcc-mfcc.mean(axis=1, keepdims=True))/np.maximum(mfcc.std(axis=1, keepdims=True), 1e-6)
    log_rms = np.log(np.maximum(rms, 1e-6))
    log_rms = (log_rms-log_rms.mean())/max(float(log_rms.std()), 1e-6)
    features = np.vstack([normalize_columns(chroma), z/np.sqrt(z.shape[0]), log_rms[None,:]*0.35])
    grid = np.stack([features[:,a:max(a+1,b)].mean(axis=1) for a,b in zip(frames,ends)], axis=1)
    novelty = np.zeros(len(times))
    for i in range(8, len(times)-7):
        novelty[i] = np.linalg.norm(grid[:,i-8:i].mean(axis=1)-grid[:,i:i+8].mean(axis=1))
    peaks, _ = find_peaks(novelty, distance=12, prominence=max(float(novelty.max())*0.09, 1e-8))
    peaks = [int(i) for i in peaks if 4 <= times[i] <= duration-4]
    peaks = sorted(sorted(peaks, key=lambda i: novelty[i], reverse=True)[:16])
    boundaries = []
    for i in peaks:
        t = float(times[i])
        nearest = float(beat_times[np.argmin(np.abs(beat_times-t))]) if len(beat_times) else None
        boundaries.append({'time':round(t,3),'nearest_beat':round(nearest,3) if nearest is not None else None,'novelty':round(float(novelty[i]),4)})
    # 박자 동기화 특징의 자기유사도 행렬로 반복 구간 탐색
    edges = np.r_[0,beats,n]
    c = normalize_columns(np.stack([chroma[:,a:b].mean(axis=1) for a,b in zip(edges[:-1],edges[1:])],axis=1))
    m = normalize_columns(np.stack([z[:,a:b].mean(axis=1) for a,b in zip(edges[:-1],edges[1:])],axis=1))
    sim = np.clip(0.7*(c.T@c)+0.3*(m.T@m),-1,1)
    et = np.minimum(librosa.frames_to_time(edges,sr=sr,hop_length=HOP),duration)
    et[-1] = duration
    count = len(edges)-1
    pairs = []
    # 32/64박 길이의 비중첩 반복 구간을 비교 (후렴 확률이 아님)
    for k in (32,64):
        for lag in range(k,count-k+1):
            scores = np.convolve(np.diagonal(sim,offset=lag),np.ones(k)/k,mode='valid')
            for i in np.argsort(scores)[-8:][::-1]:
                j = int(i+lag)
                a,b,c0,d = map(float,et[[i,i+k,j,j+k]])
                if 8<=b-a<=40 and 8<=d-c0<=40:
                    pairs.append((float((scores[i]+1)/2),a,b,c0,d,k))
    pairs.sort(reverse=True)
    selected = []
    def overlap(a,b,c,d):
        return max(0,min(b,d)-max(a,c)) >= 0.5*min(b-a,d-c)
    for s,a,b,c0,d,k in pairs:
        if any(overlap(a,b,p[1],p[2]) and overlap(c0,d,p[3],p[4]) for p in selected):
            continue
        selected.append((s,a,b,c0,d,k))
        if len(selected)>=6:
            break
    return {'analysis_method':'librosa_structure_probe_v1','filename':path.name,
            'duration':round(duration,3),'bpm':round(bpm,2),'rms_energy':round(float(rms.mean()),4),
            'beat_positions':[round(float(t),3) for t in beat_times],
            'boundary_candidates':boundaries,
            'repetition_candidates':[{'similarity':round(s,4),'first':{'start':round(a,3),'end':round(b,3)},'second':{'start':round(c0,3),'end':round(d,3)},'beat_count':k} for s,a,b,c0,d,k in selected],
            'semantic_labels':None,'playback_modes':{'A':None,'B':None,'C':[{'start':0,'end':round(duration,3)}]},
            'review_required':True,
            'limitations':['경계 및 반복 구간은 추정 후보입니다.','1절·후렴·마디 경계의 의미론적 분류는 아직 수행하지 않습니다.','유사도는 후렴 확률이 아닙니다. A/B 구간은 검수 전 확정하지 않습니다.']}


def main():
    # 기존 운영 JSON에 덮어쓰지 않도록 새 파일만 허용
    parser = argparse.ArgumentParser(description='음악 구조 분석 독립 실험')
    parser.add_argument('audio',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not args.audio.is_file():
        parser.error('음원 파일이 존재하지 않습니다.')
    if args.output.exists() or args.output.suffix.lower()!='.json':
        parser.error('존재하지 않는 새 JSON 출력 경로를 지정하십시오.')
    started=time.perf_counter()
    result=analyze_structure(args.audio)
    result['elapsed_seconds']=round(time.perf_counter()-started,2)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as f:
        json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write('\n')
    print(f'분석 완료: {args.output}')
    print(f'경계 후보 {len(result["boundary_candidates"])}개, 반복 후보 {len(result["repetition_candidates"])}개, {result["elapsed_seconds"]}초')


if __name__=='__main__':
    main()
