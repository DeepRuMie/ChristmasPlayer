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
            !s.audio.error && candidate && remaining>-.1 && remaining<=view.fadeDuration()+PRELOAD_LEAD &&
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

    // 실제 분석 비트만 사용한다. 비트가 없을 때 다운비트가 있으면 대체 사용한다.
    function nearestBeat(track, center, low, high) {
        const structure = track?.analysis?.structure;
        const valid = a => Array.isArray(a) && a.some(Number.isFinite);
        const beats = valid(structure?.beats) ? structure.beats : structure?.downbeats;
        if (!valid(beats)) return null;
        let best = null;
        for (const t of beats) {
            if (!Number.isFinite(t) || t < low - EPS || t > high + EPS) continue;
            if (best === null || Math.abs(t-center) < Math.abs(best-center) - EPS ||
                (Math.abs(Math.abs(t-center)-Math.abs(best-center)) <= EPS && t < best)) best = t;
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
        // 가장 가까운 정박을 양방향 탐색. 실제 음원이 존재하는 논리적 구간만 대상으로 한다.
        const a = nearestBeat(outTrack, start + length / 2, start, Math.min(end, outDuration));
        const b = nearestBeat(inTrack, originalIn + length / 2, Math.max(0, originalIn), Math.min(originalIn + length, inLimit));
        let incoming = originalIn, offset = 0, aligned = false;
        if (a !== null && b !== null) {
            // A의 시작점은 경계 보정값을 유지하고 B의 재생 시점을 이동한다.
            const proposed = b - (a - start);
            const finish = proposed + length;
            // 첫 구간을 이미 소진하거나 음원이 시작되기 전에 끝나는 정렬은 적용하지 않는다.
            if (finish >= -EPS && finish < inLimit - .05 && b >= 0 && b < inLimit) {
                incoming = proposed;
                offset = originalIn - incoming;
                aligned = true;
            }
        }
        if (incoming + length < -EPS || incoming + length >= inLimit - .05) return null;
        return {length, outStart:start, outEnd:end, outPhysicalEnd:Math.min(end, outDuration),
            inStart:incoming, inEnd:incoming+length, inLimit, delay:Math.max(0,-incoming),
            outBeat:a, inBeat:b, offset, aligned};
    }

    // STEP 12-8-2: 기존 두 마디/수동 상한/생략 구간 제약으로 결정된 길이를 유지한다.
    // 동일 음원 내부에서는 실제 두 구간의 경계 안팎을 절반씩 사용한다.
    function centeredHighlightPlan(track, a, b, duration, auto, manual) {
        const legacy = planHighlightJoin(track,a,b,auto,manual);
        if (!legacy || !Number.isFinite(duration) || duration <= 0) return null;
        const limit = Math.min(b.end,duration);
        // 매우 짧은 구간은 반 길이를 확보할 수 있는 만큼만 제한한다.
        const length = Math.min(legacy.length,2*(a.end-a.start),2*(limit-b.start-.06));
        if (!Number.isFinite(length) || length < .3) return null;
        const outStart = a.end-length/2, outEnd = outStart+length;
        const originalIn = b.start-length/2;
        // 동일 음원 내부에서는 중복 재생 및 음원 범위 초과를 허용하지 않는다.
        const usable = start => start >= 0 && start >= outEnd-EPS && start+length < limit-.05;
        if (outStart < a.start-EPS || outEnd > duration || !usable(originalIn)) return null;
        const outBeat = nearestBeat(track,a.end,outStart,outEnd);
        const inBeat = nearestBeat(track,b.start,originalIn,originalIn+length);
        let inStart = originalIn, aligned = false;
        if (outBeat !== null && inBeat !== null) {
            const candidate = inBeat-(outBeat-outStart);
            // 정박 보정 후에도 다음 분석 구간에 진입하고, 구간 끝을 소진하지 않아야 한다.
            if (usable(candidate) && candidate+length >= b.start-EPS &&
                Math.abs(candidate-originalIn) <= length/2+EPS) {
                inStart = candidate; aligned = true;
            }
        }
        return {length,outStart,outEnd,inStart,inEnd:inStart+length,
            outBeat,inBeat,aligned,offset:originalIn-inStart,beat:null};
    }

    // 기존 하이라이트 준비·재생·미디어 인계·취소 처리는 건드리지 않는다.
    // 동일 구간의 계획 객체를 유지해야 진행 중인 페이드가 취소되지 않는다.
    ChristmasPlayerAudioView.prototype.highlightPlan = function(s) {
        const key = JSON.stringify(['centered-v1',s.index,this.auto,this.fade,s.audio.duration]);
        if (s.highlightPlanKey !== key) {
            s.highlightPlanKey = key;
            s.highlightPlan = centeredHighlightPlan(s.highlightTrack,s.ranges[s.index],
                s.ranges[s.index+1],s.audio.duration,this.auto,this.fade);
        }
        return s.highlightPlan;
    };

    // 실제 재생 가능한 부분과 관계없이 같은 논리적 길이로 선형 이득을 계산한다.
    const gains = (elapsed, length) => {
        const p = clamp(elapsed / length, 0, 1);
        return {out:1-p, in:p};
    };
    const physicalEnd = (s, f) => !!s.audio.ended || s.audio.currentTime >= f.plan.outPhysicalEnd - EPS;
    const applicable = (view, s, f) => view.session === s && view.crossfade === f &&
        view.fadeCandidate()?.key === f.key && !view.provider.stale && !view.queueUncertain &&
        !view.addUncertain && !view.panelUncertain && !view.audioTransition &&
        !view.pendingSettings?.length && !s.audio.seeking && !s.audio.error;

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
            const plan = planTransition(this.state().current,candidate.target,s.ranges[s.index],p.ranges[0],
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
                const allowed=remaining>this.fadeDuration()/2+4 && !s.audio.paused &&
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
            record(view,'incoming-started');
        } catch (error) { if (view.crossfade===f) cancel(view,'incoming-play-error:'+String(error?.name||'unknown')); }
        finally { f.starting = false; }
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
        if (!f && remaining > .2 && remaining <= this.fadeDuration()+PRELOAD_LEAD &&
            this.fadeFailedKey!==candidate.key && this.canQueueWrite() &&
            (!retry || retry.key!==candidate.key || performance.now()>=retry.after)) this.preloadCrossfade(candidate);
    };

    base.mediaTick = function(ended=false) {
        const s = this.session;
        if (!s || s.terminal || s.index!==s.ranges.length-1 || !['A','B'].includes(s.mode) || s.fallback) {
            return originalTick.call(this,ended);
        }
        let f = this.crossfade;
        const tickAt=performance.now(), previousTick=s.idleFadeTickAt;
        s.idleFadeTickAt=tickAt;
        if (!s.audio.paused && f && previousTick!==undefined && tickAt-previousTick>400)
            record(this,'tick-gap',String(Math.round(tickAt-previousTick))+'ms');
        if (f && (!applicable(this,s,f) || (s.audio.paused && !(f.phase==='fading' && f.plan && physicalEnd(s,f))))) {
            cancel(this,'state-or-media-changed',false); f = null;
        }
        if (f && f.phase!=='fading' && f.plan && Math.abs(f.plan.length-this.fadeDuration())>EPS) {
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
        f.outGain=g.out; f.inGain=g.in;
        this.setAudioVolume(s.audio,g.out); this.setAudioVolume(p,g.in);
        if (e+EPS >= f.plan.delay && !f.started && !f.starting) void startIncoming(this,s,f);
        // 시작 후 큰 드리프트/버퍼링은 기존 안전 경로로 복귀한다.
        if (f.started && now-f.startedAt>250 && (p.seeking || p.readyState<2 ||
            Math.abs(p.currentTime-(f.plan.inStart+e))>.30)) {
            cancel(this,p.seeking?'incoming-seeking':p.readyState<2?'incoming-buffering':'incoming-drift:'+String((p.currentTime-(f.plan.inStart+e)).toFixed(3))+'s'); return fallbackTick(this,s,ended);
        }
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
