"use strict";
// 개발 08-02B. 미디어 객체, 서버 및 저장소에 접근하지 않는 계산 모듈
const ChristmasBpmEngine = (() => {
    const valid = x => Number.isFinite(x) && x >= 30 && x <= 300;
    const positive = x => Number.isFinite(x) && x > 0;
    const factors = [1, 0.5, 2];
    // 청취 검증을 반영해 감속과 가속의 허용 범위를 각각 20%로 설정한다.
    const limits = Object.freeze({minRate: 0.80, maxRate: 1.20});
    const agrees = (a,b) => factors.some(k => Math.abs(a*k-b) <= b*0.08+1e-9);

    function analyze(track, mode, duration = track?.audio?.duration ?? track?.duration) {
        if (!['A','B','C'].includes(mode)) throw new RangeError('재생 모드를 확인하세요.');
        const analysis = track?.analysis;
        const structure = analysis?.structure;
        const ai = structure?.bpm;
        const lib = analysis?.bpm ?? track?.bpm;
        const beats = structure?.beats;
        const source = track?.playback_modes?.[mode];
        // 플레이어의 범위 검사와 동일하게 잘못된 A/B 구간은 원곡으로 대체한다.
        const custom = mode !== 'C' && positive(duration) && Array.isArray(source) &&
            source.length > 0 && source.every((r,i) => Number.isFinite(r?.start) &&
                Number.isFinite(r.end) && r.start >= (i ? source[i-1].end : 0) &&
                r.start < duration && r.end > r.start && r.end <= duration+0.5);
        const ranges = custom ? source : [{start:0,end:duration}];
        const grid = positive(duration) && Array.isArray(beats) && beats.length >= 2 &&
            beats.every((t,i) => Number.isFinite(t) && t >= 0 && t <= duration+0.5 &&
                (!i || t > beats[i-1]));
        const intervals = [];
        let total=0, span=0, count=0;
        // 하이라이트 구간 사이의 공백은 별도의 비트로 계산하지 않는다.
        if (grid) for (const range of ranges) {
            const end = Math.min(range.end,duration);
            total += end-range.start;
            const times = beats.filter(t => t >= range.start && t <= end);
            if (times.length < 2) continue;
            span += times[times.length-1]-times[0];
            count += times.length-1;
            for (let i=1;i<times.length;i++) {
                const dt = times[i]-times[i-1];
                if (dt >= 0.2-1e-9 && dt <= 2+1e-9) intervals.push(dt);
            }
        }
        intervals.sort((a,b)=>a-b);
        function percentile(q) {
            const x = (intervals.length-1)*q, i = Math.floor(x);
            return intervals[i]+(intervals[Math.ceil(x)]-intervals[i])*(x-i);
        }
        const coverage = total ? span/total : 0;
        const enough = intervals.length >= 8 && intervals.length >= count*0.9 && coverage >= 0.7;
        const spread = enough ? (percentile(.9)-percentile(.1))/percentile(.5) : null;
        const local = enough ? Number((60/percentile(.5)).toFixed(6)) : null;
        const sources = [ai,lib].filter(valid);
        let referenceBpm = local ?? sources[0] ?? null;
        let referenceSource = enough ? 'beats' : valid(ai) ? 'ai' : valid(lib) ? 'librosa' : 'none';
        let quality;
        if (analysis?.analyzed === false || track?.audio_available === false || !valid(referenceBpm)) {
            referenceBpm = null;
            quality = 'unavailable';
            referenceSource = 'none';
        } else if (!enough) {
            quality = sources.length < 2 ? 'bpm_only_single' :
                agrees(lib,ai) ? 'bpm_only_agree' : 'bpm_only_conflict';
        } else if (spread > .20+1e-9) quality = 'variable_tempo';
        else if (spread > .10+1e-9) quality = 'variable_caution';
        else if (!sources.length) quality = 'stable_uncorroborated';
        else quality = sources.every(x=>agrees(local,x)) ? 'stable_corroborated' : 'stable_source_conflict';
        return {mode, fallback:mode !== 'C' && !custom, referenceBpm, referenceSource,
            quality, coverage, spread, intervalCount:intervals.length};
    }

    function plan(referenceBpm, targetBpm, {enabled=false, factor='auto'}={}) {
        if (!positive(targetBpm) || targetBpm < 80 || targetBpm > 220)
            throw new RangeError('목표 박자는 80~220 사이여야 합니다.');
        if (typeof enabled !== 'boolean' || (factor !== 'auto' && !factors.includes(factor)))
            throw new TypeError('보정 설정을 확인하세요.');
        if (!enabled || !valid(referenceBpm)) return {
            status:enabled?'unavailable':'off', targetBpm, factor:null, rate:1,
            requiredRate:null, effectiveBpm:null, achievedBpm:null, errorBpm:null, rhythm:'unknown'
        };
        // 먼저 허용 한계에서 남는 오차를 비교하고 동률이면 원속도에 가까운 후보를 택한다.
        const candidates = (factor==='auto'?factors:[factor]).map(k=>{
            const effectiveBpm = referenceBpm*k;
            const requiredRate = targetBpm/effectiveBpm;
            const rate = Math.max(limits.minRate,Math.min(limits.maxRate,requiredRate));
            const achievedBpm = effectiveBpm*rate;
            const errorBpm = achievedBpm-targetBpm;
            return {targetBpm, factor:k, effectiveBpm, requiredRate, rate, achievedBpm, errorBpm,
                status:Math.abs(requiredRate-rate)<=1e-9?'exact':'partial',
                rhythm:k===1?'direct':'unverified_multiple'};
        });
        return candidates.sort((a,b)=>{
            const delta = Math.abs(a.errorBpm)-Math.abs(b.errorBpm);
            return Math.abs(delta)>1e-9 ? delta :
                Math.abs(Math.log(a.requiredRate))-Math.abs(Math.log(b.requiredRate));
        })[0];
    }

    function evaluate(track, mode, targetBpm, options={}) {
        const info = analyze(track,mode,options.duration);
        return {...info,...plan(info.referenceBpm,targetBpm,options)};
    }
    return Object.freeze({analyze,plan,evaluate,limits});
})();
