"use strict";

// STEP 12-7/8: 곡 사이 전환의 실제 음원 경계와 논리적 페이드 시간 분리.
// 기존 재생 엔진과 서버 전환 API를 유지한다. STEP 12-8-2: 동일 곡 내부도 중앙 배치한다.
(() => {
    if (location.protocol === 'file:') return;
    const base = ChristmasPlayerAudioBase.prototype;
    const originalTick = base.mediaTick;
    const originalSync = base.syncAudioUI;
    const originalToggle = base.toggleAudio;
    const originalCancel = base.cancelCrossfade;
    const PRELOAD_LEAD = 18;
    // 자동 길이는 준비 이후에 결정되므로 준비/정기 조회 보호에는 최대 길이를 사용한다.
    const AUTO_MAX = 7, AUTO_MIN = 2, AUTO_DRIFT_LIMIT = .12;
    // 개발 07-02: 재생 직후의 시계 지연과 지속적인 재생 장애를 구분한다.
    const INCOMING_STARTUP_MS = 650, INCOMING_STALL_MS = 650;
    const INCOMING_SOFT_DRIFT = .30, INCOMING_HARD_DRIFT = .65, INCOMING_DRIFT_HOLD_MS = 250;
    const fadeWindow = view => view.auto ? AUTO_MAX : view.fadeDuration();
    const fadeConfig = view => view.auto ? 'auto' : `manual:${view.fadeDuration()}`;
    // STEP 12-8-3: 유휴 조회와 전환 준비/인계가 같은 API 잠금을 경쟁하지 않도록 한다.
    // 진단 기록은 브라우저 메모리에만 최대 240건 보존한다.
    const diagnostics = [];
    function record(view, type, reason = '', f = view?.crossfade) {
        const s = view?.session, a = s?.audio, b = f?.prepared?.audio;
        diagnostics.push({at:new Date().toISOString(),type,reason,hidden:document.hidden,
            song:s?.songId??null,next:f?.target?.song_id??null,mode:s?.mode??null,phase:f?.phase??null,
            outTime:a?.currentTime??null,inTime:b?.currentTime??null,plan:f?.plan??null,
            outReady:a?.readyState??null,inReady:b?.readyState??null,
            outPaused:a?.paused??null,inPaused:b?.paused??null,busy:!!view?.provider?.busy,
            stale:!!view?.provider?.stale,queueBusy:!!view?.queueWriteBusy});
        if (diagnostics.length>240) diagnostics.shift();
    }
    window.ChristmasPlayerFadeDiagnostics = Object.freeze({
        read:()=>JSON.parse(JSON.stringify(diagnostics)),
        download:()=>{
            const blob=new Blob([JSON.stringify(diagnostics,null,2)],{type:'application/json'});
            const url=URL.createObjectURL(blob), a=document.createElement('a');
            a.href=url;a.download='crossfade_diagnostics.json';a.click();
            setTimeout(()=>URL.revokeObjectURL(url),1000);
        }
    });
    document.addEventListener('visibilitychange',()=>record(null,'visibility',document.hidden?'hidden':'visible'));
    window.addEventListener('pagehide',()=>record(null,'pagehide'));
    base.cancelCrossfade = function(failed=false) {
        if (this.crossfade) record(this,'cancel',this.crossfade.failureReason||
            (failed?'failed-unspecified':'cancelled-by-state-or-control'));
        return originalCancel.call(this,failed);
    };
    function cancel(view,reason,failed=true) {
        if (view.crossfade) view.crossfade.failureReason=reason;
        view.cancelCrossfade(failed);
    }
    // 정기 조회만 짧게 유예한다. 오류 복구/사용자 명령과 서버 예약 검증은 그대로 수행한다.
    function protectsTransition(view) {
        const s=view.session,f=view.crossfade;
        if (!s || s.terminal || s.fallback || !['A','B'].includes(s.mode) ||
            s.index!==s.ranges.length-1 || view.provider.stale || view.queueUncertain ||
            view.addUncertain || view.panelUncertain || view.pendingSettings?.length) return false;
        const candidate=view.fadeCandidate();
        const remaining=s.ranges[s.index].end-s.audio.currentTime;
        const protectedNow=f?.phase==='fading' || (!s.audio.paused && !s.audio.seeking &&
            !s.audio.error && candidate && remaining>-.1 && remaining<=fadeWindow(view)+PRELOAD_LEAD &&
            view.fadeFailedKey!==candidate.key);
        if (!protectedNow) { s.idleFadePollSince=null; return false; }
        // 재생 위치가 멈춘 예외 상황에서도 서버 조회를 무기한 막지 않는다.
        const now=performance.now();
        if (s.idleFadePollSince==null) s.idleFadePollSince=now;
        return now-s.idleFadePollSince<30000;
    }
    // 기존 유휴/분석 진행/연결 복구 간격은 유지한다. 전환 중 정기 조회만 재예약한다.
    ChristmasPlayerServerView.prototype.scheduleStatusRefresh = function(force=false,delay=null) {
        clearTimeout(this.statusTimer);
        const active=this.state().requests.some(r=>['queued','downloading','analyzing'].includes(r.processing_state));
        const failures=this.statusFailures||0;
        const interval=failures?Math.min(30000,3000*2**Math.min(failures-1,4)):(force||active||this.provider.stale?3000:30000);
        this.statusTimer=setTimeout(async()=>{
            if (protectsTransition(this)) { this.scheduleStatusRefresh(force,1000); return; }
            if(this.addWriteBusy||this.panelWriteBusy||this.panelRefreshBusy||this.queueWriteBusy||this.pendingSettings?.length||this.gestureBusy||this.provider.busy){this.scheduleStatusRefresh(true);return}
            try{
                this.applyServerState(await this.provider.refresh());
                this.statusFailures=0;
            }catch(error){
                this.statusFailures=(this.statusFailures||0)+1;
                this.connectionLabel('재연결 대기',this.provider.initialized?'마지막 조회 데이터 유지 · 변경 제한':'실제 데이터 조회 실패 · 자동 재조회 중');
                if(this.statusFailures===1)this.error('서버 연결을 확인할 수 없습니다. 자동으로 다시 조회합니다.');
                this.addFormUpdate?.();
                if($('modal').open&&this.panel!=='add')this.renderPanel();
            }finally{this.scheduleStatusRefresh()}
        },delay??interval);
    };
    const EPS = 0.001;
    const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

    // 마디 내 박자 순번이 확인된 비트만 사용한다. 순번이 없으면 실제 다운비트만 사용한다.
    // 중앙 이동은 최대 0.5초, 탐색 범위는 중앙 양옆 최대 0.65초로 제한한다.
    function phaseBeats(track, center, low, high, length) {
        const st=track?.analysis?.structure, beats=st?.beats, positions=st?.beat_positions;
        const radius=Math.min(.65,length/2), result=[];
        const add=(t,beat)=>{
            if(Number.isFinite(t)&&Number.isInteger(beat)&&beat>0&&t>=low-EPS&&t<=high+EPS&&Math.abs(t-center)<=radius+EPS)
                result.push({t,beat});
        };
        if(Array.isArray(beats)&&Array.isArray(positions)&&beats.length===positions.length) {
            for(let i=0;i<beats.length;i++)add(beats[i],positions[i]);
        } else if(Array.isArray(st?.downbeats)) {
            for(const t of st.downbeats)add(t,1);
        }
        return result;
    }
    function matchingPhase(outTrack,inTrack,outCenter,inCenter,outLow,outHigh,inLow,inHigh,length,usable) {
        const left=phaseBeats(outTrack,outCenter,outLow,outHigh,length);
        const right=phaseBeats(inTrack,inCenter,inLow,inHigh,length);
        const originalIn=inCenter-length/2, maxShift=Math.min(.5,length/2);
        let best=null;
        for(const a of left)for(const b of right) {
            if(a.beat!==b.beat)continue;
            const incoming=originalIn+(b.t-inCenter)-(a.t-outCenter);
            const shift=Math.abs(incoming-originalIn);
            if(shift>maxShift+EPS||!usable(incoming))continue;
            // 분석 중앙점에서 지나치게 멀어지지 않는 후보 중 첫 박, 세 번째 박을 우선한다.
            const rank=a.beat===1?0:a.beat===3?1:2;
            const distance=Math.abs(a.t-outCenter)+Math.abs(b.t-inCenter)+shift;
            if(!best||rank<best.rank||(rank===best.rank&&distance<best.distance-EPS))
                best={outBeat:a.t,inBeat:b.t,beat:a.beat,incoming,rank,distance};
        }
        return best;
    }

    // 분석 구간은 수정하지 않는다. 페이드 계획에서만 분석 경계 안팎의 구간을 사용한다.
    function planTransition(outTrack, inTrack, outRange, inRange, outDuration, inDuration, length) {
        if (!outRange || !inRange || ![outRange.start, outRange.end, inRange.start,
            inRange.end, outDuration, inDuration, length].every(Number.isFinite) || length <= 0) return null;
        const outEnd = Math.min(outRange.end, outDuration);
        const inStart = inRange.start;
        // STEP 12-8-1: 분석 종료점과 시작점을 논리적 페이드 중앙에 둔다.
        // A는 분석 종료점보다 최대 절반만 앞당기며, 추가 당김 없이 부족한 끝부분을 무음으로 둔다.
        // B도 부족한 시작부분은 음수 논리 위치로 두고 기존 볼륨 곡선을 유지한다.
        const start = Math.max(outRange.start, outEnd - length / 2);
        const originalIn = inStart - length / 2;
        const end = start + length;
        const inLimit = Math.min(inRange.end, inDuration);
        if (start >= outDuration || inStart < 0 || inStart >= inLimit) return null;
        // A의 논리적 중앙은 유지하고 B만 제한적으로 이동한다. 다른 박자 순번은 강제로 맞추지 않는다.
        const outCenter=start+length/2, inCenter=inStart;
        const match=matchingPhase(outTrack,inTrack,outCenter,inCenter,start,Math.min(end,outDuration),
            Math.max(0,originalIn),Math.min(originalIn+length,inLimit),length,
            proposed=>proposed+length>=inStart-EPS&&proposed+length<inLimit-.05);
        const incoming=match?.incoming??originalIn;
        if(incoming+length<-EPS||incoming+length>=inLimit-.05)return null;
        return {length,outStart:start,outEnd:end,outPhysicalEnd:Math.min(end,outDuration),
            inStart:incoming,inEnd:incoming+length,inLimit,delay:Math.max(0,-incoming),
            outBeat:match?.outBeat??null,inBeat:match?.inBeat??null,beat:match?.beat??null,
            offset:originalIn-incoming,aligned:!!match,downbeats:match?.beat===1};
    }

    // STEP 14: 전환 경계에 가까운 실제 비트 간격의 중앙값을 우선 사용한다.
    // 분석 BPM은 국소 비트 간격을 구할 수 없을 때만 대체값으로 사용한다.
    function localPeriod(track, center) {
        const structure=track?.analysis?.structure, beats=structure?.beats;
        const intervals=[];
        if (Array.isArray(beats)) for (let i=1;i<beats.length;i++) {
            const a=beats[i-1], b=beats[i];
            if (!Number.isFinite(a) || !Number.isFinite(b)) continue;
            const period=b-a, distance=Math.abs((a+b)/2-center);
            if (period>=.25 && period<=1.5 && distance<=4) intervals.push({period,distance});
        }
        const median = values => {
            const a=values.slice().sort((x,y)=>x-y), i=Math.floor(a.length/2);
            return a.length%2?a[i]:(a[i-1]+a[i])/2;
        };
        if (intervals.length>=3) {
            const values=intervals.sort((a,b)=>a.distance-b.distance).slice(0,6).map(x=>x.period);
            const period=median(values), variation=median(values.map(v=>Math.abs(v-period)));
            return {period,variation,source:'local-beats'};
        }
        for (const bpm of [structure?.bpm,track?.analysis?.bpm,track?.bpm]) {
            if (Number.isFinite(bpm) && bpm>=40 && bpm<=240) return {period:60/bpm,variation:0,source:'bpm'};
        }
        return null;
    }

    function autoTransition(outTrack,inTrack,outRange,inRange,outDuration,inDuration) {
        if (!outRange || !inRange || ![outRange.start,outRange.end,inRange.start,inRange.end,outDuration,inDuration].every(Number.isFinite)) return null;
        const outEnd=Math.min(outRange.end,outDuration), inLimit=Math.min(inRange.end,inDuration);
        const cap=Math.min(AUTO_MAX,2*(outEnd-outRange.start),2*(inLimit-inRange.start-.06));
        if (cap<AUTO_MIN) return null;
        const a=localPeriod(outTrack,outEnd), b=localPeriod(inTrack,inRange.start);
        const choices=[];
        if (a && b) {
            // 중앙 정렬 뒤 양 끝에서 누적될 박자 차이를 추정한다. 속도/음정은 변경하지 않는다.
            const driftPerBeat=Math.abs(a.period-b.period)+a.variation+b.variation;
            const period=(a.period+b.period)/2;
            // 박자 차이가 작은 경우에만 두 마디까지 길게 전환한다. 그 외에는 최소 2초를 사용한다.
            if (4*driftPerBeat<=AUTO_DRIFT_LIMIT && 8*period>=AUTO_MIN && 8*period<=cap)
                choices.push({beats:8,length:8*period});
            if (2*driftPerBeat<=AUTO_DRIFT_LIMIT && 4*period>=AUTO_MIN && 4*period<=cap)
                choices.push({beats:4,length:4*period});
        } else {
            // 박자 정보를 충분히 얻지 못하면 기존 2초 정책으로 대체한다.
            choices.push({beats:null,length:2});
        }
        const attempted=new Set();
        let firstValid=null;
        // 적정 박자 수를 우선하되 2초 미만은 허용하지 않는다. 확보할 수 없으면 자연 전환한다.
        for (const choice of [...choices,{beats:null,length:AUTO_MIN}]) {
            const length=choice.length;
            if (attempted.has(length)) continue;
            attempted.add(length);
            const plan=planTransition(outTrack,inTrack,outRange,inRange,outDuration,inDuration,length);
            if (!plan) continue;
            const result={...plan,auto:true,nominalBeats:choice.beats,
                outPeriod:a?.period??null,inPeriod:b?.period??null,
                outPeriodSource:a?.source??null,inPeriodSource:b?.source??null,
                estimatedEdgeDrift:a&&b?length/(a.period+b.period)*(Math.abs(a.period-b.period)+a.variation+b.variation):null};
            if (plan.aligned) return result;
            if (!firstValid) firstValid=result;
        }
        return firstValid;
    }

    // 개발 08-01-1: 정상 중앙 정렬은 유지하며 강박(1)과 중강박(3)이 겹칠 때만 보정한다.
    function correctHighlightAccent(track,outStart,originalIn,length,match,usable) {
        // 이미 동일한 강박 또는 중강박을 중심에 정렬한 경우 기존 계획을 그대로 사용한다.
        if(match&&(match.beat===1||match.beat===3))return null;
        const st=track?.analysis?.structure,beats=st?.beats,positions=st?.beat_positions;
        if(!Array.isArray(beats)||!Array.isArray(positions)||beats.length!==positions.length)return null;
        if(!beats.every((t,i)=>Number.isFinite(t)&&t>=0&&(!i||t>beats[i-1])))return null;
        const accents=beats.map((t,i)=>({t,beat:positions[i]})).filter(x=>x.beat===1||x.beat===3);
        const half=length/2,center=outStart+half,radius=Math.min(.65,half);
        const start=match?.incoming??originalIn;
        const left=accents.filter(x=>Math.abs(x.t-center)<=radius+EPS);
        const right=accents.filter(x=>Math.abs(x.t-(start+half))<=radius+EPS);
        // 중앙 주변에서 실제로 거의 동시에 나타나는 1↔3만 문제로 판단한다.
        const collision=left.some(x=>right.some(y=>x.beat!==y.beat&&
            Math.abs((x.t-outStart)-(y.t-start))<=.10+EPS));
        if(!collision)return null;
        // 기존 0.5초 탐색으로 해결하지 못한 반 마디 충돌에서만 범위를 확장한다.
        // 분석 경계, 같은 음원의 비중첩 조건 및 페이드 길이의 절반을 넘지 않는다.
        const maxShift=Math.min(1.5,half);
        const candidates=accents.filter(x=>x.t>=originalIn-maxShift-EPS&&
            x.t<=originalIn+length+maxShift+EPS);
        let best=null;
        for(const x of left)for(const y of candidates){
            if(x.beat!==y.beat)continue;
            const incoming=y.t-(x.t-outStart),shift=Math.abs(incoming-originalIn);
            if(shift>maxShift+EPS||!usable(incoming))continue;
            const rank=x.beat===1?0:1;
            const distance=Math.abs(x.t-center)+Math.abs(y.t-(originalIn+half))+shift;
            if(!best||rank<best.rank||(rank===best.rank&&distance<best.distance-EPS))
                best={outBeat:x.t,inBeat:y.t,beat:x.beat,incoming,rank,distance};
        }
        // 범위 안에서 해결할 수 없다면 원래 전환을 유지한다. 강제 건너뛰기나 음량 변경은 하지 않는다.
        return {match:best,corrected:!!best};
    }

    // 개발 08-01-2: 실제 중첩되는 구간의 강박·중강박 충돌만 검사한다.
    // 중앙점, 페이드 길이, 볼륨 곡선 및 곡 간 전환은 유지한다.
    function correctHighlightAccentOverlap(track,outStart,originalIn,length,match,usable) {
        const st=track?.analysis?.structure,beats=st?.beats,positions=st?.beat_positions;
        if(!Array.isArray(beats)||!Array.isArray(positions)||beats.length!==positions.length)return null;
        if(!beats.every((t,i)=>Number.isFinite(t)&&t>=0&&(!i||t>beats[i-1])))return null;
        const grid=beats.map((t,i)=>({t,beat:positions[i]})).filter(x=>Number.isInteger(x.beat)&&x.beat>0);
        const accent=x=>x.beat===1||x.beat===3;
        const half=length/2,center=outStart+half,radius=Math.min(.65,half);
        const left=grid.filter(x=>x.t>=outStart-EPS&&x.t<=outStart+length+EPS);
        const maxShift=Math.min(1.5,half);
        const right=grid.filter(x=>x.t>=originalIn-maxShift-.10-EPS&&
            x.t<=originalIn+length+maxShift+.10+EPS);
        // 강박 또는 중강박이 다른 순번과 거의 동시에 겹치는 경우만 충돌로 센다.
        // 약박끼리의 차이는 개입하지 않으며 분석값의 100ms 허용 오차를 유지한다.
        const inspect=incoming=>{
            const result={matched:0,conflicts:0};
            for(const x of left){
                const time=incoming+(x.t-outStart);
                let nearest=null,distance=.10+EPS;
                for(const y of right){
                    if(y.t<incoming-EPS||y.t>incoming+length+EPS)continue;
                    const delta=Math.abs(y.t-time);
                    if(delta<=distance){nearest=y;distance=delta;}
                }
                if(!nearest||(!accent(x)&&!accent(nearest)))continue;
                if(x.beat===nearest.beat)result.matched++;
                else result.conflicts++;
            }
            return result;
        };
        const start=match?.incoming??originalIn,before=inspect(start);
        // 이미 강박·중강박이 충돌하지 않는 계획에는 개입하지 않는다.
        if(!before.conflicts)return null;
        // 기존 중앙 후보를 먼저 검토하고, 중앙 근처에 없을 때만 중첩 범위로 확장한다.
        // 실제 1↔4, 3↔2와 같은 경우에도 동일 강박/중강박으로 정렬할 수 있다.
        let best=null;
        for(const x of left){
            if(!accent(x))continue;
            for(const y of right){
                if(x.beat!==y.beat)continue;
                const incoming=y.t-(x.t-outStart),shift=Math.abs(incoming-originalIn);
                if(shift>maxShift+EPS||!usable(incoming))continue;
                const after=inspect(incoming);
                // 기존에 맞던 강박까지 훼손하거나 다른 강박 충돌을 남기는 후보는 선택하지 않는다.
                if(after.conflicts!==0||after.matched<Math.max(1,before.matched))continue;
                const band=Math.abs(x.t-center)<=radius+EPS?0:1;
                const rank=x.beat===1?0:1;
                const distance=Math.abs(x.t-center)+Math.abs(y.t-(originalIn+half))+shift;
                if(!best||band<best.band||(band===best.band&&(rank<best.rank||
                    (rank===best.rank&&distance<best.distance-EPS))))
                    best={outBeat:x.t,inBeat:y.t,beat:x.beat,incoming,band,rank,distance,after};
            }
        }
        // 같은 박으로 정렬 가능한 후보가 없다면 종전 계획을 그대로 사용한다.
        return {match:best,corrected:!!best,before,after:best?.after??before};
    }

    // STEP 12-8-2: 기존 두 마디/수동 상한/생략 구간 제약으로 결정된 길이를 유지한다.
    // 동일 음원 내부에서는 실제 두 구간의 경계 안팎을 절반씩 사용한다.
    function centeredHighlightPlan(track, a, b, duration, auto, manual) {
        const legacy=planHighlightJoin(track,a,b,auto,manual);
        if(!a||!b||!Number.isFinite(duration)||duration<=0)return null;
        const cap=highlightJoinCap(track,a,b,auto,manual);
        if(cap===null||(!auto&&!legacy))return null;
        const limit=Math.min(b.end,duration);
        // 자동은 최소 2초, 최대 7초와 기존 두 마디/생략 구간 상한을 동시에 만족해야 한다.
        // 수동은 이전 계획에서 정해진 길이를 그대로 유지한다.
        const maxLength=Math.min(cap,auto?AUTO_MAX:Infinity,2*(a.end-a.start),2*(limit-b.start-.06));
        const length=Math.min(maxLength,auto?Math.max(AUTO_MIN,legacy?.length??AUTO_MIN):legacy.length);
        if(!Number.isFinite(length)||length<(auto?AUTO_MIN:.3))return null;
        const outStart=a.end-length/2, outEnd=outStart+length;
        const originalIn=b.start-length/2;
        // 동일 음원 내부의 중복 재생과 범위 초과를 방지한다.
        const usable=start=>start>=0&&start>=outEnd-EPS&&start+length<limit-.05;
        if(outStart<a.start-EPS||outEnd>duration||!usable(originalIn))return null;
        const withinBounds=candidate=>usable(candidate)&&candidate+length>=b.start-EPS;
        let match=matchingPhase(track,track,a.end,b.start,outStart,outEnd,originalIn,originalIn+length,length,withinBounds);
        // 기존 자동 계획도 없고 동일 박자도 확인할 수 없으면 기존 구간 이동으로 복귀한다.
        if(auto&&!legacy&&!match)return null;
        // 기존 보정 결과를 먼저 확보한다. 추가 검사가 실패해도 기존 보정을 되돌리지 않는다.
        const prior=correctHighlightAccent(track,outStart,originalIn,length,match,withinBounds);
        if(prior?.corrected)match=prior.match;
        const extra=correctHighlightAccentOverlap(track,outStart,originalIn,length,match,withinBounds);
        if(extra?.corrected)match=extra.match;
        const correction=extra?.corrected?extra:prior?.corrected?prior:extra??prior;
        const inStart=match?.incoming??originalIn;
        return {length,outStart,outEnd,inStart,inEnd:inStart+length,
            outBeat:match?.outBeat??null,inBeat:match?.inBeat??null,aligned:!!match,
            offset:originalIn-inStart,beat:match?.beat??null,downbeats:match?.beat===1,
            ...(correction?{accentCorrection:correction.corrected?'corrected':'unresolved'}:{}),
            ...(extra?{accentAlignment:{before:extra.before,after:extra.after,
                status:extra.corrected?'corrected':'unresolved'}}:{})};
    }

    // 기존 하이라이트 준비·재생·미디어 인계·취소 처리는 건드리지 않는다.
    // 동일 구간의 계획 객체를 유지해야 진행 중인 페이드가 취소되지 않는다.
    ChristmasPlayerAudioView.prototype.highlightPlan = function(s) {
        const key = JSON.stringify(['centered-v3-accent',s.index,this.auto,this.fade,s.audio.duration]);
        if (s.highlightPlanKey !== key) {
            s.highlightPlanKey = key;
            s.highlightPlan = centeredHighlightPlan(s.highlightTrack,s.ranges[s.index],
                s.ranges[s.index+1],s.audio.duration,this.auto,this.fade);
        }
        return s.highlightPlan;
    };

    // 실제 재생 가능한 부분과 관계없이 같은 논리적 길이로 등전력 이득을 계산한다.
    const gains = (elapsed,length) => equalPowerGains(clamp(elapsed/length,0,1));
    const physicalEnd = (s, f) => !!s.audio.ended || s.audio.currentTime >= f.plan.outPhysicalEnd - EPS;
    const applicable = (view, s, f, allowSeeking=false) => view.session === s && view.crossfade === f &&
        view.fadeCandidate()?.key === f.key && !view.provider.stale && !view.queueUncertain &&
        !view.addUncertain && !view.panelUncertain && !view.audioTransition &&
        !view.pendingSettings?.length && (allowSeeking || !s.audio.seeking) && !s.audio.error;

    // 원본 재생 객체를 준비한 뒤 논리적 시작 위치의 실제 구간을 미리 탐색한다.
    base.preloadCrossfade = async function(candidate) {
        const s = this.session;
        const f = {...candidate, controller:new AbortController(), phase:'loading', prepared:null,
            outGain:1, inGain:0, plan:null, outgoing:s, started:false, tailAt:null};
        this.crossfade = f;
        record(this,'preload');
        try {
            const p = await this.prepareAudio(candidate.target,candidate.mode,{signal:f.controller.signal});
            if (this.crossfade !== f) { releaseAudio(p.audio); return; }
            f.prepared = p;
            p.audio.volume = .25;
            if (p.fallback || Math.abs(p.audio.volume-.25)>.01) { cancel(this,p.fallback?'fallback-ranges':'volume-unsupported'); return; }
            // 현재곡 분석값은 고정된 재생 분석을 사용한다. 전체 재생 이력을 다시 복제하지 않는다.
            const outTrack=(this.provider.transitionState?.()??this.state()).current;
            f.fadeConfig=fadeConfig(this);
            const plan = this.auto ? autoTransition(outTrack,candidate.target,s.ranges[s.index],p.ranges[0],
                s.audio.duration,p.audio.duration) : planTransition(outTrack,candidate.target,s.ranges[s.index],p.ranges[0],
                s.audio.duration,p.audio.duration,this.fadeDuration());
            if (!plan) { cancel(this,'invalid-transition-plan'); return; }
            f.plan = plan;
            this.setAudioVolume(p.audio,0);
            const position = Math.max(0,plan.inStart);
            if (Math.abs(p.audio.currentTime-position) > EPS) {
                p.audio.currentTime = position;
                await waitForMedia(p.audio,()=>!p.audio.seeking&&p.audio.readyState>=2,
                    ['seeked','loadeddata','canplay'],15000,f.controller.signal);
            }
            if (this.crossfade !== f) return;
            // 이미 실행 중인 정기 조회는 중단하지 않고 완료를 기다린다.
            // API 잠금 경쟁으로 준비곡을 영구 실패 처리하는 상황을 방지한다.
            const waitAt = performance.now();
            if (this.provider.busy) record(this,'wait-refresh','provider-busy');
            while (this.provider.busy && applicable(this,s,f) && !s.audio.paused &&
                s.audio.currentTime < plan.outStart-.15 && performance.now()-waitAt<12000) {
                await new Promise(resolve=>setTimeout(resolve,50));
            }
            if (!applicable(this,s,f) || s.audio.paused) {
                if (this.crossfade===f) cancel(this,'state-changed-before-refresh',false);
                return;
            }
            if (this.provider.busy) { cancel(this,'refresh-slot-timeout'); return; }
            if (!this.canQueueWrite()) { cancel(this,'write-blocked-before-refresh',false); return; }
            // 정확한 시작점에서 네트워크 조회를 기다리지 않도록 미리 검증한다.
            const latest = await this.provider.refresh();
            if (this.crossfade !== f) return;
            this.applyServerState(latest);
            if (!applicable(this,s,f) || s.audio.paused || !this.canQueueWrite()) {
                if (this.crossfade === f) cancel(this,'state-changed-after-refresh',false); return;
            }
            f.phase = 'ready';
            record(this,'ready');
        } catch (error) {
            if (this.crossfade === f) {
                const remaining=s.ranges[s.index].end-s.audio.currentTime;
                // 준비 단계의 일시적 실패만 충분한 여유가 있을 때 한 번 재시도한다.
                const retry=s.idleFadeRetry;
                const allowed=remaining>(f.plan?.length??fadeWindow(this))/2+4 && !s.audio.paused &&
                    (!retry || retry.key!==f.key);
                if (allowed) s.idleFadeRetry={key:f.key,after:performance.now()+1000};
                cancel(this,'preload-error:'+String(error?.code||error?.name||'unknown')+':'+String(error?.message||'').slice(0,180),!allowed);
            }
        }
    };

    // A의 실제 재생 시간이 끝난 뒤에도 논리적 시간은 이어진다.
    function elapsed(s,f,now) {
        if (f.tailAt !== null) return f.tailElapsed + Math.max(0,(now-f.tailAt)/1000);
        const value = Math.max(0,s.audio.currentTime-f.plan.outStart);
        if (physicalEnd(s,f) && f.plan.outPhysicalEnd < f.plan.outEnd-EPS) {
            f.tailAt = now;
            f.tailElapsed = Math.max(value,f.plan.outPhysicalEnd-f.plan.outStart);
            return f.tailElapsed;
        }
        return value;
    }

    // B의 음수 위치는 실제 seek 대신 무음 대기로 표현한다.
    // 재생 시작 순간에도 처음 설정한 논리적 볼륨 곡선의 이득을 사용한다.
    async function startIncoming(view,s,f) {
        if (f.started || f.starting) return;
        f.starting = true;
        const audio = f.prepared.audio;
        try {
            const wanted = Math.max(0,f.plan.inStart);
            if (wanted >= f.plan.inLimit-.03) throw new Error('다음 곡의 재생 구간을 초과했습니다.');
            // 실제 음원의 첫 부분을 잘라내지 않는다. 준비 위치와 다른 경우에만 탐색한다.
            if (Math.abs(audio.currentTime-wanted) > .09) {
                audio.currentTime = wanted;
                await waitForMedia(audio,()=>!audio.seeking&&audio.readyState>=2,
                    ['seeked','loadeddata','canplay'],15000,f.controller.signal);
            }
            if (!applicable(view,s,f)) { if (view.crossfade===f) view.cancelCrossfade(); return; }
            const g = gains(elapsed(s,f,performance.now()),f.plan.length);
            f.inGain = g.in;
            view.setAudioVolume(audio,g.in);
            await audio.play();
            if (view.crossfade !== f) return;
            if (!applicable(view,s,f)) { view.cancelCrossfade(); return; }
            f.started = true;
            f.startedAt = performance.now();
            f.incomingProgressTime = audio.currentTime;
            f.incomingAdvanceAt = f.startedAt;
            record(view,'incoming-started');
        } catch (error) { if (view.crossfade===f) cancel(view,'incoming-play-error:'+String(error?.name||'unknown')); }
        finally { f.starting = false; }
    }

    // 작은 초기 오차는 페이드 계획을 변경하지 않고 기록만 한다.
    // 진행 중인 음원의 위치를 강제로 탐색하거나 재생 속도를 바꾸지 않는다.
    function incomingFailure(view,f,e,now) {
        if (!f.started) return null;
        const audio=f.prepared.audio, age=now-f.startedAt;
        // 기존의 탐색/버퍼 부족 차단 조건은 완화하지 않는다.
        if (age>250 && (audio.seeking || audio.readyState<2))
            return audio.seeking?'incoming-seeking':'incoming-buffering';
        const time=audio.currentTime;
        if (!Number.isFinite(time)) return 'incoming-time-invalid';
        if (f.incomingAdvanceAt===undefined || time>f.incomingProgressTime+.02) {
            f.incomingProgressTime=time; f.incomingAdvanceAt=now;
        }
        const drift=time-(f.plan.inStart+e), magnitude=Math.abs(drift);
        if (age>=INCOMING_STARTUP_MS && now-f.incomingAdvanceAt>=INCOMING_STALL_MS)
            return 'incoming-stalled:'+String(Math.round(now-f.incomingAdvanceAt))+'ms';
        if (age>250 && magnitude>INCOMING_SOFT_DRIFT && !f.incomingDriftLogged) {
            f.incomingDriftLogged=true;
            record(view,'incoming-drift-tolerated',String(drift.toFixed(3))+'s:'+ (age<INCOMING_STARTUP_MS?'startup':'monitoring'));
        }
        // 0.65초 이상의 큰 오차만 안정화 이후 연속 관측 시 실패로 처리한다.
        // 한 번의 지연이나 계단식 currentTime 갱신 때문에 객체를 폐기하지 않는다.
        if (age>=INCOMING_STARTUP_MS && magnitude>INCOMING_HARD_DRIFT) {
            if (f.incomingDriftSince===undefined) f.incomingDriftSince=now;
            if (now-f.incomingDriftSince>=INCOMING_DRIFT_HOLD_MS)
                return 'incoming-drift-persistent:'+String(drift.toFixed(3))+'s';
        } else delete f.incomingDriftSince;
        return null;
    }

    // 물리적 종료 이후 취소된 전환에서도 자연 종료를 누락하지 않는다.
    function fallbackTick(view,s,ended) {
        const atEnd = s?.audio.paused && (s.audio.ended || s.audio.currentTime >= s.ranges[s.index].end-EPS);
        return originalTick.call(view,ended || !!atEnd);
    }

    // 기존 원곡/중간 구간/오류 경로는 원래 mediaTick에 위임한다.
    // 마지막 분석 구간만 논리적 전환 완료까지 기존 자연 종료를 보류한다.
    base.crossfadeTick = function(s) {
        const candidate = this.fadeCandidate(), f = this.crossfade;
        if (!candidate || !s || s.index!==s.ranges.length-1 || s.audio.paused || s.audio.seeking ||
            this.audioTransition || this.provider.stale || this.pendingSettings?.length) return;
        const remaining = s.ranges[s.index].end-s.audio.currentTime;
        const retry=s.idleFadeRetry;
        if (!f && remaining > .2 && remaining <= fadeWindow(this)+PRELOAD_LEAD &&
            this.fadeFailedKey!==candidate.key && this.canQueueWrite() &&
            (!retry || retry.key!==candidate.key || performance.now()>=retry.after)) this.preloadCrossfade(candidate);
    };

    base.mediaTick = function(ended=false) {
        const s = this.session;
        if (!s || s.terminal || s.index!==s.ranges.length-1 || !['A','B'].includes(s.mode) || s.fallback) {
            return originalTick.call(this,ended);
        }
        let f = this.crossfade;
        if (f?.seekRetained) {
            // STEP 27-1: 같은 전환을 보존한 탐색 중에는 시작/취소 판정을 유예한다.
            if (s.audio.seeking && !ended && !s.audio.paused && f.phase==='ready' &&
                applicable(this,s,f,true) && f.fadeConfig===fadeConfig(this)) return;
            delete f.seekRetained;
            if (!s.audio.seeking && applicable(this,s,f) && f.phase==='ready' && f.fadeConfig===fadeConfig(this)) {
                record(this,'seek-reuse','prepared-audio-retained');
                s.idleFadeTickAt=performance.now();
            }
        }
        const tickAt=performance.now(), previousTick=s.idleFadeTickAt;
        s.idleFadeTickAt=tickAt;
        if (!s.audio.paused && f && previousTick!==undefined && tickAt-previousTick>400)
            record(this,'tick-gap',String(Math.round(tickAt-previousTick))+'ms');
        if (f && (!applicable(this,s,f) || (s.audio.paused && !(f.phase==='fading' && f.plan && physicalEnd(s,f))))) {
            cancel(this,'state-or-media-changed',false); f = null;
        }
        if (f && f.phase!=='fading' && f.plan && f.fadeConfig!==fadeConfig(this)) {
            cancel(this,'fade-length-changed',false); f = null;
        }
        if (f?.phase==='ready' && f.plan && s.audio.currentTime >= f.plan.outStart-EPS && this.canQueueWrite()) {
            if (s.audio.currentTime > f.plan.outStart+.25 && !ended) cancel(this,'fade-start-late:'+String((s.audio.currentTime-f.plan.outStart).toFixed(3))+'s');
            else { f.phase='fading'; f.start=f.plan.outStart; f.end=f.plan.outEnd; record(this,'fade-start'); }
        }
        f = this.crossfade;
        if (f?.phase!=='fading') {
            // 준비가 끝나지 않았다면 기존 안전한 자연 전환을 사용한다.
            if (!s.idleFadeFallbackLogged && (ended || s.audio.currentTime>=s.ranges[s.index].end-EPS)) {
                s.idleFadeFallbackLogged=true;
                record(this,'natural-fallback',this.fadeFailedKey?'previous-failure':f?.phase||'no-preload');
            }
            return fallbackTick(this,s,ended);
        }
        const now = performance.now(), hadTail = f.tailAt !== null;
        const e = elapsed(s,f,now), p = f.prepared.audio;
        if (f.plan.outPhysicalEnd < f.plan.outEnd-EPS && physicalEnd(s,f) && !s.audio.paused) s.audio.pause();
        if (!hadTail && f.tailAt !== null) this.syncAudioUI();
        if (!applicable(this,s,f) || p.error || (f.started && (p.ended || p.paused || p.currentTime>=f.plan.inLimit-.03))) {
            cancel(this,'incoming-or-state-invalid'); return fallbackTick(this,s,ended);
        }
        const g = gains(e,f.plan.length);
        // 화면은 음량 곡선이 아닌 실제 진행률을 사용해 중앙에서 곡명을 전환한다.
        f.progress=clamp(e/f.plan.length,0,1);
        f.outGain=g.out; f.inGain=g.in;
        this.setAudioVolume(s.audio,g.out); this.setAudioVolume(p,g.in);
        if (e+EPS >= f.plan.delay && !f.started && !f.starting) void startIncoming(this,s,f);
        // 개발 07-02: 재생 초기의 작은 위치 오차로 준비된 음원을 폐기하지 않는다.
        const failure=incomingFailure(this,f,e,now);
        if (failure) { cancel(this,failure); return fallbackTick(this,s,ended); }
        if (e>=f.plan.length-EPS) {
            if (f.started && !p.seeking && p.readyState>=2 && this.canQueueWrite()) {
                // 기존 DB 전환/커버 인계/중복 방지 절차를 그대로 사용한다.
                record(this,'commit');
                this.commitCrossfade(s,f); return;
            }
            // 다음 곡이 논리적 끝에 시작하는 경우에만 짧은 준비 여유를 둔다.
            if (e>f.plan.length+.4 || (f.finishWaitAt!==undefined && now-f.finishWaitAt>400)) {
                cancel(this,'finish-wait-timeout'); return fallbackTick(this,s,ended);
            }
            if (f.finishWaitAt===undefined) f.finishWaitAt=now;
        }
        this.renderProgress();this.savePlaybackCheckpoint();
    };

    // A의 물리적 종료 이후 논리적 전환이 진행되는 동안 재생 표시를 유지한다.
    base.syncAudioUI = function() {
        originalSync.call(this);
        if (this.session && this.crossfade?.phase==='fading' && this.crossfade.tailAt!==null && !this.session.terminal) {
            this.playing=true;this.renderPlaying();
        }
    };
    base.toggleAudio = async function(feedback=false) {
        const s=this.session,f=this.crossfade;
        if (s && f?.phase==='fading' && f.tailAt!==null && s.audio.paused && !s.terminal) {
            // 실제 A 음원이 끝난 뒤에는 취소 후 A를 재생하지 않는다. 다음 재생에서 기존 자연 전환을 사용한다.
            this.cancelCrossfade();s.terminal='ended';setPlaybackCheckpoint(this.state().current,0);
            this.syncAudioUI();if(feedback)this.showCoverFeedback();return;
        }
        return originalToggle.call(this,feedback);
    };
})();
