"use strict";

// 개발 07-01: 진단 모드에서만 기존 재생 동작을 관찰한다.
(() => {
    if (location.protocol === 'file:' || new URLSearchParams(location.search).get('diag') !== '1') return;
    const VERSION = 'dev07-01';
    const LIMIT = 3000, PROBE_LIMIT = 4 * 1024 * 1024;
    const events = [], resourceEvents = [], mediaIds = new WeakMap(), providers = new WeakSet();
    let dropped = 0, resourceDropped = 0, seq = 0, mediaSeq = 0, view = null;
    let lastProbe = null, probeController = null, lastApi = null, panel = null, metrics = null, logNode = null, probeButton = null;
    let lastTick = null, lastTickAudio = null, lastGapAt = 0, lastSample = 0, lastResourceSignature = new Set();
    const startedAt = new Date().toISOString();
    const now = () => performance.now();
    const round = n => Number.isFinite(n) ? Math.round(n * 1000) / 1000 : null;
    const safe = fn => { try { return fn(); } catch (_) { return undefined; } };
    function push(type, detail = {}) {
        safe(() => {
            events.push({seq:++seq, at:new Date().toISOString(), ms:round(now()), hidden:document.hidden, type, detail});
            if (events.length > LIMIT) { events.shift(); dropped++; }
        });
    }
    function urlPath(value) {
        try { const u = new URL(value, location.href); return u.origin === location.origin ? u.pathname : null; }
        catch (_) { return null; }
    }
    function songFromPath(path) {
        const m = path?.match(/^\/api\/songs\/([^/]+)\/audio$/);
        return m ? safe(() => decodeURIComponent(m[1])) || m[1] : null;
    }
    function rangesOf(a) {
        const out = [];
        for (let i = 0; i < Math.min(a.buffered.length, 32); i++) out.push([round(a.buffered.start(i)),round(a.buffered.end(i))]);
        return out;
    }
    function bufferAhead(a, ranges) {
        const t = a.currentTime;
        // 재생 위치와 이어지는 연속 구간만 계산하며 다른 구간의 길이는 합산하지 않는다.
        const r = ranges.find(x => x[0] !== null && x[1] !== null && t >= x[0] - .05 && t <= x[1] + .01);
        return r ? round(Math.max(0, r[1] - t)) : 0;
    }
    function media(a) {
        if (!a) return null;
        return safe(() => {
            const info = mediaIds.get(a), ranges = rangesOf(a);
            return {id:info?.id??null,song:info?.song??songFromPath(urlPath(a.getAttribute('src')||a.currentSrc)),
                time:round(a.currentTime),duration:round(a.duration),paused:a.paused,ended:a.ended,seeking:a.seeking,
                ready:a.readyState,network:a.networkState,volume:round(a.volume),muted:a.muted,
                buffered:ranges,bufferAhead:bufferAhead(a,ranges),error:a.error?.code??null};
        }) || null;
    }
    function state(v = view) {
        if (!v) return null;
        return safe(() => ({mode:v.session?.mode??v.mode??null, song:v.session?.songId??null,
            range:v.session?.ranges?.[v.session?.index]??null,index:v.session?.index??null,
            terminal:v.session?.terminal??null,current:media(v.session?.audio),
            incoming:media(v.crossfade?.prepared?.audio),highlight:media(v.highlightJoin?.prepared?.audio),
            committing:media(v.committingAudio?.audio),fade:v.crossfade?.phase??null,
            fadeProgress:round(v.crossfade?.progress),highlightPhase:v.highlightJoin?.phase??null,
            auto:v.auto,fadeSeconds:v.fade,providerBusy:!!v.provider?.busy,stale:!!v.provider?.stale,
            audioTransition:!!v.audioTransition,queueBusy:!!v.queueWriteBusy})) || null;
    }
    function errorInfo(e) { return {name:String(e?.name||'Error').slice(0,80),code:String(e?.code||'').slice(0,80),message:String(e?.message||'').slice(0,220)}; }
    function observePromise(result, ok, failed) {
        // 원래 Promise와 반환값을 변경하지 않으며 진단 콜백의 예외도 분리한다.
        if (result && typeof result.then === 'function') result.then(value=>safe(()=>ok(value)),error=>safe(()=>failed(error)));
        else safe(()=>ok(result));
        return result;
    }
    function attachProvider(v) {
        const p = v?.provider;
        if (!p || providers.has(p) || typeof p._request !== 'function') return;
        const original = p._request;
        const wrapped = function(method, path, ...rest) {
            const t = now(), requestId = ++seq, name = String(path).split('?')[0];
            push('api:start',{requestId,method,path:name});
            const finish = (success,e) => {
                const result = {requestId,method,path:name,ok:success,durationMs:round(now()-t),...(e?{error:errorInfo(e)}:{})};
                lastApi = result; push('api:end',result);
            };
            let result;
            try { result = original.apply(this,[method,path,...rest]); }
            catch(e) { safe(()=>finish(false,e)); throw e; }
            return observePromise(result,()=>finish(true),e=>finish(false,e));
        };
        p._request = wrapped; providers.add(p); push('api:observer-attached');
    }
    function capture(v) { view=v; safe(()=>attachProvider(v)); }
    function bindMedia(a) {
        const song = songFromPath(urlPath(a.getAttribute('src')||a.currentSrc));
        let info=mediaIds.get(a);
        if (info) { if(song)info.song=song; return info; }
        if (!song) return null;
        info={id:++mediaSeq,song,lastProgress:-Infinity}; mediaIds.set(a,info);
        for(const type of ['loadstart','loadedmetadata','loadeddata','canplay','canplaythrough','progress','waiting','stalled','suspend','seeking','seeked','playing','pause','ended','error','emptied','abort']) {
            a.addEventListener(type,()=>safe(()=>{
                if(type==='progress') { if(now()-info.lastProgress<1000)return; info.lastProgress=now(); }
                if(type==='playing'&&probeController)probeController.abort();
                push('media:'+type,{audio:media(a),mode:view?.session?.mode??null});
            }));
        }
        return info;
    }
    function hookMedia() {
        const proto = HTMLMediaElement.prototype;
        const load = proto.load, play = proto.play;
        proto.load=function(...args) {
            safe(()=>{if(bindMedia(this))push('media:load-call',{audio:media(this)});});
            return load.apply(this,args);
        };
        proto.play=function(...args) {
            let tracked=false;
            safe(()=>{tracked=!!bindMedia(this);if(tracked){if(probeController)probeController.abort();push('media:play-call',{audio:media(this)});}});
            let result;
            try { result=play.apply(this,args); } catch(e) { if(tracked)push('media:play-error',{audio:media(this),error:errorInfo(e)});throw e; }
            return tracked?observePromise(result,()=>push('media:play-ok',{audio:media(this)}),e=>push('media:play-error',{audio:media(this),error:errorInfo(e)})):result;
        };
    }
    function hookEngine() {
        // 크로스페이드 모듈이 설치한 최종 메서드를 감싸며 그 본문은 수정하지 않는다.
        const proto=ChristmasPlayerAudioBase.prototype;
        const render=proto.renderProgress;
        proto.renderProgress=function(...args){capture(this);return render.apply(this,args);};
        const tick=proto.mediaTick;
        proto.mediaTick=function(...args){
            safe(()=>{
                capture(this);const a=this.session?.audio,t=now();
                if(a!==lastTickAudio||!a||a.paused){lastTick=null;lastTickAudio=a;}
                if(a&&!a.paused){
                    if(lastTick!==null&&t-lastTick>400&&t-lastGapAt>500){lastGapAt=t;push('engine:tick-gap',{durationMs:round(t-lastTick),state:state(this)});}
                    lastTick=t;
                }
            });
            return tick.apply(this,args);
        };
        for(const name of ['prepareAudio','preloadCrossfade','advanceAudio','commitCrossfade','playSession','acceptAudioResult']) {
            const original=proto[name]; if(typeof original!=='function')continue;
            proto[name]=function(...args){
                capture(this);const t=now();const requestId=++seq;
                const target=name==='prepareAudio'?args[0]?.song_id:name==='preloadCrossfade'?args[0]?.target?.song_id:null;
                push('engine:'+name+':start',{requestId,target,mode:name==='prepareAudio'?args[1]:null,state:state(this)});
                let result;
                try { result=original.apply(this,args); }
                catch(e) { push('engine:'+name+':error',{requestId,durationMs:round(now()-t),error:errorInfo(e),state:state(this)});throw e; }
                return observePromise(result,value=>push('engine:'+name+':end',{requestId,durationMs:round(now()-t),result:typeof value==='boolean'?value:null,prepared:name==='prepareAudio'?media(value?.audio):null,state:state(this)}),e=>push('engine:'+name+':error',{requestId,durationMs:round(now()-t),error:errorInfo(e),state:state(this)}));
            };
        }
    }
    function recordResource(entry) {
        const path=urlPath(entry.name);
        if(!path?.startsWith('/api/'))return;
        const key=[path,entry.startTime,entry.responseEnd].join('|');
        if(lastResourceSignature.has(key))return;
        lastResourceSignature.add(key);if(lastResourceSignature.size>1500)lastResourceSignature.delete(lastResourceSignature.values().next().value);
        const duration=entry.responseEnd-entry.responseStart;
        const bytes=entry.encodedBodySize;
        resourceEvents.push({path,initiator:entry.initiatorType,startMs:round(entry.startTime),durationMs:round(entry.duration),
            requestToFirstByteMs:entry.requestStart>0&&entry.responseStart>0?round(entry.responseStart-entry.requestStart):null,
            transferMs:entry.responseStart>0&&duration>0?round(duration):null,transferBytes:entry.transferSize??null,
            bodyBytes:bytes??null,status:entry.responseStatus??null,protocol:entry.nextHopProtocol||null,
            bodyMbps:entry.responseStart>0&&duration>0&&bytes>0&&entry.transferSize>0?round(bytes*8/(duration*1000)):null});
        if(resourceEvents.length>1000){resourceEvents.shift();resourceDropped++;}
    }
    function observeResources() {
        safe(()=>performance.getEntriesByType('resource').forEach(recordResource));
        if(typeof PerformanceObserver!=='function')return;
        safe(()=>{const o=new PerformanceObserver(list=>list.getEntries().forEach(e=>safe(()=>recordResource(e))));o.observe({entryTypes:['resource']});});
    }
    function activeAudio() {
        const v=view;
        return !!(v?.audioTransition||v?.crossfade||v?.highlightJoin||v?.committingAudio||[v?.session?.audio].some(a=>a&&!a.paused&&!a.ended));
    }
    async function probe() {
        if(probeController)return;
        if(activeAudio()){push('probe:blocked',{reason:'재생 또는 전환 중'});lastProbe={error:'음악을 일시정지한 후 측정해 주세요.'};updatePanel();return;}
        const s=safe(()=>view?.state());
        const track=[s?.current,...(s?.waiting||[]),...(s?.members||[])].find(t=>t?.song_id&&t.audio_available!==false);
        if(!track){lastProbe={error:'재생 가능한 등록곡이 없습니다.'};updatePanel();return;}
        const controller=new AbortController();probeController=controller;
        const timeout=setTimeout(()=>controller.abort(),30000), t=now();
        let reader=null,bytes=0,headerMs=null,bodyStart=null,status=null,contentRange=null;
        const path='/api/songs/'+encodeURIComponent(track.song_id)+'/audio';
        push('probe:start',{song:track.song_id,limitBytes:PROBE_LIMIT});updatePanel();
        try {
            const response=await fetch(path,{headers:{Range:'bytes=0-'+(PROBE_LIMIT-1)},credentials:'same-origin',cache:'no-store',signal:controller.signal});
            headerMs=now()-t;status=response.status;contentRange=response.headers.get('Content-Range');
            const size=Number(response.headers.get('Content-Length'));
            if(status!==206&&!(status===200&&size>0&&size<=PROBE_LIMIT)) { await response.body?.cancel();throw new Error('범위 응답이 없거나 음원 요청 실패 (HTTP '+status+')'); }
            if(!response.body?.getReader)throw new Error('이 브라우저에서는 스트림 측정을 지원하지 않습니다.');
            reader=response.body.getReader();bodyStart=now();
            while(true){const chunk=await reader.read();if(chunk.done)break;bytes+=chunk.value.byteLength;if(bytes>PROBE_LIMIT)throw new Error('측정 용량 상한 초과');}
            const bodyMs=now()-bodyStart,totalMs=now()-t;
            if(bytes===0)throw new Error('수신된 음원 데이터가 없습니다.');
            lastProbe={song:track.song_id,status,contentRange,bytes,headersMs:round(headerMs),bodyMs:round(bodyMs),totalMs:round(totalMs),bodyMbps:bodyMs>0?round(bytes*8/(bodyMs*1000)):null,totalMbps:totalMs>0?round(bytes*8/(totalMs*1000)):null};
            push('probe:end',lastProbe);
        }catch(e){lastProbe={song:track.song_id,status,contentRange,bytes,headersMs:round(headerMs),totalMs:round(now()-t),error:controller.signal.aborted?'측정 취소 또는 30초 제한 시간 초과':String(e.message||e)};push('probe:error',lastProbe);}
        finally{clearTimeout(timeout);if(reader)safe(()=>reader.cancel().catch(()=>{}));controller.abort();probeController=null;updatePanel();}
    }
    function download() {
        push('diagnostics:export',{state:state()});
        const data={schema:1,version:VERSION,baseCommit:'6dd44141c91e1b5130de7c132d7ffd72fd587330',startedAt,exportedAt:new Date().toISOString(),userAgent:navigator.userAgent,
            visibility:document.visibilityState,online:navigator.onLine,events,droppedEvents:dropped,resourceEvents,droppedResources:resourceDropped,lastProbe,
            crossfade:safe(()=>window.ChristmasPlayerFadeDiagnostics.read())||[],highlight:safe(()=>window.ChristmasPlayerHighlightDiagnostics.read())||[]};
        const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
        const a=document.createElement('a');a.href=url;a.download='playback_diagnostics_'+new Date().toISOString().replace(/[:.]/g,'-')+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
    }
    function button(label,fn){const b=document.createElement('button');b.type='button';b.textContent=label;Object.assign(b.style,{background:'#27463b',color:'#fff',border:'1px solid #a88b55',borderRadius:'6px',padding:'9px',font:'inherit',cursor:'pointer'});b.addEventListener('click',fn);return b;}
    function updatePanel(){
        safe(()=>{
            if(!metrics||panel.hidden)return;
            const s=state(), incoming=s?.incoming||s?.highlight||s?.committing;
            const fmt=n=>Number.isFinite(n)?n.toFixed(1):'—';
            metrics.textContent=[`서버 측정: ${probeController?'측정 중':lastProbe?.error|| (lastProbe?fmt(lastProbe.totalMbps)+' Mbps (전체 소요 기준)':'미측정')}`,
                `최근 API: ${lastApi?lastApi.path+' · '+fmt(lastApi.durationMs)+' ms':'미측정'}`,
                `현재 버퍼: ${fmt(s?.current?.bufferAhead)}초 / 다음 버퍼: ${fmt(incoming?.bufferAhead)}초`,
                `현재곡: ${s?.song||'—'} / 전환: ${s?.fade||s?.highlightPhase||'—'}`,
                `기록: ${events.length}건 / 누락 ${dropped}건`].join('\n');
            probeButton.disabled=!!probeController||activeAudio();
            logNode.textContent=events.filter(e=>!['sample','media:progress'].includes(e.type)).slice(-6).map(e=>e.at.slice(11,23)+' '+e.type).join('\n');
        });
    }
    function mountPanel(){
        const root=document.createElement('aside');root.setAttribute('aria-label','재생 안정성 진단');
        Object.assign(root.style,{position:'fixed',right:'10px',bottom:'10px',zIndex:'2147483647',maxWidth:'min(360px, 90vw)',font:'13px/1.5 system-ui,sans-serif',color:'#f5f2e8',textAlign:'left'});
        panel=document.createElement('div');Object.assign(panel.style,{background:'#142820',border:'1px solid #b99c65',borderRadius:'10px',padding:'12px',boxShadow:'0 2px 14px #0008',marginBottom:'5px',maxHeight:'65vh',overflow:'auto'});
        const title=document.createElement('strong');title.textContent='재생 안정성 진단 · 07-01';
        const note=document.createElement('div');note.textContent='속도 측정은 일시정지 후 진행하세요. 기록은 새로고침하면 사라집니다.';Object.assign(note.style,{fontSize:'12px',color:'#d4bc87',margin:'6px 0'});
        metrics=document.createElement('div');metrics.style.whiteSpace='pre-wrap';
        logNode=document.createElement('pre');Object.assign(logNode.style,{whiteSpace:'pre-wrap',font:'11px/1.4 monospace',margin:'8px 0'});
        probeButton=button('실제 서버 속도 측정',()=>void probe());
        const exportButton=button('JSON 저장',download);exportButton.style.marginLeft='5px';
        const markerButton=button('끊김 발생 표시',()=>{push('user:interruption',{state:state()});updatePanel();});markerButton.style.marginTop='6px';
        panel.append(title,note,metrics,logNode,probeButton,exportButton,markerButton);
        const toggle=button('진단 패널 열기',()=>{panel.hidden=!panel.hidden;toggle.textContent=panel.hidden?'진단 패널 열기':'진단 패널 접기';updatePanel();});
        panel.hidden=true;root.append(panel,toggle);document.body.append(root);
        document.addEventListener('fullscreenchange',()=>safe(()=> (document.fullscreenElement||document.body).append(root)));
    }
    safe(hookMedia);safe(hookEngine);observeResources();safe(mountPanel);
    push('diagnostics:start',{version:VERSION,engineHook:typeof ChristmasPlayerAudioBase!=='undefined'});
    document.addEventListener('visibilitychange',()=>push('page:visibility',{state:state()}));
    window.addEventListener('online',()=>push('network:online'));window.addEventListener('offline',()=>push('network:offline'));
    // 진단 중에만 초당 한 번 관찰하며 화면 갱신은 패널을 열었을 때만 수행한다.
    setInterval(()=>safe(()=>{const t=now();if(view){attachProvider(view);if(t-lastSample>=950){lastSample=t;const s=state();if(s?.current||s?.incoming||s?.highlight||s?.committing)push('sample',s);}}updatePanel();}),1000);
    window.ChristmasPlayerNetworkDiagnostics=Object.freeze({download,read:()=>JSON.parse(JSON.stringify({events,resourceEvents,lastProbe,droppedEvents:dropped,droppedResources:resourceDropped}))});
})();
