"use strict";

// 모의 UI와 실제 서버 재생 화면의 공통 제어기.
const $ = id => document.getElementById(id);
const paths = {
    snow:'<path d="M12 2v20M3.3 7l17.4 10M3.3 17L20.7 7M8 4l4 4 4-4M8 20l4-4 4 4M3.5 11l5.5-1.5L7.5 4M16.5 20l-1.5-5.5 5.5-1.5M3.5 13L9 14.5 7.5 20M16.5 4L15 9.5l5.5 1.5"/>',
    settings:'<path d="M10 2h4l.7 3 2 .9 2.7-1.5 2.1 3.6-2.2 2.1.2 2.4 2.4 2-2 3.6-2.9-1-2 1.3-.7 3.1h-4l-.8-3.1-2.1-1-2.7 1-2-3.6 2.2-2-.1-2.4-2.3-2.1 2.1-3.6 2.8 1.5 2-.9z"/><circle cx="12" cy="12" r="3.3"/>',
    search:'<circle cx="10.5" cy="10.5" r="6.7"/><path d="m15.6 15.6 5.3 5.3"/>', more:'<g fill="currentColor" stroke="none"><circle cx="12" cy="5" r="1.9"/><circle cx="12" cy="12" r="1.9"/><circle cx="12" cy="19" r="1.9"/></g>',
    previous:'<g fill="currentColor" stroke="none"><rect x="2" y="3" width="3.5" height="18" rx="1"/><path d="M20 3 6 12l14 9q2 1 2-1V4q0-2-2-1"/></g>',
    next:'<g fill="currentColor" stroke="none"><rect x="18.5" y="3" width="3.5" height="18" rx="1"/><path d="m4 3 14 9L4 21q-2 1-2-1V4q0-2 2-1"/></g>',
    pause:'<g fill="currentColor" stroke="none"><rect x="5" y="3" width="5" height="18" rx="1.2"/><rect x="14" y="3" width="5" height="18" rx="1.2"/></g>',
    play:'<path d="M6 4Q5 3 5 5V19Q5 21 7 20L21 13Q23 12 21 11Z" fill="currentColor" stroke="none"/>',
    repeat:'<path d="m17 2 4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3"/>',
    repeat1:'<path d="m17 2 4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3M11 10l1-1v6"/>',
    shuffle:'<path d="M3 6h2c6 0 8 12 14 12h2m-4-4 4 4-4 4M3 18h2c6 0 8-12 14-12h2m-4-4 4 4-4 4"/>',
    volume:'<path d="M3 9h4l6-5v16l-6-5H3zM16.5 8Q20 12 16.5 16M19 4Q25 12 19 20"/>', mute:'<path d="M3 9h4l6-5v16l-6-5H3zM17 9l6 6m0-6-6 6"/>',
    grip:'<path d="M4 6h16M4 12h16M4 18h16"/>', x:'<path d="m6 6 12 12M18 6 6 18"/>', plus:'<path d="M12 4v16M4 12h16"/>', archive:'<rect x="3" y="3" width="18" height="6" rx="1"/><path d="M5 9v12h14V9M10 13h4"/>',
    list:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="m8 8 2 2 4-4M8 15h8"/>', history:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l5 3"/>',
    edit:'<path d="M4 16v4h4L20 8l-4-4zM14 6l4 4"/>',
    trash:'<path d="M3 6h18M8 6V3h8v3M5 6l1 15h12l1-15M10 10v7M14 10v7"/>', arrow:'<path d="M4 12h16m-6-6 6 6-6 6"/>'
};
const icon = name => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths[name] || ""}</svg>`;
const putIcon = (element, name) => { element.innerHTML = icon(name); };
const create = (tag, className, text) => { const e = document.createElement(tag); if(className)e.className=className; if(text!==undefined)e.textContent=text; return e; };
const formatTime = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;

// 브라우저별 기준 볼륨과 음소거만 저장하며 페이드 게인은 저장하지 않는다.
const VOLUME_PREFERENCE_KEY='christmas-player.volume-preference.v1';
function readVolumePreference(){
    const defaults={volume:80,muted:false};
    try{
        const stored=JSON.parse(localStorage.getItem(VOLUME_PREFERENCE_KEY));
        if(stored&&Number.isInteger(stored.volume)&&stored.volume>=0&&stored.volume<=100&&typeof stored.muted==='boolean'){
            return {volume:stored.volume,muted:stored.muted};
        }
    }catch(error){/* 저장소 접근 또는 데이터 오류가 재생을 막지 않도록 한다. */}
    return defaults;
}
function saveVolumePreference(volume,muted){
    try{localStorage.setItem(VOLUME_PREFERENCE_KEY,JSON.stringify({volume,muted}))}
    catch(error){/* 저장이 불가능해도 현재 볼륨 조절은 유지한다. */}
}

// 곡명 표시 영역을 넘는 경우에만 같은 문구를 이어 붙여 연속 이동한다.
class SongTitleMarquee {
    constructor(host){
        this.host=host;this.title=host.textContent;this.trackKey=null;this.requested=null;
        this.originalTextOverflow=host.style.textOverflow;
        this.frame=null;this.animation=null;this.strip=null;this.first=null;this.distance=0;
        this.motion=window.matchMedia('(prefers-reduced-motion: reduce)');
        const refresh=this.onRefresh=()=>this.schedule();
        if(typeof ResizeObserver==='function'){
            this.observer=new ResizeObserver(refresh);this.observer.observe(host);
        }
        window.addEventListener('resize',refresh);
        if(this.motion.addEventListener)this.motion.addEventListener('change',refresh);
        else this.motion.addListener?.(refresh);
        // 웹폰트 로딩 전후의 글자 폭이 달라질 수 있으므로 다시 측정한다.
        document.fonts?.ready.then(()=>{if(!this.disposed)refresh()});
        document.fonts?.addEventListener?.('loadingdone',refresh);
    }
    set(title,trackKey){
        if(this.requested?.title===title&&this.requested?.trackKey===trackKey)return;
        this.requested={title,trackKey};this.schedule();
    }
    schedule(){
        if(this.disposed||this.frame!==null)return;
        // 같은 프레임의 서버 상태 갱신과 크로스페이드 표시 중 마지막 곡명만 반영한다.
        this.frame=requestAnimationFrame(()=>{this.frame=null;this.refresh()});
    }
    stop(){
        this.animation?.cancel();this.animation=null;this.strip=null;this.first=null;this.distance=0;
        this.host.textContent=this.title;this.host.style.textOverflow=this.originalTextOverflow;this.host.removeAttribute('aria-label');
    }
    dispose(){
        // 목록에서 호버가 끝나면 해당 곡의 감시와 애니메이션을 모두 해제한다.
        this.disposed=true;
        if(this.frame!==null){cancelAnimationFrame(this.frame);this.frame=null}
        this.observer?.disconnect();window.removeEventListener('resize',this.onRefresh);
        if(this.motion.removeEventListener)this.motion.removeEventListener('change',this.onRefresh);
        else this.motion.removeListener?.(this.onRefresh);
        document.fonts?.removeEventListener?.('loadingdone',this.onRefresh);
        this.stop();
    }
    refresh(){
        if(this.requested&&(this.title!==this.requested.title||this.trackKey!==this.requested.trackKey)){
            this.title=this.requested.title;this.trackKey=this.requested.trackKey;this.stop();
        }
        const host=this.host;
        if(this.motion.matches||typeof host.animate!=='function'||!host.clientWidth){
            if(this.strip)this.stop();return;
        }
        let width;
        if(this.first)width=this.first.getBoundingClientRect().width;
        else{
            const range=document.createRange();range.selectNodeContents(host);width=range.getBoundingClientRect().width;
        }
        if(width<=host.clientWidth+.5){if(this.strip)this.stop();return}
        const gap=48,speed=36,pauseMs=1500,distance=width+gap;
        // 동일 곡의 서버 폴링이나 반복 측정으로 진행 중인 이동을 초기화하지 않는다.
        if(this.animation&&Math.abs(this.distance-distance)<.5)return;
        if(this.strip)this.stop();
        const strip=create('span','song-title-marquee'),first=create('span','song-title-marquee-copy',this.title),second=create('span','song-title-marquee-copy',this.title);
        Object.assign(strip.style,{display:'inline-flex',width:'max-content',gap:`${gap}px`,alignItems:'baseline',verticalAlign:'top',pointerEvents:'none'});
        for(const copy of [first,second])Object.assign(copy.style,{flex:'none',whiteSpace:'nowrap'});
        second.setAttribute('aria-hidden','true');strip.append(first,second);
        host.replaceChildren(strip);host.style.textOverflow='clip';host.setAttribute('aria-label',this.title);this.strip=strip;this.first=first;
        // 복제된 두 문구 사이의 실제 거리를 사용하여 반복 경계에서 위치가 튀지 않도록 한다.
        this.distance=second.getBoundingClientRect().left-first.getBoundingClientRect().left;
        if(!Number.isFinite(this.distance)||this.distance<=0){this.stop();return}
        try{
            // 두 번째 문구의 첫 글자가 왼쪽에 도착한 위치에서 잠시 정지한 뒤 반복한다.
            const travelMs=this.distance/speed*1000,duration=travelMs+pauseMs;
            const end=`translateX(-${this.distance}px)`;
            this.animation=strip.animate([
                {transform:'translateX(0px)',offset:0},
                {transform:end,offset:travelMs/duration},
                {transform:end,offset:1}
            ],{duration,iterations:Infinity,easing:'linear'});
        }catch(error){this.stop()}
    }
}
let songTitleMarquee=null;
function setSongTitle(title,trackKey=null){
    if(!songTitleMarquee)songTitleMarquee=new SongTitleMarquee($('songTitle'));
    songTitleMarquee.set(title,trackKey);
}

// 다음 트랙 목록의 곡 행에 마우스를 올렸을 때만 공통 곡명 슬라이드를 사용한다.
function bindQueueTitleHover(list,isGestureBusy){
    let active=null;
    const clear=()=>{if(active){active.dispose();active=null}};
    const update=event=>{
        if(event.pointerType!=='mouse'||event.buttons||isGestureBusy()){clear();return}
        const row=event.target.closest?.('.track-select');
        const title=row&&list.contains(row)?row.querySelector('.track-title'):null;
        if(active?.host===title)return;
        clear();
        if(title){active=new SongTitleMarquee(title);active.schedule()}
    };
    list.addEventListener('pointerover',update);
    list.addEventListener('pointermove',update);
    list.addEventListener('pointerout',event=>{
        if(active&&!active.host.closest('.track-select')?.contains(event.relatedTarget))clear();
    });
    // 드래그와 스와이프 시작 전에 원래 제목 표시로 복원한다.
    list.addEventListener('pointerdown',clear,true);
    list.addEventListener('pointercancel',clear);
    window.addEventListener('blur',clear);
    // 목록 갱신으로 호버 중인 행이 제거되더라도 감시가 남지 않게 한다.
    new MutationObserver(()=>{if(active&&!list.contains(active.host))clear()}).observe(list,{childList:true});
}

// 검색어의 모든 단어가 곡명 또는 가수명에 포함되면 일치한다.
const searchText = value => String(value ?? "").normalize("NFKC").toLowerCase();
const matchesTrack = (track, key) => {
    const fields = [searchText(track.title), searchText(track.artist)];
    return searchText(key).trim().split(/\s+/).filter(Boolean).every(word => fields.some(field => field.includes(word)));
};

// 그립으로 시작한 이동은 포인터 캡처를 유지하며, 목록의 가로 경계를 벗어나도 계속한다.
// 원본 행은 DOM에서 이동하지 않는다. 인접 행만 밀어 삽입 공간을 표시하고 종료 시 한 번만 저장한다.
function floatQueueDrag(event,row,grip,list,onFinish){
    const source=row.closest('.track-wrap');
    const wraps=[...list.children].filter(w=>w.querySelector('.track[data-playback-id]'));
    const from=wraps.indexOf(source);if(from<0){onFinish(null);return}
    const initial=row.getBoundingClientRect(),listRect=list.getBoundingClientRect();
    const height=source.getBoundingClientRect().height;
    const centers=wraps.map(w=>{const r=w.getBoundingClientRect();return r.top-listRect.top+list.scrollTop+r.height/2});
    const offsetX=event.clientX-initial.left,offsetY=event.clientY-initial.top;
    const oldOpacity=row.style.opacity;
    const saved=wraps.map(w=>({transform:w.style.transform,transition:w.style.transition}));
    let x=event.clientX,y=event.clientY,to=from,moved=false,done=false,frame=0,lastFrameTime=0,scrollCarry=0;
    let ghost=null,line=null;
    const styleKeys=['font-family','font-size','font-weight','font-style','line-height','letter-spacing','color','width','height','min-width','min-height','max-width','max-height','gap','column-gap','row-gap','padding','margin','border-radius','stroke-width','fill','stroke','flex-basis','flex-grow','flex-shrink','text-align'];
    const buildGhost=()=>{
        // 화면 밖에 붙인 복제본에도 기존 cqw 기반 크기와 폰트를 그대로 유지한다.
        ghost=row.cloneNode(true);ghost.classList.add('queue-drag-ghost');ghost.removeAttribute('data-playback-id');ghost.removeAttribute('data-song-id');ghost.removeAttribute('data-current-state');ghost.setAttribute('aria-hidden','true');ghost.inert=true;
        const originals=[row,...row.querySelectorAll('*')],copies=[ghost,...ghost.querySelectorAll('*')];
        originals.forEach((node,i)=>{const css=getComputedStyle(node);for(const key of styleKeys)copies[i].style.setProperty(key,css.getPropertyValue(key));copies[i].removeAttribute('id')});
        Object.assign(ghost.style,{position:'fixed',left:'0px',top:'0px',width:`${initial.width}px`,height:`${initial.height}px`,minWidth:'0',maxWidth:'none',margin:'0',padding:'0',zIndex:'1000',pointerEvents:'none',background:'#2b4337',boxShadow:'0 6px 20px #0006',borderRadius:getComputedStyle(source).borderRadius,transition:'none',opacity:'1'});
        // 원본 이미지의 Blob URL은 이미 폐기됐을 수 있으므로, 로드된 픽셀을 복사한다.
        originals.forEach((node,i)=>{
            if(!(node instanceof HTMLImageElement)||!node.complete||!node.naturalWidth)return;
            const canvas=create('canvas',copies[i].className);canvas.style.cssText=copies[i].style.cssText;
            canvas.width=node.naturalWidth;canvas.height=node.naturalHeight;
            try{canvas.getContext('2d').drawImage(node,0,0);copies[i].replaceWith(canvas)}catch{/* 기존 복제본 유지 */}
        });
        line=create('div','queue-drag-insertion');line.setAttribute('aria-hidden','true');
        Object.assign(line.style,{position:'fixed',height:'2px',background:'#d4bc87',borderRadius:'2px',zIndex:'999',pointerEvents:'none'});
        document.body.append(line,ghost);row.style.opacity='0';
        wraps.forEach(w=>w.style.transition='transform .14s ease');
    };
    const update=()=>{
        const bounds=list.getBoundingClientRect();
        // 포인터의 가로 위치는 삽입 판단에 사용하지 않는다.
        const center=y-offsetY+initial.height/2-bounds.top+list.scrollTop;
        to=from;
        if(center>=centers[from]){for(let i=from+1;i<centers.length;i++){if(center>=centers[i]-1)to=i;else break}}
        else{for(let i=from-1;i>=0;i--){if(center<=centers[i]+1)to=i;else break}}
        wraps.forEach((w,i)=>{const shift=from<to&&i>from&&i<=to?-height:from>to&&i>=to&&i<from?height:0;w.style.transform=shift?`translateY(${shift}px)`:saved[i].transform});
        ghost.style.transform=`translate3d(${x-offsetX}px,${y-offsetY}px,0)`;
        const top=bounds.top-list.scrollTop+centers[to]-height/2;
        const visible=top>=Math.max(0,bounds.top)&&top+2<=Math.min(innerHeight,bounds.bottom);
        Object.assign(line.style,{left:`${bounds.left}px`,top:`${top}px`,width:`${list.clientWidth}px`,display:visible?'block':'none'});
    };
    const tick=now=>{
        if(done||!moved)return;
        // 화면 주사율에 관계없이 이동 속도를 유지하고 프레임 지연으로 인한 급이동을 제한한다.
        const dt=Math.max(0,Math.min(50,now-lastFrameTime))/1000;lastFrameTime=now;
        const bounds=list.getBoundingClientRect(),top=Math.max(0,bounds.top),bottom=Math.min(innerHeight,bounds.bottom);
        const visibleHeight=bottom-top,edge=Math.min(42,Math.max(12,visibleHeight/4),Math.max(0,visibleHeight/2));
        // 상하단 진입 즉시 스크롤하며, 포인터가 계속 움직여도 대기 시간을 다시 설정하지 않는다.
        let speed=0;
        if(visibleHeight>0){
            if(y<top+edge)speed=-Math.min(1500,(top+edge-y)*1500/84);
            else if(y>bottom-edge)speed=Math.min(1500,(y-bottom+edge)*1500/84);
        }
        // 소수점 이동량을 누적하여 작은 이동도 브라우저의 픽셀 반올림으로 사라지지 않게 한다.
        const maxScroll=Math.max(0,list.scrollHeight-list.clientHeight);
        if(!speed||(speed<0&&list.scrollTop<=0)||(speed>0&&list.scrollTop>=maxScroll))scrollCarry=0;
        else{
            if(Math.sign(scrollCarry)!==Math.sign(speed))scrollCarry=0;
            scrollCarry+=speed*dt;
            const step=Math.trunc(scrollCarry);scrollCarry-=step;
            if(step)list.scrollTop=Math.max(0,Math.min(maxScroll,list.scrollTop+step));
        }
        update();frame=requestAnimationFrame(tick);
    };
    const move=e=>{
        if(done||e.pointerId!==event.pointerId)return;
        x=e.clientX;y=e.clientY;
        if(!moved){if(Math.hypot(x-event.clientX,y-event.clientY)<5)return;moved=true;buildGhost();lastFrameTime=performance.now();frame=requestAnimationFrame(tick)}
        update();
    };
    const finish=cancel=>{
        if(done)return;done=true;cancelAnimationFrame(frame);
        grip.removeEventListener('pointermove',move);grip.removeEventListener('pointerup',up);grip.removeEventListener('pointercancel',abort);grip.removeEventListener('lostpointercapture',abort);
        window.removeEventListener('blur',blur);window.removeEventListener('keydown',key);
        ghost?.remove();line?.remove();row.style.opacity=oldOpacity;
        if(moved)wraps.forEach((w,i)=>{w.style.transition='none';w.style.transform=saved[i].transform;w.getBoundingClientRect();w.style.transition=saved[i].transition});
        if(grip.hasPointerCapture(event.pointerId))grip.releasePointerCapture(event.pointerId);
        onFinish(!cancel&&moved&&to!==from?wraps[to].querySelector('.track'):null);
    };
    const up=e=>{if(e.pointerId===event.pointerId){move(e);finish(false)}};
    const abort=e=>{if(e.pointerId===event.pointerId)finish(true)};
    const blur=()=>finish(true),key=e=>{if(e.key==='Escape'){e.preventDefault();finish(true)}};
    grip.addEventListener('pointermove',move);grip.addEventListener('pointerup',up);grip.addEventListener('pointercancel',abort);grip.addEventListener('lostpointercapture',abort);
    window.addEventListener('blur',blur);window.addEventListener('keydown',key);
    try{grip.setPointerCapture(event.pointerId)}catch{finish(true)}
}

// 전체화면은 문서 전체에 요청하여 모달과 본문에 추가되는 드래그 복제본도 유지한다.
function bindPlayerFullscreen(reportError){
    const signature=document.querySelector('#screen .signature');
    if(!signature||$('fullscreenBtn'))return;
    const root=document.documentElement;
    const button=create('button','player-fullscreen');button.id='fullscreenBtn';button.type='button';
    signature.append(button);
    const enterIcon='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M1.5 8V1.5H8M16 1.5h6.5V8M22.5 16v6.5H16M8 22.5H1.5V16" fill="none" stroke="currentColor" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const exitIcon='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M1.5 8H8V1.5M16 1.5V8h6.5M22.5 16H16v6.5M8 22.5V16H1.5" fill="none" stroke="currentColor" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const current=()=>document.fullscreenElement||document.webkitFullscreenElement||document.webkitCurrentFullScreenElement||null;
    const active=()=>!!current()||document.webkitIsFullScreen===true;
    const standardEnter=()=>typeof root.requestFullscreen==='function'&&typeof document.exitFullscreen==='function'&&document.fullscreenEnabled!==false;
    const legacyEnter=()=>typeof (root.webkitRequestFullscreen||root.webkitRequestFullScreen)==='function'&&typeof (document.webkitExitFullscreen||document.webkitCancelFullScreen)==='function'&&document.webkitFullscreenEnabled!==false;
    let pending=null,timer=0;
    const sync=()=>{
        const on=active(),supported=on||standardEnter()||legacyEnter();
        const label=on?'전체화면 해제':supported?'전체화면':'이 브라우저에서는 전체화면을 지원하지 않습니다.';
        button.innerHTML=on?exitIcon:enterIcon;
        button.setAttribute('aria-label',label);button.title=label;
        button.setAttribute('aria-pressed',String(on));button.disabled=!supported||pending!==null;
    };
    const finish=(request,error=false)=>{
        if(pending!==request)return;
        clearTimeout(timer);pending=null;sync();
        if(error)reportError('전체화면 전환에 실패했습니다. 브라우저의 전체화면 허용 여부를 확인해 주세요.');
    };
    const change=()=>{if(pending!==null&&active()===pending.target)finish(pending);else sync()};
    const failure=()=>{if(pending!==null)finish(pending,true);else sync()};
    for(const event of ['fullscreenchange','webkitfullscreenchange'])document.addEventListener(event,change);
    for(const event of ['fullscreenerror','webkitfullscreenerror'])document.addEventListener(event,failure);
    button.onclick=()=>{
        if(pending!==null)return;
        const on=active();
        const request={target:!on};pending=request;sync();
        try{
            let result;
            // 사용자 클릭 이벤트 안에서 즉시 호출해야 전체화면 권한이 유지된다.
            if(on){
                if(document.fullscreenElement&&typeof document.exitFullscreen==='function')result=document.exitFullscreen();
                else if(typeof (document.webkitExitFullscreen||document.webkitCancelFullScreen)==='function')result=(document.webkitExitFullscreen||document.webkitCancelFullScreen).call(document);
                else if(typeof document.exitFullscreen==='function')result=document.exitFullscreen();
                else throw new Error('전체화면 해제 미지원');
            }else if(standardEnter())result=root.requestFullscreen();
            else if(legacyEnter())result=(root.webkitRequestFullscreen||root.webkitRequestFullScreen).call(root);
            else throw new Error('전체화면 진입 미지원');
            // 구형 WebKit은 Promise를 반환하지 않으므로 실제 상태 이벤트를 기다린다.
            if(pending===request){
                timer=setTimeout(()=>finish(request,active()!==request.target),4000);
                if(active()===request.target)finish(request);
            }
            if(result&&typeof result.then==='function')Promise.resolve(result).then(()=>{if(active()===request.target)finish(request)}).catch(()=>finish(request,true));
        }catch(error){finish(request,true)}
    };
    sync();
}

// STEP 24: 기존 버튼과 입력 이벤트를 재사용하는 전역 키보드 단축키.
function bindPlayerKeyboardShortcuts(view){
    document.addEventListener('keydown',event=>{
        // 기존 키보드 조작, 한글 조합, 브라우저 조합키 및 모달의 입력을 우선한다.
        if(event.defaultPrevented||event.isComposing||event.keyCode===229||event.ctrlKey||event.altKey||event.metaKey||event.shiftKey||$('modal')?.open||$('songReview')?.open)return;
        const target=event.target;
        if(target instanceof Element){
            if(target.closest('textarea,select,[role="textbox"]')||target.isContentEditable)return;
            const input=target.closest('input');
            if(input&&input.type!=='range')return;
            // 수동 크로스페이드 슬라이더의 기존 방향키 조작은 유지한다.
            if(input?.id==='fade'&&event.key.startsWith('Arrow'))return;
        }
        const key=event.key;
        if(!['f','F','F11',' ','Spacebar','ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(key))return;
        if(key==='f'||key==='F'||key==='F11'){
            const button=$('fullscreenBtn');
            // 브라우저가 F11을 페이지에 전달하지 않거나 API가 미지원이면 기본 동작을 막지 않는다.
            if(!button||button.disabled)return;
            event.preventDefault();
            if(!event.repeat&&!view.gestureBusy)button.click();
            return;
        }
        // 방향키의 페이지 스크롤 및 Space의 기본 스크롤/버튼 중복 활성화를 방지한다.
        event.preventDefault();
        if(view.gestureBusy)return;
        if(key===' '||key==='Spacebar'){
            // 커버 터치와 같은 경로를 사용해 재생 성공 후 기존 피드백을 표시한다.
            if(!event.repeat)$('cover').click();
            return;
        }
        const seek=key==='ArrowLeft'||key==='ArrowRight';
        stepPlayerRange(seek?'seek':'volume',key==='ArrowLeft'||key==='ArrowDown'?-5:5);
    });
}

// 방향키와 커버 더블탭이 동일한 탐색 및 피드백 경로를 사용한다.
function stepPlayerRange(kind,step){
    const input=$(kind==='seek'?'progress':'volume');
    if(!input||input.disabled)return;
    const value=Number(input.value),min=Number(input.min),max=Number(input.max);
    if(![value,min,max].every(Number.isFinite))return;
    const next=Math.max(min,Math.min(max,value+step));
    if(next===value)return;
    // 표시 타임라인/볼륨의 기존 입력 경로로 전달하여 재생 및 저장 정책을 유지한다.
    input.value=String(next);
    input.dispatchEvent(new Event('input',{bubbles:true}));
    // 기존 입력 함수가 실제로 반영한 값만 표시한다. 거부된 탐색이나 경계에서는 표시하지 않는다.
    const applied=Number(input.value),delta=applied-value;
    if(Number.isFinite(applied)&&Math.abs(applied-next)<=.11&&Math.abs(delta)>=.05){
        showCoverKeyFeedback(kind,delta,applied);
    }
}

// 터치로 커버 좌우를 두 번 누르면 5초 탐색한다. 마우스와 키보드는 기존 클릭을 유지한다.
function bindCoverTouchSeek(view){
    const cover=$('cover');if(!cover)return;
    const doubleTapMs=300;
    let pending=null,recentTouch=null;
    const cancelPending=()=>{
        if(pending){clearTimeout(pending.timer);pending=null;}
    };
    const reset=()=>{cancelPending();recentTouch=null;};
    // 커버에 한해 더블탭 확대를 막고 스크롤과 두 손가락 확대는 허용한다.
    cover.style.touchAction='manipulation';
    cover.addEventListener('pointerdown',event=>{
        recentTouch=null;
        if(event.pointerType!=='touch'||!event.isPrimary)cancelPending();
    });
    cover.addEventListener('pointerup',event=>{
        if(event.pointerType==='touch'&&event.isPrimary){
            recentTouch={at:performance.now(),x:event.clientX,y:event.clientY};
        }
    });
    cover.addEventListener('pointercancel',reset);
    // 다른 컨트롤 조작이나 페이지 이탈 시 대기 중인 단일 탭을 취소한다.
    document.addEventListener('pointerdown',event=>{if(!cover.contains(event.target))reset();},true);
    document.addEventListener('visibilitychange',()=>{if(document.hidden)reset();});
    window.addEventListener('pagehide',reset);
    cover.addEventListener('click',event=>{
        const now=performance.now();
        // 클릭에 터치 종류가 노출되지 않는 브라우저에서는 직전 손가락 뗌의 좌표와 시간을 사용한다.
        const matchingTouch=event.detail>0&&recentTouch&&now-recentTouch.at<=750&&
            Math.hypot(event.clientX-recentTouch.x,event.clientY-recentTouch.y)<=32;
        const fromTouch=event.pointerType==='touch'||event.sourceCapabilities?.firesTouchEvents||matchingTouch;
        recentTouch=null;
        if(!fromTouch){cancelPending();return;}
        if(event.defaultPrevented){cancelPending();return;}
        // 터치 클릭만 가로채 실제 재생 토글이 두 번 실행되지 않도록 한다.
        event.preventDefault();event.stopImmediatePropagation();
        if(view.gestureBusy||$('modal')?.open||document.hidden){cancelPending();return;}
        const bounds=cover.getBoundingClientRect();
        const side=event.clientX<bounds.left+bounds.width/2?-1:1;
        if(pending&&now-pending.at<=doubleTapMs&&pending.side===side){
            cancelPending();
            stepPlayerRange('seek',side*5);
            return;
        }
        // 반대쪽 탭은 탐색으로 간주하지 않고 마지막 탭만 단일 탭 후보로 유지한다.
        cancelPending();
        const tap={at:now,side,timer:null};pending=tap;
        tap.timer=setTimeout(()=>{
            if(pending!==tap)return;
            pending=null;
            if(!view.gestureBusy&&!$('modal')?.open&&!document.hidden)cover.click();
        },doubleTapMs);
    },true);
}

// STEP 24-1: 단축키 결과를 커버 위에 표시하되 재생 및 포인터 입력에는 관여하지 않는다.
function showCoverKeyFeedback(kind,delta,applied){
    const cover=$('cover');if(!cover||!Number.isFinite(delta)||Math.abs(delta)<.05)return;
    const amount=kind==='seek'?Math.round(Math.abs(delta)*10)/10:Math.round(Math.abs(delta));
    if(!amount)return;
    // 같은 종류의 연속 입력은 마지막 효과로 교체하고, 다른 종류는 독립적으로 유지한다.
    cover.querySelector(`.cover-key-feedback[data-kind="${kind}"]`)?.remove();
    const feedback=create('span','cover-key-feedback');
    feedback.dataset.kind=kind;feedback.dataset.direction=delta<0?'back':'forward';
    feedback.setAttribute('aria-hidden','true');
    const badge=create('span','cover-key-feedback-badge');
    const label=create('span','cover-key-feedback-value',kind==='volume'?`${Math.round(applied)}%`:`${delta<0?'-':'+'}${amount}`);
    // 탐색은 부호와 숫자만 표시하고 음량은 기존 아이콘을 유지한다.
    if(kind==='volume'){
        const glyph=create('span','cover-key-feedback-glyph');
        putIcon(glyph,'volume');badge.append(glyph);
    }
    badge.append(label);feedback.append(badge);cover.append(feedback);
    // 각 요소만 제거하여 빠른 연속 입력에서 이전 타이머가 새 표시를 지우지 않도록 한다.
    const reduced=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    setTimeout(()=>feedback.remove(),reduced?220:1500);
}

// 확정된 자유 회전 주사위 시안. 실제 곡 선택과는 독립적으로 마지막 회전만 완료한다.
function createDiceRoll(canvas){
  const ctx=canvas.getContext('2d');
  const faces=[
    {n:[0,0,1],u:[1,0,0],v:[0,1,0],p:5},
    {n:[0,0,-1],u:[1,0,0],v:[0,-1,0],p:2},
    {n:[1,0,0],u:[0,0,-1],v:[0,1,0],p:3},
    {n:[-1,0,0],u:[0,0,1],v:[0,1,0],p:4},
    {n:[0,1,0],u:[1,0,0],v:[0,0,-1],p:1},
    {n:[0,-1,0],u:[1,0,0],v:[0,0,1],p:6}
  ];
  const dots={1:[[0,0]],2:[[-1,-1],[1,1]],3:[[-1,-1],[0,0],[1,1]],4:[[-1,-1],[1,-1],[-1,1],[1,1]],5:[[-1,-1],[1,-1],[0,0],[-1,1],[1,1]],6:[[-1,-1],[1,-1],[-1,0],[1,0],[-1,1],[1,1]]};
  const unit=v=>{const l=Math.hypot(...v);return v.map(x=>x/l);};
  const mul=([w,x,y,z],[a,b,c,d])=>[w*a-x*b-y*c-z*d,w*b+x*a+y*d-z*c,w*c-x*d+y*a+z*b,w*d+x*c-y*b+z*a];
  const axisQ=(axis,a)=>{const u=unit(axis),s=Math.sin(a/2);return [Math.cos(a/2),...u.map(x=>x*s)];};
  const turn=(q,v)=>mul(mul(q,[0,...v]),[q[0],-q[1],-q[2],-q[3]]).slice(1);
  function slerp(a,b,t){let d=a.reduce((s,x,i)=>s+x*b[i],0);if(d<0){b=b.map(x=>-x);d=-d;}d=Math.min(1,d);if(d>.9995)return unit(a.map((x,i)=>x+(b[i]-x)*t));const h=Math.acos(d),s=Math.sin(h);return unit(a.map((x,i)=>(x*Math.sin((1-t)*h)+b[i]*Math.sin(t*h))/s));}
  const upper=q=>faces.reduce((a,b)=>turn(q,a.n)[2]>turn(q,b.n)[2]?a:b);
  let orientation=[1,0,0,0],settled=orientation,frameId=null,generation=0;
  // 중심을 고정하고 원근 왜곡 없이 보이는 면만 투영한다.
  function draw(q){
    ctx.clearRect(0,0,canvas.width,canvas.height);ctx.save();ctx.translate(canvas.width/2,canvas.height/2);ctx.scale(2,2);
    const visible=faces.map(f=>({...f,N:turn(q,f.n),U:turn(q,f.u),V:turn(q,f.v)})).filter(f=>f.N[2]>.00001).sort((a,b)=>a.N[2]-b.N[2]);
    for(const f of visible){ctx.save();const r=36;ctx.transform(f.U[0],f.U[1],f.V[0],f.V[1],f.N[0]*r,f.N[1]*r);
      const c=Math.round(29+12*f.N[2]);ctx.fillStyle=`rgb(${c},${c+27},${c+14})`;ctx.strokeStyle='#dac18b';

      // 주사위 외곽선 두께
      ctx.lineWidth=5.0;

      // 주사위 모서리 둥글기
      ctx.beginPath();
      ctx.roundRect(-r,-r,2*r,2*r,10);
      ctx.fill();
      ctx.stroke();

      // 주사위 점 크기 및 간격
      ctx.fillStyle='#e8d0a0';
      for(const [x,y] of dots[f.p]){ctx.beginPath();ctx.arc(x*18.5,y*18.5,6,0,Math.PI*2.2);ctx.fill();}ctx.restore();
    }ctx.restore();
  }
  const randomAxis=()=>unit([0,1,2].map(()=> (Math.random()<.5?-1:1)*(.35+Math.random())));
  function cancel(){
    generation++;
    if(frameId!==null)cancelAnimationFrame(frameId);
    frameId=null;orientation=settled;draw(orientation);
  }
  function roll(onComplete){
    // 이전 프레임 예약을 취소하고 마지막으로 그린 각도부터 새 회전을 시작한다.
    const token=++generation;
    if(frameId!==null)cancelAnimationFrame(frameId);
    const base=orientation,A=randomAxis(),B=randomAxis(),a=(2.3+Math.random()*1.4)*Math.PI,b=(1.1+Math.random()*1.5)*Math.PI;
    // 서로 다른 사선 축을 연속 합성하여 순간 회전축이 변하도록 한다.
    const free=t=>{const e=1-Math.pow(1-t,2.3);return unit(mul(mul(axisQ(B,b*e),axisQ(A,a*e)),base));};
    const end=free(1),n=turn(end,upper(end).n),tilt=Math.acos(Math.max(-1,Math.min(1,n[2])));
    // 가장 위쪽인 면을 수평으로 맞춘다.
    const flat=tilt<1e-8?end:unit(mul(axisQ([n[1],-n[0],0],tilt),end));
    // 윗면의 모서리를 가장 가까운 가로·세로 방향에 맞춘다.
    const uAxis=turn(flat,upper(flat).u),yaw=Math.atan2(uAxis[1],uAxis[0]);
    const correction=Math.round(yaw/(Math.PI/2))*(Math.PI/2)-yaw;
    const target=unit(mul(axisQ([0,0,1],correction),flat));
    let start=null;
    function frame(now){
      if(token!==generation)return;
      if(start===null)start=now;
      const t=Math.min(1,(now-start)/1000),u=Math.max(0,(t-.50)/.50),blend=u*u*(3-2*u);
      orientation=slerp(free(t),target,blend);draw(orientation);
      if(t<1){frameId=requestAnimationFrame(frame);return;}
      orientation=target;settled=target;draw(target);frameId=null;onComplete();
    }
    frameId=requestAnimationFrame(frame);
  }
  draw(orientation);
  return {roll,cancel};
}

class ChristmasPlayerPreview {
    constructor(provider, { readOnly = false } = {}) {
        this.readOnly=readOnly;
        this.provider=provider; this.mode="A"; this.activeMode="A"; this.auto=true; this.fade=2;
        const volumePreference=readVolumePreference();
        this.volume=volumePreference.volume; this.muted=volumePreference.muted;
        this.playing=!readOnly; this.repeat=0; this.shuffled=false; this.position=readOnly?0:52; this.searchOpen=false;
        this.panel=null; this.errorTimer=null; this.gestureBusy=false; this.cycleEnded=false;
        document.querySelectorAll("[data-icon]").forEach(e=>putIcon(e,e.dataset.icon));
        const diceCanvas=$('diceCanvas');
        if(diceCanvas){this.diceRoll=createDiceRoll(diceCanvas);$('diceRoll').onclick=()=>this.rollRandomTrack();}
        this.bind(); this.snow(); this.clock(); this.renderCurrent(); this.renderQueue(); this.renderMode(); this.renderVolume();
        bindPlayerFullscreen(message=>this.error(message));
        bindPlayerKeyboardShortcuts(this);
        bindCoverTouchSeek(this);
        this.paintRange($("fade"));
        setInterval(()=>this.clock(),1000);
        // 실제 소리는 재생하지 않고 경과시간 표시만 흉내 낸다.
        if(!readOnly)setInterval(()=>{if(!this.playing)return;const duration=this.trackDuration(this.provider.state().current,this.activeMode);if(this.position+1>=duration){this.next(true)}else{this.position++;this.renderProgress()}},1000);
    }
    state(){return this.provider.state()}
    trackDuration(track,mode){return Math.floor(track?.playback_durations?.[mode] ?? track?.duration ?? 0)}
    paintRange(e){e.style.setProperty("--p",`${100*(Number(e.value)-Number(e.min))/(Number(e.max)-Number(e.min)||1)}%`)}
    clock(){const d=new Date();$("clockDate").textContent=`${d.toLocaleString("en-US",{month:"short"}).toUpperCase()} ${d.getDate()}  `;$("clockHour").textContent=String(d.getHours()).padStart(2,"0");$("clockMinute").textContent=String(d.getMinutes()).padStart(2,"0");$("clock").dateTime=d.toISOString();$("clock").setAttribute("aria-label",`${$("clockDate").textContent}${$("clockHour").textContent}:${$("clockMinute").textContent}`)}
    snow(){
        // 초기 플레이어의 눈꽃과 별 모양을 복원하고 작은 점은 보조 입자로만 사용한다.
        const symbols=["❄︎","❄︎","✧","❄︎","❄︎","✧","·"];
        for(let i=0;i<35;i++){
            const symbol=symbols[i%symbols.length], dot=symbol==="·";
            const el=create("i",dot?"snow-dot":"flake",symbol);
            const size=dot?.78:(1.2+(i*7%8)*.1);
            const duration=11+i%9*1.6;
            el.style.cssText=`left:${(i*137+25)%1000/10}%;font-size:${size}cqw;--flake-opacity:${.42+i%4*.055};--fall-duration:${duration}s;--drift:${i%2===0?4.2:-3.1}cqw;animation-delay:-${(i*.73)%duration}s`;
            $("snow").append(el);
        }
    }
    error(message,action=null){
        clearTimeout(this.errorTimer);
        const errorBox=$("error");errorBox.style.backgroundColor="";
        // 사용자 CSS를 덮어쓰지 않고 경고 메시지의 글자 크기와 내부 여백만 조정한다.
        Object.assign(errorBox.style,{
            fontSize:"clamp(14px, 1.35cqw, 18px)",
            padding:"clamp(12px, 1.2cqw, 18px) clamp(18px, 1.8cqw, 28px)",
            lineHeight:"1.5"
        });
        // 이미 표시 중인 경고는 현재 위치에서 갱신하고, 닫히는 중이면 자연스럽게 다시 표시한다.
        const visible=!errorBox.hidden;
        const running=this.warningAnimation;
        const computed=visible?getComputedStyle(errorBox):null;
        const from=visible?{transform:computed.transform,opacity:computed.opacity}:{transform:"translateY(14px)",opacity:0};
        running?.cancel();this.warningAnimation=null;
        errorBox.textContent=message;errorBox.hidden=false;
        if(action){const link=create('button','retry',action.label);link.type='button';Object.assign(link.style,{textDecoration:'underline',marginLeft:'1em',color:'inherit',cursor:'pointer'});link.onclick=action.run;errorBox.append(link)}
        const animate=typeof errorBox.animate==="function"&&!window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if(animate){
            this.warningAnimation=errorBox.animate([from,{transform:"translateY(0px)",opacity:1}],{duration:220,easing:"cubic-bezier(.2,.7,.2,1)"});
        }
        // 새 경고가 들어오면 이전 숨김 타이머와 애니메이션을 취소한다.
        this.errorTimer=setTimeout(()=>{
            this.warningAnimation?.cancel();this.warningAnimation=null;
            if(!animate){errorBox.hidden=true;return}
            const closing=errorBox.animate([{transform:"translateY(0px)",opacity:1},{transform:"translateY(14px)",opacity:0}],{duration:200,easing:"ease-in",fill:"forwards"});
            this.warningAnimation=closing;
            closing.onfinish=()=>{
                if(this.warningAnimation!==closing)return;
                errorBox.hidden=true;closing.cancel();this.warningAnimation=null;
            };
        },4000);
    }
    thumb(t){const e=create("span","thumb");e.style.background=t.color;putIcon(e,"snow");return e}
    trackText(t){const e=create("span","track-text");e.append(create("span","track-title",t.title),create("span","track-artist",t.artist||""));return e}
    duration(t,mode=this.mode){return create("span","duration",formatTime(this.trackDuration(t,mode)))}
    resultRow(t,action,handler){const e=create("button","result-row");e.type="button";e.append(this.thumb(t),this.trackText(t),this.duration(t,"C"));if(action){const marker=create("span");putIcon(marker,action);e.append(marker)}e.onclick=handler;return e}
    bind(){
        // 재생 버튼과 앨범 커버는 동일한 재생 상태 변경 로직을 사용한다.
        const togglePlayback=()=>{
            if(this.gestureBusy)return;
            // 자연 종료 뒤에는 마지막 곡이 아니라 새 재생 주기를 시작한다.
            if(this.cycleEnded){if(this.provider.restart(this.mode,this.shuffled,this.mode==="C"&&this.shuffled))this.startTrack();return}
            if(this.position>=this.trackDuration(this.state().current,this.activeMode))this.position=0;
            this.playing=!this.playing;this.renderPlaying();this.renderProgress();
        };
        $("play").onclick=togglePlayback;
        $("cover").onclick=()=>{
            const wasPlaying=this.playing;
            togglePlayback();
            // 실제 재생 상태가 바뀌었을 때만 변경된 상태의 아이콘을 표시한다.
            if(this.playing!==wasPlaying)this.showCoverFeedback();
        };
        $("next").onclick=()=>this.next(false);$("previous").onclick=()=>this.previous();
        $("progress").oninput=e=>{this.cycleEnded=false;this.position=+e.target.value;this.renderProgress()};
        $("mute").onclick=()=>{this.muted=!this.muted;this.renderVolume();saveVolumePreference(this.volume,this.muted)};
        $("volume").oninput=e=>{this.volume=+e.target.value;this.muted=false;this.renderVolume();saveVolumePreference(this.volume,this.muted)};
        // 볼륨 조절 영역에서만 마우스 휠 한 단계당 표시 볼륨을 5%씩 변경한다.
        const volumeInput=$("volume");
        volumeInput.closest('.volume-controls')?.addEventListener('wheel',event=>{
            if(event.defaultPrevented||event.ctrlKey||event.altKey||event.metaKey||event.shiftKey||
                $('modal')?.open||this.gestureBusy||volumeInput.disabled)return;
            if(!Number.isFinite(event.deltaY)||event.deltaY===0||Math.abs(event.deltaX)>Math.abs(event.deltaY))return;
            // 볼륨 조절 중에는 기본 스크롤 및 슬라이더의 중복 변경을 방지한다.
            event.preventDefault();
            const value=Number(volumeInput.value),min=Number(volumeInput.min),max=Number(volumeInput.max);
            if(![value,min,max].every(Number.isFinite))return;
            const next=Math.max(min,Math.min(max,value+(event.deltaY<0?5:-5)));
            if(next===value)return;
            // 기존 슬라이더 입력 경로를 재사용하여 음소거 해제 및 기기별 저장 정책을 유지한다.
            volumeInput.value=String(next);
            volumeInput.dispatchEvent(new Event('input',{bubbles:true}));
        },{passive:false});
        document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>{this.mode=b.dataset.mode;if(this.mode!=="C"||this.repeat===1)this.provider.refillMissing(this.mode);this.renderMode();this.renderQueue()});
        $("auto").onclick=()=>{this.auto=!this.auto;this.renderMode()};$("fade").oninput=e=>{this.fade=+e.target.value;$("fadeValue").textContent=this.fade.toFixed(1)+"초";this.paintRange(e.target)};
        $("repeat").onclick=()=>{this.repeat=(this.repeat+1)%3;if(this.repeat===1)this.provider.refillMissing(this.mode);this.renderMode();this.renderQueue()};
        $("shuffle").onclick=()=>{this.shuffled=!this.shuffled;this.provider.shuffle(this.shuffled);this.renderMode();this.renderQueue()};
        $("searchBtn").onclick=()=>this.search(!this.searchOpen);$("clear").onclick=()=>this.search(false);
        // 검색어를 모두 지워도 검색창과 포커스를 유지한다. 명시적인 닫기만 기존 동작을 수행한다.
        $("filter").oninput=()=>this.renderQueue();
        bindQueueTitleHover($("tracks"),()=>this.gestureBusy);
        $("menuBtn").onclick=()=>this.togglePopup("menu");$("settings").onclick=()=>this.togglePopup("settingsPanel");
        // 기존 검색·더보기 버튼의 스타일을 재사용하여 곡 추가를 바로 열 수 있게 한다.
        let addBtn=$("addBtn");
        if(!addBtn){
            addBtn=create("button","icon-btn");addBtn.id="addBtn";addBtn.type="button";
            addBtn.setAttribute("aria-label","곡 추가");addBtn.title="곡 추가";
            addBtn.dataset.icon="plus";putIcon(addBtn,"plus");
            $("menuBtn").before(addBtn);
        }
        addBtn.onclick=()=>this.openPanel("add");
        if($("myPlaylistsBtn"))$("myPlaylistsBtn").onclick=()=>{if(location.protocol!=="file:")this.openPanel("myPlaylists")};
        // 바로가기와 중복되는 더보기 메뉴 항목만 제거한다.
        $("menu").querySelector('[data-panel="add"]')?.remove();
        document.querySelectorAll("[data-panel]").forEach(b=>b.onclick=()=>this.openPanel(b.dataset.panel));
        $("modalClose").onclick=()=>$("modal").close();$("modal").addEventListener("close",()=>{this.panel=null});
        $("modal").onpointerdown=e=>{if(e.isPrimary&&e.button===0&&e.target===$("modal")){const r=$("modal").getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)$("modal").close()}};
        document.addEventListener("click",e=>{if(!e.target.closest(".popup,#menuBtn,#settings"))this.closePopups()});
    }
    showCoverFeedback(){
        const cover=$("cover");
        // 연속 터치 시 이전 효과를 제거하고 마지막 상태만 표시한다.
        cover.querySelector(".cover-feedback")?.remove();
        const feedback=create("span","cover-feedback");
        feedback.dataset.playing=String(this.playing);
        feedback.setAttribute("aria-hidden","true");
        const ring=create("span","cover-feedback-ring");
        const glyph=create("span","cover-feedback-glyph");
        putIcon(glyph,this.playing?"play":"pause");
        feedback.append(ring,glyph);
        cover.append(feedback);
        // 각 효과의 자기 요소만 제거하여 연속 터치에도 새 효과가 유지되도록 한다.
        const reduced=window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        setTimeout(()=>feedback.remove(),reduced?220:650);
    }
    renderPlaying(){
        const playing=this.playbackDisplayActive?.()??this.playing;
        const label=playing?"일시정지":"재생";
        const button=$("play"),glyph=playing?"pause":"play";
        // 동일한 아이콘은 다시 생성하지 않고 실제 표시 상태가 바뀔 때만 교체한다.
        if(button.dataset.playbackGlyph!==glyph){putIcon(button,glyph);button.dataset.playbackGlyph=glyph}
        button.setAttribute("aria-label",label);
        $("cover").setAttribute("aria-label",label);
        // 다른 조작으로 상태가 바뀌면 이전 상태의 커버 효과를 제거한다.
        const feedback=$("cover").querySelector(".cover-feedback");
        if(feedback&&feedback.dataset.playing!==String(playing))feedback.remove();
    }
    renderProgress(){const max=this.trackDuration(this.state().current,this.activeMode);$("progress").max=Math.max(max,1);$("progress").value=Math.min(this.position,max);$("elapsed").textContent=formatTime(Math.min(this.position,max));$("duration").textContent=formatTime(max);this.paintRange($("progress"))}
    renderCurrent(){const t=this.state().current;setSongTitle(t?.title||"재생할 곡이 없습니다",t?.song_id??null);$("songArtist").textContent=t?.artist||"";$("coverArtist").textContent=t?.artist||"Christmas";$("coverTitle").textContent=t?.title||"Player";$("cover").style.setProperty("--cover-color",t?.color||"#762f3c");$("coverTitle").style.fontSize=t?.title.length>22?"2.4cqw":"";this.renderProgress();this.renderPlaying()}
    startTrack(){this.cycleEnded=false;this.activeMode=this.mode;this.position=0;this.playing=true;this.renderCurrent();this.renderQueue()}
    select(t){if(this.gestureBusy)return;try{this.provider.select(t.song_id,this.mode,this.repeat);this.startTrack()}catch(e){this.error(e.message)}}
    next(natural){
        if(this.gestureBusy)return;
        if(this.provider.next(this.mode,this.repeat,natural,this.shuffled))this.startTrack();
        else{this.cycleEnded=natural;this.position=this.trackDuration(this.state().current,this.activeMode);this.playing=false;this.renderPlaying();this.renderProgress()}
    }
    previous(){
        if(this.gestureBusy)return;
        if(this.position>3){this.cycleEnded=false;this.position=0;this.renderProgress();return}
        if(this.provider.previous(this.mode))this.startTrack();
        else{this.cycleEnded=false;this.position=0;this.renderProgress()}
    }
    renderVolume(){$("volume").value=this.muted?0:this.volume;this.paintRange($("volume"));putIcon($("mute"),this.muted||this.volume===0?"mute":"volume");$("mute").setAttribute("aria-label",this.muted?"음소거 해제":"음소거")}
    renderDiceMode(original){
        const controls=$('originalControls'),button=$('diceRoll');
        if(!button){controls.style.visibility=original?'visible':'hidden';controls.inert=!original;return;}
        controls.style.visibility='visible';controls.inert=false;
        controls.classList.toggle('dice-mode',!original);button.hidden=original;
        if(this.diceMode!==this.mode){this.diceRoll?.cancel();this.diceMode=this.mode;}
    }
    diceCandidates(){
        const state=this.state(),current=state.current?.song_id;
        const missing=new Set(state.unavailable_song_ids||[]),seen=new Set();
        // A/B 대기열은 재생 가능한 수록곡 전체에서 현재곡을 뺀 목록이다.
        return (state.waiting||[]).filter(track=>{
            if(!track.song_id||track.song_id===current||track.audio_available===false||missing.has(track.song_id)||seen.has(track.song_id))return false;
            seen.add(track.song_id);return true;
        });
    }
    canRollDice(){
        if(this.mode!=='A'&&this.mode!=='B')return false;
        if(this.diceSelecting||this.gestureBusy||this.audioTransition)return false;
        return !this.readOnly||this.canQueueWrite();
    }
    rollRandomTrack(){
        if(!this.diceRoll||!this.canRollDice())return;
        if(!this.diceCandidates().length){this.error('무작위로 선택할 다른 곡이 없습니다.');return;}
        const mode=this.mode;
        this.diceRoll.roll(async()=>{
            // 마지막 회전이 끝났을 때의 실제 상태만 사용한다. 이전 클릭은 요청을 보내지 않는다.
            if(this.mode!==mode||!this.canRollDice()){return;}
            const tracks=this.diceCandidates();
            if(!tracks.length){this.error('무작위로 선택할 다른 곡이 없습니다.');return;}
            const track=tracks[Math.floor(Math.random()*tracks.length)];
            this.diceSelecting=true;
            try{await this.select(track)}catch(error){this.error(error.message||'무작위 곡 선택에 실패했습니다.');}
            finally{this.diceSelecting=false;}
        });
    }
    renderMode(){this.syncTempo?.();const original=this.mode==="C";document.querySelectorAll("[data-mode]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.mode===this.mode)));$("cfStatus").textContent="크로스페이드 · "+(original?"OFF":"ON");$("cfStatus").style.color=original?"#718478":"";$("autoGroup").classList.toggle("dim",original);$("auto").disabled=original;$("auto").setAttribute("aria-checked",String(this.auto&&!original));$("fade").disabled=this.auto||original;$("fadeGroup").classList.toggle("dim",this.auto||original);this.renderDiceMode(original);putIcon($("repeat"),this.repeat===2?"repeat1":"repeat");$("repeat").classList.toggle("active",this.repeat!==0);$("repeat").setAttribute("aria-label",["반복 없음","전체 반복","한 곡 반복"][this.repeat]);$("shuffle").classList.toggle("active",this.shuffled);$("shuffle").setAttribute("aria-pressed",String(this.shuffled))}
    search(open){this.searchOpen=open;$("searchWrap").classList.toggle("open",open);$("searchWrap").inert=!open;$("searchBtn").classList.toggle("active",open);$("searchBtn").setAttribute("aria-expanded",String(open));if(open){this.closePopups();$("filter").focus()}else{$("filter").value="";$("filter").blur();this.renderQueue()}}
    closePopups(){$("menu").hidden=true;$("settingsPanel").hidden=true;$("menuBtn").setAttribute("aria-expanded","false");$("settings").setAttribute("aria-expanded","false")}
    togglePopup(id){const show=$(id).hidden;this.closePopups();$(id).hidden=!show;$(id==="menu"?"menuBtn":"settings").setAttribute("aria-expanded",String(show))}
    renderQueue(){
        const list=$("tracks"),scroll=list.scrollTop;list.replaceChildren();const key=$("filter").value.trim().toLowerCase();
        const state=this.state();const matches=t=>matchesTrack(t,key);
        const waiting=state.waiting.filter(matches),completed=this.mode==="C"?state.completed.filter(matches):[];
        const rows=[...waiting,...completed];
        for(const t of rows){
            if(t.completed&&t===completed[0])list.append(create("div","completed-heading","재생 완료"));
            const wrap=create("div","track-wrap");const back=create("div","track-back");back.setAttribute("aria-hidden","true");
            const row=create("div",t.completed?"track completed":"track");if(!t.completed)row.dataset.playbackId=t.playback_id;row.dataset.songId=t.song_id;
            const select=create("button","track-select");select.type="button";select.setAttribute("aria-label",t.title+" 재생");select.append(this.thumb(t),this.trackText(t),this.duration(t));
            const grip=create("button","grip");grip.type="button";grip.setAttribute("aria-label",t.title+" 순서 이동");putIcon(grip,"grip");row.append(select,grip);wrap.append(back,row);list.append(wrap);
            this.bindSwipe(t,wrap,row,back,select);if(t.completed){grip.disabled=true;grip.tabIndex=-1}else this.bindDrag(t,row,grip,list);
        }
        if(!rows.length)list.append(create("div","empty",key?"검색 결과가 없습니다.":"다음 트랙이 없습니다."));list.scrollTop=scroll;
    }
    bindSwipe(t,wrap,row,back,select){
        let start=null,dx=0,axis=null,suppressUntil=0;
        select.onclick=()=>{if(performance.now()>=suppressUntil)this.select(t)};
        row.addEventListener("pointerdown",e=>{if(e.target.closest(".grip")||e.button!==0||this.gestureBusy)return;start={x:e.clientX,y:e.clientY,id:e.pointerId};dx=0;axis=null;row.style.transition="none"});
        row.addEventListener("pointermove",e=>{if(!start||e.pointerId!==start.id)return;const x=e.clientX-start.x,y=e.clientY-start.y;if(axis===null&&Math.max(Math.abs(x),Math.abs(y))>8){axis=Math.abs(x)>Math.abs(y)*1.4?"x":"y";suppressUntil=performance.now()+700;if(axis==="x")row.setPointerCapture(e.pointerId)}if(axis==="x"){dx=x;row.classList.add("swiping");back.style.opacity=1;row.style.transform=`translateX(${dx}px)`}});
        const finish=(e,cancel)=>{if(!start||e.pointerId!==start.id)return;start=null;row.style.transition="transform .2s ease";if(axis!==null)suppressUntil=performance.now()+500;
            if(!cancel&&axis==="x"&&Math.abs(dx)>=Math.max(48,wrap.clientWidth*.28)){
                this.gestureBusy=true;row.style.transform=`translateX(${Math.sign(dx)*wrap.clientWidth}px)`;
                setTimeout(()=>{try{this.provider.remove(t.playlist_item_id);wrap.style.height="0";wrap.style.opacity="0";setTimeout(()=>{this.gestureBusy=false;this.renderQueue()},200)}catch(err){this.gestureBusy=false;row.style.transform="translateX(0)";back.style.opacity=0;row.classList.remove("swiping");this.error(err.message)}},200);
            }else{row.style.transform="translateX(0)";setTimeout(()=>{row.classList.remove("swiping");back.style.opacity=0},200)}
        };
        row.addEventListener("pointerup",e=>finish(e,false));row.addEventListener("pointercancel",e=>finish(e,true));row.addEventListener("pointerleave",e=>{if(axis!=="x")finish(e,true)});
    }
    bindDrag(t,row,grip,list){
        grip.addEventListener("pointerdown",e=>{
            if(e.button!==0||this.gestureBusy)return;e.preventDefault();e.stopPropagation();this.gestureBusy=true;
            floatQueueDrag(e,row,grip,list,target=>{
                this.gestureBusy=false;
                if(target){try{this.provider.move(t.playback_id,t.created_at,+target.dataset.playbackId)}catch(err){this.error(err.message)}}
                this.renderQueue();
            });
        });
        // 키보드 조작은 기존 이동 기능과 동일한 내부 정책을 사용한다.
        grip.addEventListener("keydown",e=>{if(!["ArrowUp","ArrowDown"].includes(e.key))return;e.preventDefault();const waiting=this.state().waiting;const index=waiting.findIndex(x=>x.playback_id===t.playback_id);const target=waiting[index+(e.key==="ArrowUp"?-1:1)];if(target){try{this.provider.move(t.playback_id,t.created_at,target.playback_id);this.renderQueue();$("tracks").querySelector(`[data-playback-id="${t.playback_id}"] .grip`)?.focus()}catch(err){this.error(err.message)}}});
    }
    openPanel(name){this.closePopups();this.panel=name;$("modalTitle").textContent={add:"곡 추가",archive:"보관곡",requests:"신청 현황",history:"재생 이력",edit:"곡 정보 수정",myPlaylists:"내 재생목록"}[name];this.renderPanel();if(!$("modal").open)$("modal").showModal()}
    renderPanel(){const body=$("modalBody");body.replaceChildren();const state=this.state();
        if(this.panel==="add"){this.openAdd(body);return}
        if(this.panel==="archive"){
            if(!state.archive.length)body.append(create("div","empty","보관곡이 없습니다."));
            for(const t of state.archive)body.append(this.resultRow(t,"plus",()=>{try{this.provider.restore(t.song_id,this.mode);this.renderQueue();this.renderPanel()}catch(e){body.prepend(create("div","message",e.message))}}));
        }else if(this.panel==="history"){
            if(!state.history.length)body.append(create("div","empty","재생 이력이 없습니다."));
            for(const t of [...state.history].reverse())body.append(this.resultRow(t,this.provider.member(t.song_id)?"play":"archive",()=>{if(this.provider.member(t.song_id)){this.select(t);$("modal").close()}else this.openPanel("archive")}));
        }else if(this.panel==="requests"){
            const labels={queued:"접수",downloading:"다운로드 중",analyzing:"분석 중",completed:"모의 완료",failed:"실패"};
            if(!state.requests.length)body.append(create("div","empty","신청 내역이 없습니다."));
            for(const r of state.requests){
                const row=create("div","result-row");row.append(this.trackText(r),create("span","request-state",labels[r.processing_state]||r.processing_state));
                if(r.processing_state==="failed"){
                    const retry=create("button","retry","재시도");retry.type="button";retry.onclick=()=>{try{const id=this.provider.submit({title:r.title,artist:r.artist,source_url:r.source_url},this.mode);this.scheduleRequest(id);this.renderPanel()}catch(e){body.prepend(create("div","message",e.message))}};row.append(retry);
                }
                body.append(row);if(r.processing_state==="failed"&&r.processing_error)body.append(create("div","message",r.processing_error));
            }
        }
    }
    scheduleRequest(requestId){
        for(const delay of [700,1700,3200])setTimeout(()=>{this.provider.advanceRequest(requestId);if(!this.gestureBusy)this.renderQueue();if(this.panel==="requests"&&$("modal").open)this.renderPanel()},delay);
    }
    openAdd(body){
        body.innerHTML=`<div class="add-tabs" role="group" aria-label="곡 추가 방식"><button id="addSearch" aria-pressed="true">곡 검색</button><button id="addUrl" aria-pressed="false">URL 입력</button></div><div class="modal-search"><input class="field" id="addQuery" maxlength="2048" placeholder="곡 제목 및 가수 검색" aria-label="곡 검색 또는 URL 입력" autocomplete="off"><button id="addFind" class="icon-btn" aria-label="조회">${icon("search")}</button></div><div id="results"></div><div id="metadata" class="metadata" hidden><div id="metaPreview"></div><label class="form-label" for="metaTitle">곡 제목</label><input id="metaTitle" class="field" maxlength="200"><label class="form-label" for="metaArtist">가수명 (선택)</label><input id="metaArtist" class="field" maxlength="200"><div id="metaSource" class="source"></div><div id="addError" class="message" role="alert"></div><button id="addConfirm" class="primary">곡 추가</button></div>`;
        body.append(create("div","note","UI 검증용 모의 데이터입니다. 검색·URL 조회·신청은 실제 외부 서비스에 전송하지 않습니다."));
        let type="search",selected=null;
        const reset=()=>{$("results").replaceChildren();$("metadata").hidden=true;selected=null};
        const setType=value=>{type=value;$("addSearch").setAttribute("aria-pressed",String(type==="search"));$("addUrl").setAttribute("aria-pressed",String(type==="url"));$("addQuery").value="";$("addQuery").placeholder=type==="search"?"곡 제목 및 가수 검색":"https://music.youtube.com/...";putIcon($("addFind"),type==="search"?"search":"arrow");reset()};
        const showMeta=t=>{selected=t;$("metadata").hidden=false;$("metaPreview").replaceChildren();const row=create("div","result-row");row.append(this.thumb(t),this.trackText(t));$("metaPreview").append(row);$("metaTitle").value=t.title;$("metaArtist").value=t.artist;$("metaSource").textContent=t.source_url;$("addError").textContent=""};
        const find=()=>{const query=$("addQuery").value.trim();reset();if(!query){$("results").textContent="검색어 또는 URL을 입력해 주세요.";return}try{if(type==="search"){const results=this.provider.search(query);if(!results.length)$("results").textContent="일치하는 예제 곡이 없습니다.";for(const t of results)$("results").append(this.resultRow(t,"plus",()=>showMeta(t)))}else{const t=this.provider.metadata(query);$("results").textContent="모의 메타데이터 조회 결과";showMeta(t)}}catch(e){$("results").textContent=e.message}};
        $("addSearch").onclick=()=>setType("search");$("addUrl").onclick=()=>setType("url");$("addFind").onclick=find;$("addQuery").oninput=reset;$("addQuery").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();find()}};
        $("addConfirm").onclick=()=>{if(!selected)return;try{const payload={title:$("metaTitle").value,artist:$("metaArtist").value,source_url:selected.source_url};const requestId=this.provider.submit(payload,this.mode);$("modal").close();this.scheduleRequest(requestId)}catch(e){$("addError").textContent=e.message}};
        // 실제 서버 화면도 이 입력 요소를 재사용하므로 Enter 처리를 한 번만 등록한다.
        const titleInput=body.querySelector('#metaTitle');
        const artistInput=body.querySelector('#metaArtist');
        const confirmButton=body.querySelector('#addConfirm');
        const metadata=body.querySelector('#metadata');
        const bindEnter=(input,action)=>{
            let composing=false;
            input.addEventListener('compositionstart',()=>{composing=true});
            input.addEventListener('compositionend',()=>{composing=false});
            input.addEventListener('keydown',event=>{
                // 한글 조합 확정용 Enter와 Safari의 조합 종료 이벤트를 무시한다.
                if(event.key!=='Enter'||composing||event.isComposing||event.keyCode===229)return;
                event.preventDefault();
                // 길게 누른 Enter가 다음 입력란에서 신청으로 이어지지 않도록 한다.
                if(event.repeat||input.disabled||metadata.hidden||!input.isConnected||!$('modal').open)return;
                action();
            });
        };
        bindEnter(titleInput,()=>{if(!artistInput.disabled)artistInput.focus()});
        // 서버 화면에서 교체한 기존 클릭 이벤트를 그대로 호출한다.
        bindEnter(artistInput,()=>{if(!confirmButton.disabled)confirmButton.click()});
    }
}

// 실제 커버만 표시하고 서버의 기본 SVG 또는 깨진 이미지는 기존 테마로 대체한다.
// 이미지가 차지하는 공간을 새로 만들지 않으므로 기존 레이아웃을 유지한다.
class ServerCoverLoader {
    constructor(){this.states=new WeakMap()}
    show(host, track){
        const path=track?.song_id && track.cover_url===`/api/songs/${encodeURIComponent(track.song_id)}/cover`?track.cover_url:null;
        const previous=this.states.get(host);
        // 동일한 곡의 이미지는 상태 조회와 관계없이 그대로 유지한다.
        if(previous?.path===path)return;
        if(previous){clearTimeout(previous.retryTimer);previous.controller?.abort()}
        // STEP 28: 메인 커버는 다음 이미지가 준비될 때까지 이전 이미지를 유지한다.
        // 목록 썸네일과 크로스페이드 임시 레이어는 기존 정책을 유지한다.
        const oldImage=host.querySelector(":scope > .server-cover-image");
        const heldImage=host.id==='cover'&&path?oldImage:null;
        if(!heldImage)oldImage?.remove();
        const state={path,retries:0,retryTimer:null,controller:null,heldImage};
        this.states.set(host,state);
        if(path)this.load(host,state);
    }
    async load(host,state){
        if(this.states.get(host)!==state)return;
        let objectUrl,loaded=false,noCover=false;
        const controller=new AbortController();state.controller=controller;
        const timer=setTimeout(()=>controller.abort(),20000);
        try{
            const response=await fetch(state.path,{signal:controller.signal,credentials:"same-origin",cache:"no-store",
                priority:host.id==='cover'?'auto':'low'});
            if(!response.ok)return;
            const contentType=response.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
            // 서버의 기본 SVG 응답은 실제 커버가 아직 없다는 의미다.
            if(contentType!=="image/jpeg"){noCover=contentType==="image/svg+xml";return}
            const blob=await response.blob();
            if(this.states.get(host)!==state || !host.isConnected)return;
            objectUrl=URL.createObjectURL(blob);
            const image=create("img","server-cover-image");
            image.alt="";image.setAttribute("aria-hidden","true");image.draggable=false;
            Object.assign(image.style,{position:"absolute",inset:"0",width:"100%",height:"100%",objectFit:"cover",pointerEvents:"none",display:"block",borderRadius:"inherit"});
            await new Promise((resolve,reject)=>{image.onload=resolve;image.onerror=reject;image.src=objectUrl});
            // 메인 커버만 디코딩 완료를 확인하고 같은 실행 흐름에서 교체한다.
            if(host.id==='cover'&&typeof image.decode==='function')await image.decode();
            if(this.states.get(host)!==state || !host.isConnected)return;
            const previousImage=host.querySelector(":scope > .server-cover-image");
            if(previousImage)previousImage.replaceWith(image);else host.append(image);
            state.heldImage=null;loaded=true;
        }catch(error){
            // 기본 이미지는 아직 정상 커버를 확보하지 못한 곡에만 유지한다.
        }finally{
            clearTimeout(timer);if(objectUrl)URL.revokeObjectURL(objectUrl);
            if(this.states.get(host)!==state)return;
            state.controller=null;
            // 기본 SVG 또는 한 번의 빠른 재시도까지 실패한 경우에는 이전 곡의 커버를 제거한다.
            // 오래된 응답은 위의 상태 확인에서 제외되므로 새 커버를 제거할 수 없다.
            if(!loaded&&state.heldImage&&(noCover||state.retries>=1)){
                state.heldImage.remove();state.heldImage=null;
            }
            // 음원 등록 이후 늦게 저장되는 커버만 제한적으로 재조회한다.
            // 정상 커버는 반복 조회하지 않으며 제거된 행의 재조회도 중단한다.
            const delays=[3000,6000,12000,24000,30000,30000];
            if(!loaded&&host.isConnected&&state.retries<delays.length){
                // 이전 커버를 유지하는 첫 일시적 실패만 빠르게 재조회한다.
                const delay=state.heldImage&&state.retries===0?350:delays[state.retries];
                state.retries++;
                state.retryTimer=setTimeout(()=>{
                    if(host.isConnected&&this.states.get(host)===state)this.load(host,state);
                },delay);
            }
        }
    }
}

// 수록 및 대기열 변경과 재생 설정만 실제 서버에 연결한다.
// 모의 시간 진행이나 재생 명령을 운영 DB에 연결하지 않는다.
class ChristmasPlayerServerView extends ChristmasPlayerPreview {
    constructor(provider){
        super(provider,{readOnly:true});
        this.covers=new ServerCoverLoader();
        this.pendingSettings=[];this.settingsTimer=null;
        this.analysisJobs=new Map();this.analysisPolls=new Map();
        const historyButton=$('menu').querySelector('[data-panel="history"]');
        if(historyButton){historyButton.dataset.panel='edit';historyButton.replaceChildren();const icon=create('span');putIcon(icon,'edit');historyButton.append(icon,document.createTextNode('곡 정보 수정'));historyButton.onclick=()=>this.openSongEditor();}
        $("modal").addEventListener("close",()=>{$("restoreAllBtn")?.remove();this.panelSignature=null});
        this.connectionLabel("조회 중","실제 데이터 조회 · 음원 미연동");
    }
    displayTrack(){
        const state=this.state();
        // 실제 현재곡이 있으면 서버가 권위자다. 재생 전에는 첫 선택곡의 ID를 유지한다.
        // 대기열 재정렬·셔플·상태 조회는 선택곡을 바꾸지 않는다.
        if(state.current){this.previewSongId=null;return state.current}
        const available=this.queueRows(state).filter(t=>t.audio_available!==false);
        const track=available.find(t=>t.song_id===this.previewSongId)||available[0]||null;
        this.previewSongId=track?.song_id??null;
        return track;
    }
    connectionLabel(connection,environment){
        const rows=$("settingsPanel").querySelectorAll("div > span:last-child");
        if(rows[0])rows[0].textContent=connection;
        if(rows[1])rows[1].textContent=environment;
    }
    async initialize(){
        // 연결 복구는 읽기 요청만 사용한다. 이전 변경의 재전송이나 관리 모드 활성화는 하지 않는다.
        this.provider.subscribe(event=>{
            if(event.stale){
                this.connectionLabel("재연결 대기","마지막 조회 데이터 유지 · 변경 제한");
                this.scheduleStatusRefresh(true);
                this.addFormUpdate?.();
            }
        });
        const wake=()=>this.scheduleStatusRefresh(true,0);
        window.addEventListener('online',wake);
        window.addEventListener('offline',wake);
        document.addEventListener('visibilitychange',()=>{if(!document.hidden)wake()});
        try{
            const state=await this.provider.initialize({activate:true});
            this.mode=state.settings.selected_mode;
            this.activeMode=state.current?.playback_mode || this.mode;
            this.repeat=["none","all","one"].indexOf(state.settings.repeat_mode);
            this.shuffled=state.settings.shuffle_enabled;
            // 개발 08-02: 목록 썸네일보다 먼저 현재곡 또는 첫 선택곡의 음원 준비를 시작한다.
            this.preloadInitialAudio?.(state);
            this.songReview?.update(state);
            this.renderCurrent();this.renderQueue();this.renderMode();
            this.connectionLabel("연결됨",state.current?"서버 현재곡 조회 · 음원 미연동":state.waiting.length?"선택곡 미리보기 · 음원 미연동":"대기곡 없음 · 음원 미연동");
            if(state.unavailable_song_ids.length)this.error(`누락 음원 ${state.unavailable_song_ids.length}곡이 있습니다.`);
            this.scheduleStatusRefresh();
        }catch(error){
            this.statusFailures=1;
            this.connectionLabel("재연결 대기","실제 데이터 조회 실패 · 자동 재조회 중");
            this.error(error.message || "서버 데이터 조회에 실패했습니다.");
            this.scheduleStatusRefresh(true);
        }
    }
    unavailable(){this.error("실제 음원 재생 기능은 후속 단계에서 연결됩니다.")}
    select(){this.unavailable()}
    bind(){
        // 검색, 볼륨 표시, 크로스페이드 설정 표시 및 팝업의 기존 상호작용을 유지한다.
        super.bind();
        for(const id of ["play","cover","next","previous"])$(id).onclick=()=>this.unavailable();
        $("progress").oninput=()=>{this.renderProgress();this.unavailable()};
        document.querySelectorAll("[data-mode]").forEach(button=>button.onclick=()=>{
            if(button.dataset.mode!==this.mode||!this.provider.managed)this.changeSettings({selected_mode:button.dataset.mode});
        });
        $("repeat").onclick=()=>{if(this.mode==="C")this.changeSettings({repeat_mode:(this.repeat+1)%3})};
        $("shuffle").onclick=()=>{if(this.mode==="C")this.changeSettings({shuffle_enabled:!this.shuffled})};
    }
    renderCurrent(){
        const track=this.displayTrack();
        setSongTitle(track?.title || "재생할 곡이 없습니다",track?.song_id??null);
        $("songArtist").textContent=track?.artist || "";
        $("coverArtist").textContent=track?.artist || "Christmas";
        $("coverTitle").textContent=track?.title || "Player";
        $("cover").style.setProperty("--cover-color",track?.color || "#762f3c");
        $("coverTitle").style.fontSize=(track?.title?.length || 0)>22?"2.4cqw":"";
        this.renderProgress();this.renderPlaying();
        const preview=!!track&&!this.state().current;
        $("cover").setAttribute("aria-label",preview?"선택곡 미리보기: "+track.title:track?"현재곡 조회: "+track.title:"재생할 곡 없음");
        $("cover").title=preview?"선택곡 미리보기 (실제 재생 중 아님)":"실제 음원 엔진 미연동";
        this.covers?.show($("cover"),track);
    }
    renderProgress(){
        // 서버의 현재곡은 실제 위치를 아직 수신할 수 없으므로 시간 진행을 만들지 않는다.
        const track=this.displayTrack();
        const max=this.trackDuration(track,track?.playback_mode || this.state().settings?.selected_mode || this.mode);
        $("progress").max=Math.max(max,1);$("progress").value=0;
        $("elapsed").textContent="0:00";$("duration").textContent=formatTime(max);this.paintRange($("progress"));
    }
    thumb(track){
        const host=super.thumb(track);
        if(!track.color)host.style.background="#7c8b7e";
        Object.assign(host.style,{position:"relative",overflow:"hidden"});
        this.covers?.show(host,track);return host;
    }
    queueRows(state=this.state()){
        // 원곡 화면의 순환 목록과 실제 자동 재생 후보는 서로 다른 데이터다.
        if(Array.isArray(state.rotation))return state.rotation;
        const waiting=state.waiting||[],ids=new Set(waiting.map(t=>t.song_id));
        return [...waiting,...(state.unavailable||[]).filter(t=>!ids.has(t.song_id))];
    }
    queueDisplayRows(state){
        const rows=this.queueRows(state),pending=this.pendingQueueOrder;
        // 서버의 실제 대기열과 재생 후보는 변경하지 않고 표시용 순서만 적용한다.
        if(!pending||pending.mode!==state.settings?.selected_mode||pending.current!==playbackIdentity(state.current)||pending.rotation!==Array.isArray(state.rotation))return rows;
        const byId=new Map(rows.map(t=>[t.song_id,t]));
        if(rows.length!==pending.ids.length||byId.size!==rows.length||pending.ids.some(id=>!byId.has(id)))return rows;
        return pending.ids.map(id=>byId.get(id));
    }
    // STEP 23: 목록의 시각 효과만 관리하며 재생 및 서버 요청을 기다리게 하지 않는다.
    cancelQueueTransition(){
        this.queueTransitionCleanup?.();
        this.queueFadeVisual?.cleanup();
    }
    // STEP 23-2: 곡 사이의 실제 크로스페이드 진행률로 목록의 표시만 변경한다.
    updateQueueFade(f,progress){
        if(!f||f.phase!=='fading'||!Number.isFinite(progress))return;
        if(this.queueFadeHandled===f&&!this.queueFadeVisual)return;
        let visual=this.queueFadeVisual;
        if(visual&&visual.fade!==f){visual.cleanup();visual=null}
        if(!visual){
            if(this.gestureBusy||this.queueWriteBusy||document.hidden||window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
            const list=$('tracks'),old=list.firstElementChild,next=old?.nextElementSibling;
            const row=old?.querySelector('.track'),incoming=next?.querySelector('.track');
            // 화면의 바로 다음 행이 실제 전환 대상인 경우만 한 행씩 올린다.
            // 검색/스크롤/재생 이력 이동 등에서 다른 순서를 미리 표시하지 않는다.
            if(row?.dataset.songId!==this.session?.songId||incoming?.dataset.songId!==f.target?.song_id||
                !['playing','current'].includes(row?.dataset.currentState)||typeof old?.animate!=='function')return;
            // 직전 자연 전환 효과가 남아 있다면 기준 좌표를 측정하기 전에 정리한다.
            this.queueTransitionCleanup?.();
            const bounds=list.getBoundingClientRect(),rect=old.getBoundingClientRect(),height=rect.height;
            if(!height||!bounds.width||rect.bottom<=bounds.top||rect.top>=bounds.bottom)return;
            const animations=[];
            const cleanup=()=>{
                if(this.queueFadeVisual?.cleanup!==cleanup)return;
                this.queueFadeVisual=null;
                for(const animation of animations)animation.cancel();
                for(const event of ['pointerdown','keydown','wheel','scroll'])list.removeEventListener(event,cleanup,true);
                window.removeEventListener('resize',cleanup);document.removeEventListener('visibilitychange',cleanup);
            };
            visual={fade:f,animations,cleanup,progress:null};this.queueFadeVisual=visual;
            // 중간에 조작으로 취소하더라도 같은 전환의 목록 효과를 다시 시작하지 않는다.
            this.queueFadeHandled=f;
            try{
                const add=(node,frames)=>{
                    // 시간은 실제 오디오 진행률로만 이동시킨다. 별도의 재생 시계는 사용하지 않는다.
                    const animation=node.animate(frames,{duration:1000,fill:'both',easing:'linear'});
                    animations.push(animation);animation.pause();animation.currentTime=0;
                };
                for(const wrap of list.children){
                    const r=wrap.getBoundingClientRect();
                    if(r.bottom<=bounds.top||r.top>=bounds.bottom+height)continue;
                    const frames=[{transform:'translateY(0px)'},{transform:`translateY(${-height}px)`}];
                    if(wrap===old){frames[0].opacity=1;frames[1].opacity=0}
                    add(wrap,frames);
                }
                add(incoming,[{backgroundColor:'transparent'},{backgroundColor:'#d4bc8718'}]);
                for(const event of ['pointerdown','keydown','wheel','scroll'])list.addEventListener(event,cleanup,true);
                window.addEventListener('resize',cleanup);document.addEventListener('visibilitychange',cleanup);
            }catch(error){cleanup();return}
        }
        const p=Math.max(0,Math.min(1,progress));
        if(visual.progress===p)return;
        for(const animation of visual.animations)animation.currentTime=p*1000;
        visual.progress=p;
    }
    safeQueueFade(f,progress){
        // 목록 렌더링 오류는 오디오 엔진에 전파하지 않는다.
        try{this.updateQueueFade(f,progress)}catch(error){try{this.queueFadeVisual?.cleanup()}catch(_){}}
    }
    captureQueueTransition(list,fromSongId,current,desired){
        if(!fromSongId||!current||current.song_id===fromSongId||document.hidden||
            window.matchMedia('(prefers-reduced-motion: reduce)').matches||typeof list.animate!=='function')return null;
        const old=list.firstElementChild,row=old?.querySelector('.track');
        if(row?.dataset.songId!==fromSongId||!['playing','current'].includes(row.dataset.currentState)||desired.includes(old))return null;
        const bounds=list.getBoundingClientRect(),rect=old.getBoundingClientRect();
        // 스크롤 또는 검색으로 이전 현재곡이 보이지 않으면 강제로 화면을 이동하지 않는다.
        if(rect.bottom<=bounds.top||rect.top>=bounds.bottom||!bounds.width||!bounds.height)return null;
        const positions=new Map();
        for(const wrap of list.children){
            if(wrap===old)continue;
            const id=wrap.querySelector('.track')?.dataset.songId,r=wrap.getBoundingClientRect();
            if(id&&r.bottom>bounds.top&&r.top<bounds.bottom+rect.height)positions.set(id,r.top);
        }
        return {old,bounds,rect,positions};
    }
    animateQueueTransition(list,transition,desired){
        const {old,bounds,rect,positions}=transition,screen=$('screen');
        const animations=[];let overlay=null,fade=null;
        const cleanup=()=>{
            if(this.queueTransitionCleanup!==cleanup)return;
            this.queueTransitionCleanup=null;
            for(const animation of animations)animation.cancel();
            overlay?.remove();
            for(const event of ['pointerdown','keydown','wheel','scroll'])list.removeEventListener(event,cleanup,true);
            window.removeEventListener('resize',cleanup);document.removeEventListener('visibilitychange',cleanup);
        };
        this.queueTransitionCleanup=cleanup;
        try{
            // 기존 현재곡 DOM을 임시 레이어로 옮겨 이미 로드된 커버까지 보존한다.
            const base=screen.getBoundingClientRect();overlay=create('div');overlay.inert=true;overlay.setAttribute('aria-hidden','true');
            Object.assign(overlay.style,{position:'absolute',left:`${bounds.left-base.left}px`,top:`${bounds.top-base.top}px`,
                width:`${list.clientWidth}px`,height:`${list.clientHeight}px`,overflow:'hidden',pointerEvents:'none',zIndex:'2'});
            Object.assign(old.style,{position:'absolute',left:`${rect.left-bounds.left}px`,top:`${rect.top-bounds.top}px`,
                width:`${rect.width}px`,height:`${rect.height}px`,pointerEvents:'none'});
            overlay.append(old);screen.append(overlay);
            fade=old.animate([{opacity:1},{opacity:0}],{duration:180,easing:'ease-out',fill:'forwards'});
            animations.push(fade);fade.finished.then(()=>overlay?.remove(),()=>{});
            // 기존 곡 ID의 실제 좌표 차이만큼 이동한다. 신규 행은 이전 행 높이만큼만 보정한다.
            for(const wrap of desired){
                const id=wrap.querySelector('.track')?.dataset.songId;if(!id)continue;
                const r=wrap.getBoundingClientRect();if(r.bottom<=bounds.top||r.top>=bounds.bottom)continue;
                const delta=positions.has(id)?positions.get(id)-r.top:rect.height;
                if(Math.abs(delta)<.5)continue;
                // 화면 밖에서 크게 이동하는 행은 한 행 높이로 제한한다.
                const dy=Math.max(-rect.height,Math.min(rect.height,delta));
                animations.push(wrap.animate([{transform:`translateY(${dy}px)`},{transform:'translateY(0px)'}],
                    {duration:250,delay:100,easing:'cubic-bezier(.2,.7,.2,1)',fill:'backwards'}));
            }
            // 조작 전에 시각 효과를 정리하여 드래그 좌표와 클릭 영역을 실제 DOM에 일치시킨다.
            for(const event of ['pointerdown','keydown','wheel','scroll'])list.addEventListener(event,cleanup,true);
            window.addEventListener('resize',cleanup);document.addEventListener('visibilitychange',cleanup);
            Promise.allSettled(animations.map(a=>a.finished)).then(cleanup);
        }catch(error){cleanup();/* 시각 효과 실패가 재생에 영향을 주지 않도록 한다. */}
    }
    renderQueue(){
        // 제스처 중인 DOM을 상태 갱신으로 이동하거나 제거하지 않는다.
        if(this.gestureBusy)return;
        const list=$("tracks"),scroll=list.scrollTop,key=$("filter").value.trim().toLowerCase();
        const state=this.state(),matches=t=>matchesTrack(t,key);
        const current=state.current,preview=!current?this.displayTrack():null;
        // 현재곡은 대기곡과 구분해 한 번만 표시한다. 미리보기는 기존 대기 행을 강조한다.
        const waiting=this.queueDisplayRows(state).filter(t=>t.song_id!==current?.song_id&&matches(t));
        const rows=[...(current&&matches(current)?[current]:[]),...waiting],desired=[];
        const existing=new Map([...list.children].filter(node=>node.serverRowKey!==undefined).map(node=>[node.serverRowKey,node]));
        for(const t of rows){
            // 동일한 행은 이미지와 이벤트를 포함한 DOM 자체를 보존한다.
            const isCurrent=t===current;
            const rowKey=JSON.stringify([isCurrent,Array.isArray(state.rotation),t.audio_available,t.playback_id,t.playlist_item_id,t.created_at,t.song_id,t.title,t.artist,t.color,t.cover_url]);
            let wrap=existing.get(rowKey);
            if(!wrap){
                wrap=create("div","track-wrap");wrap.serverRowKey=rowKey;
                const back=create("div","track-back");back.setAttribute("aria-hidden","true");
                const row=create("div","track");if(!isCurrent&&(Array.isArray(state.rotation)||t.playback_id!=null))row.dataset.playbackId=t.playback_id??t.song_id;row.dataset.songId=t.song_id;
                const select=create("button","track-select");select.type="button";select.setAttribute("aria-label",t.title+" 재생");select.append(this.thumb(t),this.trackText(t),this.duration(t));
                const grip=create("button","grip");grip.type="button";grip.setAttribute("aria-label",t.title+" 순서 이동");putIcon(grip,"grip");row.append(select,grip);wrap.append(back,row);
                if(isCurrent){
                    // 현재곡은 순서 이동만 제한하고 수록되어 있으면 일반곡과 같은 스와이프를 허용한다.
                    grip.disabled=true;grip.tabIndex=-1;grip.style.visibility="hidden";
                    if(t.playlist_item_id!=null)this.bindSwipe(t,wrap,row,back,select,true);
                    else select.onclick=()=>this.select(t);
                }else{
                    this.bindSwipe(t,wrap,row,back,select);if(!row.hasAttribute('data-playback-id')){grip.disabled=true;grip.tabIndex=-1}else this.bindDrag(t,row,grip,list);
                    if(t.audio_available===false){const label=create('span','',' · 누락 음원');label.style.color='#d4bc87';row.querySelector('.track-artist').append(label);}
                }
            }
            // 모드 변경은 길이 표시만 갱신하며 커버 DOM을 재생성하지 않는다.
            wrap.querySelector('.duration').textContent=formatTime(this.trackDuration(t,t.playback_mode||state.settings?.selected_mode||this.mode));
            if(isCurrent&&t.audio_available===false&&!wrap.querySelector('.missing-current-label')){const label=create('span','missing-current-label',' · 누락 음원');label.style.color='#d4bc87';wrap.querySelector('.track-artist').append(label)}
            this.markCurrentRow(wrap,t,isCurrent?(this.playing?"playing":"current"):t.song_id===preview?.song_id?"preview":"");
            desired.push(wrap);
        }
        if(!rows.length)desired.push(create("div","empty",key?"검색 결과가 없습니다.":"다음 트랙이 없습니다."));
        const changed=list.children.length!==desired.length||desired.some((node,i)=>list.children[i]!==node);
        if(changed)this.cancelQueueTransition();
        let transition=null;
        if(changed&&this.queueTransitionFrom){
            try{transition=this.captureQueueTransition(list,this.queueTransitionFrom,current,desired)}catch(error){/* 기존 즉시 갱신 유지 */}
        }
        const keep=new Set(desired);
        for(const node of [...list.children])if(!keep.has(node))node.remove();
        for(let i=0;i<desired.length;i++)if(list.children[i]!==desired[i])list.insertBefore(desired[i],list.children[i]||null);
        list.scrollTop=scroll;
        if(transition)this.animateQueueTransition(list,transition,desired);
    }
    markCurrentRow(wrap,track,status){
        const row=wrap.querySelector('.track'),select=row.querySelector('.track-select'),thumb=row.querySelector('.thumb');
        if((row.dataset.currentState||'')===status)return;
        row.dataset.currentState=status;
        row.style.backgroundColor=status?'#d4bc8718':'';
        thumb.querySelector('.current-track-marker')?.remove();
        row.querySelector('.current-track-label')?.remove();
        select.removeAttribute('aria-current');select.title='';
        select.setAttribute('aria-label',track.title+' 재생');
        if(!status)return;
        const label=status==='preview'?'재생 대기':status==='playing'?'재생 중':'현재곡';
        if(status!=='preview')select.setAttribute('aria-current','true');
        select.title=label+': '+track.title;select.setAttribute('aria-label',select.title);
        // 썸네일을 다시 요청하지 않고 그 위에 상태 아이콘만 표시한다.
        const marker=create('span','current-track-marker');marker.setAttribute('aria-hidden','true');
        Object.assign(marker.style,{position:'absolute',inset:'0',zIndex:'1',background:'#10251fcc',display:'grid',placeItems:'center',color:'#f0e0bd',pointerEvents:'none'});
        putIcon(marker,status==='playing'?'volume':'play');thumb.append(marker);
        const text=create('span','current-track-label',' · '+label);
        Object.assign(text.style,{color:'#d4bc87',whiteSpace:'nowrap'});
        row.querySelector('.track-artist').append(text);
    }
    duration(track,mode=track.playback_mode || this.mode){return super.duration(track,mode)}
    canQueueWrite(){
        return this.provider.initialized&&!this.provider.stale&&!this.provider.busy&&!this.queueWriteBusy&&
            !this.gestureBusy&&!this.addWriteBusy&&!this.panelWriteBusy&&!this.panelRefreshBusy&&
            !this.queueUncertain&&!this.addUncertain&&!this.panelUncertain&&!this.pendingSettings?.length;
    }
    async queueWrite(action,{optimisticOrder=null}={}){
        if(!this.canQueueWrite()){
            this.error('다른 요청을 처리 중이거나 최신 상태를 확인할 수 없습니다. 다시 확인해 주세요.');
            this.renderQueue();return;
        }
        this.queueWriteBusy=true;
        try{
            // 드래그 종료와 같은 실행 흐름에서 먼저 화면을 갱신한다.
            if(optimisticOrder){this.pendingQueueOrder=optimisticOrder;this.renderQueue()}
            const result=await action();
            this.pendingQueueOrder=null;
            this.applyServerState(result.state);
            this.statusFailures=0;this.scheduleStatusRefresh();
        }catch(error){
            // 실패 또는 충돌 시 예정 순서를 버리고 조회 가능한 서버 상태로 복구한다.
            this.pendingQueueOrder=null;
            if(error.committed||error.outcomeUnknown){
                // 변경 결과 미확정 시 다른 변경까지 차단하고 자동 재전송하지 않는다.
                this.queueUncertain=true;this.addUncertain=true;this.panelUncertain=true;
                this.statusFailures=0;this.scheduleStatusRefresh(true);
            }
            if(!this.provider.stale&&this.provider.initialized)this.applyServerState(this.provider.state());
            this.error(error.message||'대기열 변경에 실패했습니다.');
        }finally{
            this.pendingQueueOrder=null;this.queueWriteBusy=false;
            this.renderQueue();this.renderMode();this.addFormUpdate?.();
            if($('modal').open&&this.panel!=='add')this.renderPanel();
        }
    }
    // 설정은 즉시 화면에 반영하되, 각 사용자 조작은 최신 revision으로 순서대로 저장한다.
    // 모드 전환과 셔플에는 순서 의존성이 있으므로 중간 조작을 임의로 합치거나 버리지 않는다.
    showPendingSettings(state=this.state()){
        const desired={...state.settings};
        for(const patch of this.pendingSettings||[])Object.assign(desired,patch);
        this.mode=desired.selected_mode;this.repeat=['none','all','one'].indexOf(desired.repeat_mode);
        this.shuffled=desired.shuffle_enabled;
        $('screen').dataset.settingsPending=String(!!this.pendingSettings?.length);
        this.renderMode();
    }
    changeSettings(patch){
        if(!this.provider.initialized||this.queueUncertain||this.addUncertain||this.panelUncertain||
            (this.provider.stale&&!this.provider.busy)){
            this.error('최신 서버 상태를 확인할 수 없습니다. 다시 확인해 주세요.');return;
        }
        if(typeof patch.repeat_mode==='number')patch={...patch,repeat_mode:['none','all','one'][patch.repeat_mode]};
        this.pendingSettings.push(patch);this.showPendingSettings();this.addFormUpdate?.();
        this.flushSettings();
    }
    async flushSettings(){
        if(this.settingsFlushing||!this.pendingSettings?.length)return;
        clearTimeout(this.settingsTimer);
        if(this.provider.busy||this.queueWriteBusy||this.gestureBusy||this.addWriteBusy||this.panelWriteBusy||this.panelRefreshBusy){
            this.settingsTimer=setTimeout(()=>this.flushSettings(),30);return;
        }
        if(this.provider.stale||this.queueUncertain||this.addUncertain||this.panelUncertain){
            this.pendingSettings.length=0;this.showPendingSettings();this.addFormUpdate?.();
            this.error('최신 상태를 확인할 수 없어 대기 중인 설정을 취소했습니다.');return;
        }
        this.settingsFlushing=true;this.queueWriteBusy=true;
        try{
            while(this.pendingSettings.length){
                const result=await this.provider.settings(this.pendingSettings[0],this.provider.context(false));
                this.pendingSettings.shift();this.applyServerState(result.state);
            }
            this.statusFailures=0;this.scheduleStatusRefresh();
        }catch(error){
            // 실제 충돌 또는 결과 불명확 시 자동 재전송하지 않고 최신 확인 상태로 복귀한다.
            this.pendingSettings.length=0;
            if(error.committed||error.outcomeUnknown){
                this.queueUncertain=true;this.addUncertain=true;this.panelUncertain=true;
                this.statusFailures=0;this.scheduleStatusRefresh(true);
            }
            if(!this.provider.stale&&this.provider.initialized)this.applyServerState(this.provider.state());
            this.error(error.message||'재생 설정 저장에 실패했습니다.');
        }finally{
            this.settingsFlushing=false;this.queueWriteBusy=false;this.showPendingSettings();this.addFormUpdate?.();
            if($('modal').open&&this.panel!=='add')this.renderPanel();
        }
    }
    // STEP 21-1: 순서 이동만 저장 중 추가 조작을 허용한다. 다른 쓰기 잠금은 유지한다.
    canQueueMove(){
        if(!this.queueMoveActive)return this.canQueueWrite();
        return this.provider.initialized&&!this.provider.stale&&!this.gestureBusy&&
            !this.audioTransition&&!this.addWriteBusy&&!this.panelWriteBusy&&!this.panelRefreshBusy&&
            !this.queueUncertain&&!this.addUncertain&&!this.panelUncertain&&!this.pendingSettings?.length;
    }
    queueMoveSignature(state,rows=this.queueRows(state)){
        return JSON.stringify([state.settings?.selected_mode,playbackIdentity(state.current),Array.isArray(state.rotation),
            rows.map(t=>[t.song_id,t.playback_id??null,t.created_at??null,t.playlist_item_id??null,t.audio_available??null])]);
    }
    moveTrack(track,target){
        if(!this.canQueueMove()){this.renderQueue();return false}
        const state=this.state(),rows=this.queueDisplayRows(state),rotation=Array.isArray(state.rotation);
        const from=rows.findIndex(t=>t.song_id===track.song_id),to=rows.findIndex(t=>t.song_id===target.song_id);
        if(from<0||to<0||from===to||track.song_id===state.current?.song_id||target.song_id===state.current?.song_id||
            (!rotation&&(rows[from].playback_id==null||rows[to].playback_id==null))){this.renderQueue();return false}
        const before=this.queueMoveSignature(state,rows),next=[...rows];
        next.splice(to,0,next.splice(from,1)[0]);
        // 사용자가 본 순서를 기준으로 모든 이동을 보존하며, 서버 전송은 한 건씩 실행한다.
        (this.queueMoves??=[]).push({from:track.song_id,to:target.song_id,before,after:this.queueMoveSignature(state,next)});
        this.pendingQueueOrder={ids:next.map(t=>t.song_id),mode:state.settings?.selected_mode,current:playbackIdentity(state.current),rotation};
        this.renderQueue();
        if(!this.queueMoveActive)this.flushQueueMoves();
        return true;
    }
    async flushQueueMoves(){
        if(this.queueMoveActive||!this.queueMoves?.length)return;
        this.queueMoveActive=true;this.queueWriteBusy=true;
        try{
            while(this.queueMoves.length){
                const move=this.queueMoves[0];
                let state=this.state();
                if(this.provider.stale||this.queueMoveSignature(state)!==move.before)throw new Error('서버 목록이 변경되어 대기 중인 순서 이동을 취소했습니다.');
                // 첫 명시적 이동의 기존 관리 모드 활성화 정책을 유지한다.
                if(!this.provider.managed){
                    const before=state.waiting;
                    const result=await this.provider.settings({},this.provider.context(false));
                    state=result.state;
                    const after=state.waiting;
                    const sameQueue=before.length===after.length&&before.every((row,i)=>row.playback_id===after[i].playback_id&&row.created_at===after[i].created_at);
                    if(!sameQueue||this.queueMoveSignature(state)!==move.before)throw new Error('재생 관리 활성화로 대기 순서가 변경되었습니다. 새 목록에서 다시 이동해 주세요.');
                }
                const rows=this.queueRows(state),track=rows.find(t=>t.song_id===move.from),target=rows.find(t=>t.song_id===move.to);
                if(!track||!target)throw new Error('이동할 곡이 변경되었습니다.');
                // 이전 요청 완료 후의 최신 식별자와 상태 번호로 다음 이동을 저장한다.
                const result=await this.provider.move(track,target,this.provider.context());
                if(this.queueMoveSignature(result.state)!==move.after||
                    (Number.isSafeInteger(result.response?.state_revision)&&result.response.state_revision!==result.state.state_revision)){
                    throw new Error('서버 순서가 예상과 달라 남은 이동을 취소했습니다. 최신 목록을 확인해 주세요.');
                }
                this.queueMoves.shift();
                // 중간 응답에서는 마지막 사용자 조작 결과를 계속 표시한다.
                if(!this.queueMoves.length)this.pendingQueueOrder=null;
                this.applyServerState(result.state);
            }
            this.statusFailures=0;this.scheduleStatusRefresh();
        }catch(error){
            // 실패한 요청과 아직 전송하지 않은 요청은 자동 재전송하지 않는다.
            this.queueMoves.length=0;this.pendingQueueOrder=null;
            this.queueMoveFailureEpoch=(this.queueMoveFailureEpoch||0)+1;
            if(error.committed||error.outcomeUnknown){
                this.queueUncertain=true;this.addUncertain=true;this.panelUncertain=true;
                this.statusFailures=0;this.scheduleStatusRefresh(true);
            }
            if(!this.provider.stale&&this.provider.initialized)this.applyServerState(this.provider.state());
            this.error(error.message||'순서 변경에 실패했습니다. 대기 중인 이동을 취소했습니다.');
        }finally{
            this.pendingQueueOrder=null;this.queueMoveActive=false;this.queueWriteBusy=false;
            this.renderQueue();this.renderMode();this.addFormUpdate?.();
            if($('modal').open&&this.panel!=='add')this.renderPanel();
        }
    }
    bindSwipe(track,wrap,row,back,select,isCurrent=false){
        let start=null,dx=0,axis=null,suppressUntil=0;
        select.onclick=()=>{if(performance.now()>=suppressUntil&&!this.gestureBusy&&!this.queueWriteBusy){if(track.audio_available===false)this.openSongEditor(track.song_id);else this.select(track)}};
        const reset=()=>{row.style.transition='transform .2s ease';row.style.transform='translateX(0)';row.classList.remove('swiping');back.style.opacity=0};
        row.addEventListener('pointerdown',e=>{
            if(e.target.closest('.grip')||e.button!==0||!this.canQueueWrite())return;
            start={x:e.clientX,y:e.clientY,id:e.pointerId};dx=0;axis=null;row.style.transition='none';this.gestureBusy=true;
        });
        row.addEventListener('pointermove',e=>{
            if(!start||e.pointerId!==start.id)return;
            const x=e.clientX-start.x,y=e.clientY-start.y;
            if(axis===null&&Math.max(Math.abs(x),Math.abs(y))>8){axis=Math.abs(x)>Math.abs(y)*1.4?'x':'y';suppressUntil=performance.now()+700;if(axis==='x')row.setPointerCapture(e.pointerId)}
            if(axis==='x'){dx=x;row.classList.add('swiping');back.style.opacity=1;row.style.transform=`translateX(${dx}px)`}
        });
        const finish=async(e,cancel)=>{
            if(!start||e.pointerId!==start.id)return;
            start=null;this.gestureBusy=false;if(axis!==null)suppressUntil=performance.now()+500;
            if(!cancel&&axis==='x'&&Math.abs(dx)>=Math.max(48,wrap.clientWidth*.28)){
                row.style.transition='transform .2s ease';row.style.transform=`translateX(${Math.sign(dx)*wrap.clientWidth}px)`;
                // 성공 응답 전에는 수록 항목을 임의로 삭제하지 않는다. 실패하면 원위치한다.
                if(isCurrent)await this.removeCurrentTrack(track);
                else await this.queueWrite(()=>this.provider.remove(track.playlist_item_id,track.song_id));
                reset();
            }else{reset();this.renderQueue()}
        };
        row.addEventListener('pointerup',e=>finish(e,false));row.addEventListener('pointercancel',e=>finish(e,true));
        row.addEventListener('lostpointercapture',e=>finish(e,true));row.addEventListener('pointerleave',e=>{if(axis!=='x')finish(e,true)});
    }
    bindDrag(track,row,grip,list){
        grip.addEventListener('pointerdown',e=>{
            if(e.button!==0||!this.canQueueMove())return;
            e.preventDefault();e.stopPropagation();
            const state=this.state(),signature=this.queueMoveSignature(state,this.queueDisplayRows(state));
            const epoch=this.queueMoveFailureEpoch||0;this.gestureBusy=true;
            floatQueueDrag(e,row,grip,list,target=>{
                this.gestureBusy=false;
                const latest=this.state(),rows=this.queueDisplayRows(latest);
                // 드래그 도중 앞선 저장이 실패하거나 서버 목록이 바뀌면 오래된 조작은 폐기한다.
                if(epoch!==(this.queueMoveFailureEpoch||0)||signature!==this.queueMoveSignature(latest,rows)){this.renderQueue();return}
                const to=target&&rows.find(t=>t.song_id===target.dataset.songId);
                if(to)this.moveTrack(track,to);else this.renderQueue();
            });
        });
        grip.addEventListener('keydown',e=>{
            if(!['ArrowUp','ArrowDown'].includes(e.key))return;e.preventDefault();if(!this.canQueueMove())return;
            const state=this.state(),waiting=this.queueDisplayRows(state).filter(t=>Array.isArray(state.rotation)||t.playback_id!=null),index=waiting.findIndex(t=>t.song_id===track.song_id);
            const target=index>=0?waiting[index+(e.key==='ArrowUp'?-1:1)]:null;
            if(target&&this.moveTrack(track,target))$('tracks').querySelector(`[data-song-id="${track.song_id}"] .grip`)?.focus();
        });
    }
    // 검색 및 신청은 재생 제어와 독립적으로 실행한다. 기존 모의 UI의 마크업만 재사용한다.
    openAdd(body){
        super.openAdd(body);
        const el=id=>body.querySelector('#'+id);
        const search=el('addSearch'),url=el('addUrl'),query=el('addQuery'),find=el('addFind'),results=el('results');
        const meta=el('metadata'),preview=el('metaPreview'),title=el('metaTitle'),artist=el('metaArtist'),source=el('metaSource');
        const message=el('addError'),confirm=el('addConfirm'),note=body.querySelector('.note');
        // 프로토타입에서는 외부 검색만 비활성화한다. 기존 검색 코드는 보존한다.
        const externalSearchEnabled=false;
        let type=externalSearchEnabled?'search':'url',selected=null,generation=0;
        const live=()=>results.isConnected && $('modal').open && this.panel==='add';
        const updateNote=()=>{note.textContent=type==='url'
            ?'URL에서 가져온 곡명과 가수명을 확인하고 필요하면 수정해 주세요. 이용 권한과 원본 서비스 이용 조건을 확인한 뒤 곡 추가를 눌러 주세요.'
            :'YouTube 검색 결과의 곡명과 가수명은 추정값입니다. 이용 권한과 원본 서비스 이용 조건을 확인한 뒤 곡 추가를 눌러 주세요.'};
        updateNote();
        const controls=()=>{
            const writing=!!(this.addWriteBusy||this.panelWriteBusy||this.queueWriteBusy||this.pendingSettings?.length);
            find.disabled=!!this.addLookupBusy||writing;
            search.disabled=!externalSearchEnabled||writing;
            url.disabled=query.disabled=title.disabled=artist.disabled=writing;
            confirm.disabled=writing||!!this.addLookupBusy||!selected||!!this.addUncertain||!this.provider.initialized||this.provider.stale;
            confirm.textContent=writing?'신청 중…':'곡 추가';
            if(this.addUncertain)note.textContent='이전 신청 결과를 확정하지 못했습니다. 신청 현황과 수록곡을 확인한 후 페이지를 새로고침해 주세요. 같은 요청을 즉시 재전송하지 마세요.';
        };
        this.addFormUpdate=controls;
        const reset=()=>{generation++;selected=null;results.replaceChildren();meta.hidden=true;message.textContent='';controls()};
        const setType=value=>{
            if(value==='search'&&!externalSearchEnabled)return;
            type=value;search.setAttribute('aria-pressed',String(type==='search'));url.setAttribute('aria-pressed',String(type==='url'));
            query.value='';query.placeholder=type==='search'?'곡 제목 및 가수 검색':'https://music.youtube.com/...';
            putIcon(find,type==='search'?'search':'arrow');updateNote();reset();
        };
        const validTrack=t=>t&&typeof t.title==='string'&&typeof t.artist==='string'&&typeof t.source_url==='string'&&/^[A-Za-z0-9_-]{11}$/.test(t.video_id);
        const showMeta=t=>{
            if(!live()||this.addWriteBusy)return;
            selected=t;meta.hidden=false;preview.replaceChildren();const row=create('div','result-row');
            row.append(this.lookupThumb(t),this.trackText(t));preview.append(row);
            title.value=t.title;artist.value=t.artist;source.textContent=t.source_url;message.textContent='';
            if(t.metadata_status==='incomplete')message.textContent='일부 정보가 누락되어 있습니다. 곡명을 확인해 주세요.';
            controls();
        };
        const findMusic=async()=>{
            if(this.addLookupBusy||this.addWriteBusy||(!externalSearchEnabled&&type==='search'))return;
            const value=query.value.trim(),kind=type;reset();const ticket=generation;
            if(!value){results.textContent='검색어 또는 URL을 입력해 주세요.';return}
            if(kind==='search'&&value.length>200){results.textContent='검색어는 최대 200자까지 입력할 수 있습니다.';return}
            if(!this.provider.initialized){results.textContent='서버 초기 조회가 완료되지 않았습니다. 새로고침해 주세요.';return}
            this.addLookupBusy=true;controls();results.textContent=kind==='url'?'URL 정보 조회 중…':'조회 중…';
            try{
                const data=kind==='search'?await this.provider.search(value):await this.provider.metadata(value);
                // 탭 전환, 입력 변경, 모달 종료 뒤에 도착한 응답은 폐기한다.
                if(!live()||ticket!==generation)return;
                results.replaceChildren();
                if(kind==='search'){
                    const rows=data.filter(validTrack);
                    if(!rows.length){results.textContent=data.length?'검색 응답에 유효한 곡 정보가 없습니다.':'검색 결과가 없습니다.';return}
                    for(const t of rows){
                        const row=create('button','result-row');row.type='button';
                        const plus=create('span');putIcon(plus,'plus');row.append(this.lookupThumb(t),this.trackText(t),plus);
                        row.onclick=()=>showMeta(t);results.append(row);
                    }
                }else{
                    if(!validTrack(data))throw new Error('메타데이터 응답 형식이 올바르지 않습니다.');
                    results.textContent='URL 메타데이터 조회 결과';showMeta(data);
                }
            }catch(error){if(live()&&ticket===generation)results.textContent=this.musicError(error,kind)}
            finally{this.addLookupBusy=false;this.addFormUpdate?.()}
        };
        search.onclick=()=>setType('search');url.onclick=()=>setType('url');find.onclick=findMusic;
        query.oninput=reset;query.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();findMusic()}};
        confirm.onclick=async()=>{
            if(!live()||!selected||this.addWriteBusy||this.panelWriteBusy||this.queueWriteBusy||this.pendingSettings?.length||this.gestureBusy||this.addUncertain)return;
            const payload={title:title.value.trim(),artist:artist.value.trim(),source_url:selected.source_url};
            if(!payload.title||payload.title.length>200||payload.artist.length>200){message.textContent='곡명은 필수이며 곡명과 가수명은 각각 최대 200자입니다.';return}
            if(this.provider.stale){message.textContent='서버 상태를 다시 조회하고 있습니다. 연결 복구 후 시도해 주세요.';return}
            if(this.provider.busy){message.textContent='서버 상태 조회 중입니다. 잠시 후 다시 눌러 주세요.';return}
            this.addWriteBusy=true;controls();message.textContent='';
            try{
                const result=await this.provider.submit(payload,{rightsConfirmed:true});
                this.applyServerState(result.state);
                if(live())$('modal').close();
                this.statusFailures=0;this.scheduleStatusRefresh();
            }catch(error){
                if(!this.provider.stale&&this.provider.initialized)this.applyServerState(this.provider.state());
                if(error.committed||error.outcomeUnknown){
                    // 성공 여부가 불명확하거나 성공 후 재조회만 실패한 경우 자동 재신청하지 않는다.
                    this.addUncertain=true;this.statusFailures=0;this.scheduleStatusRefresh(true);
                }
                const text=this.musicError(error,'submit');
                if(live())message.textContent=text;else this.error(text);
            }finally{this.addWriteBusy=false;this.addFormUpdate?.();if($('modal').open&&this.panel!=='add')this.renderPanel()}
        };
        if(!externalSearchEnabled){
            search.title='외부 곡 검색은 추후 제공 예정입니다.';
            search.style.opacity='0.45';
            search.style.cursor='not-allowed';
        }
        setType(type);
    }
    lookupThumb(track){
        const host=super.thumb({...track,color:'#7c8b7e'});
        Object.assign(host.style,{position:'relative',overflow:'hidden'});
        // 서버가 제공한 YouTube 썸네일만 사용하며 실패 시 기존 눈송이를 유지한다.
        try{
            const url=new URL(track.thumbnail_url);
            // 기존 검색 이미지와 새 URL 조회의 허용 호스트만 표시한다.
            const allowed=['i.ytimg.com','i1.ytimg.com','i2.ytimg.com','i3.ytimg.com','i4.ytimg.com','i9.ytimg.com','img.youtube.com'].includes(url.hostname)
                ||url.hostname.endsWith('.googleusercontent.com')||url.hostname.endsWith('.ggpht.com');
            if(url.protocol!=='https:'||!allowed||url.username||url.password||url.port)return host;
            const image=create('img','lookup-cover-image');image.alt='';image.draggable=false;image.referrerPolicy='no-referrer';
            Object.assign(image.style,{position:'absolute',inset:'0',width:'100%',height:'100%',objectFit:'cover',pointerEvents:'none',borderRadius:'inherit'});
            image.onload=()=>{if(host.isConnected)host.append(image)};image.onerror=()=>image.remove();image.src=url.href;
        }catch(error){/* 이미지 URL이 없거나 유효하지 않으면 기존 표시를 유지한다. */}
        return host;
    }
    musicError(error,kind){
        if(error.committed||error.outcomeUnknown)return error.message;
        // URL 조회는 공식 검색 API와 공급자 및 실패 원인이 다르다.
        const hints=kind==='url'?{
            400:'지원하는 개별 영상 URL인지 확인해 주세요.',
            404:'해당 영상을 조회할 수 없습니다.',
            422:'URL 입력 형식을 확인해 주세요.',
            502:'영상 정보 추출에 실패했습니다.',
            503:'서버의 yt-dlp 설치 및 실행 환경을 확인해 주세요.',
            504:'서버의 URL 조회 제한 시간이 초과되었습니다.'
        }:kind==='search'?{429:'외부 음악 조회 호출 한도를 초과했습니다.',503:'음악 조회 서비스를 사용할 수 없습니다. 서버의 API 키 및 설정을 확인해 주세요.',504:'외부 음악 조회 응답 시간이 초과되었습니다.'}:{};
        const detail=error.message||'서버 요청에 실패했습니다.';
        return (hints[error.status]?hints[error.status]+' ':'')+detail;
    }
    applyServerState(state){
        this.songReview?.update(state);
        this.activeMode=state.current?.playback_mode||state.settings.selected_mode;
        this.showPendingSettings(state);
        this.renderCurrent();this.renderQueue();
        this.connectionLabel('연결됨',state.current?'서버 현재곡 조회 · 음원 미연동':state.waiting.length?'선택곡 미리보기 · 음원 미연동':'대기곡 없음 · 음원 미연동');
        this.addFormUpdate?.();
        if(this.panelReadError){this.panelMessage='';this.panelReadError=false}
        // 신청 입력 중에는 모달을 다시 그리지 않는다.
        if($('modal').open&&['requests','archive','edit'].includes(this.panel))this.renderPanel();
    }
    scheduleStatusRefresh(force=false,delay=null){
        clearTimeout(this.statusTimer);
        const active=this.state().requests.some(r=>['queued','downloading','fingerprinting','analyzing'].includes(r.processing_state));
        // 처리 중에는 기존 3초, 유휴 상태에서는 30초마다 연결을 확인한다.
        // 실패 횟수에 따라 재조회 간격을 늘리되 30초를 넘지 않는다.
        const failures=this.statusFailures||0;
        const interval=failures?Math.min(30000,3000*2**Math.min(failures-1,4)):(force||active||this.provider.stale?3000:30000);
        this.statusTimer=setTimeout(async()=>{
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
            }finally{
                // 조회가 복구되더라도 미확정 변경 플래그는 해제하지 않는다.
                this.scheduleStatusRefresh();
            }
        },delay??interval);
    }
    openPanel(name){
        // 팝업 재진입 시 실제 서버의 최신 목록을 확인한다.
        this.panelMessage='';this.panelReadError=false;this.panelSignature=null;
        if(name==='edit'&&!$('modal').open)this.editorFormId=null;
        super.openPanel(name);
        if(name!=='add'&&typeof this.provider.refresh==='function')this.refreshPanel();
    }
    async refreshPanel(){
        if(this.panelRefreshBusy||this.panelWriteBusy||this.addWriteBusy||this.queueWriteBusy||this.pendingSettings?.length||this.gestureBusy||this.provider.busy)return;
        this.panelRefreshBusy=true;
        if($('modal').open&&this.panel!=='add')this.renderPanel();
        try{
            this.applyServerState(await this.provider.refresh());
            this.statusFailures=0;this.scheduleStatusRefresh();
        }catch(error){
            this.panelMessage=error.message||'최신 목록 조회에 실패했습니다.';this.panelReadError=true;
            this.scheduleStatusRefresh(true);
        }finally{
            this.panelRefreshBusy=false;
            if($('modal').open&&this.panel!=='add')this.renderPanel();
        }
    }
    async panelWrite(action, target){
        if(this.panelWriteBusy||this.panelRefreshBusy||this.addWriteBusy||this.queueWriteBusy||this.pendingSettings?.length||this.gestureBusy||this.panelUncertain||this.addUncertain)return;
        if(!this.provider.initialized||this.provider.stale){this.panelMessage='서버 상태를 다시 조회하고 있습니다. 연결 복구 후 시도해 주세요.';this.renderPanel();return}
        if(this.provider.busy){this.panelMessage='서버 상태 조회 중입니다. 잠시 후 다시 눌러 주세요.';this.renderPanel();return}
        this.panelWriteBusy=true;this.panelMessage='';this.renderPanel();
        try{
            const result=action==='restore'?await this.provider.restore(target):action==='all'?await this.provider.restoreAll():await this.provider.retry(target,{rightsConfirmed:true});
            this.panelMessage=action==='all'?`보관곡 ${result.response.restored_count}곡을 추가했습니다.`:action==='restore'?'보관곡을 추가했습니다.':'신청을 다시 접수했습니다.';
            this.applyServerState(result.state);
            this.statusFailures=0;this.scheduleStatusRefresh();
        }catch(error){
            if(error.committed||error.outcomeUnknown){
                // 성공 응답 유실 시 동일 변경을 자동으로 재전송하지 않는다.
                this.panelUncertain=true;this.addUncertain=true;
                this.statusFailures=0;this.scheduleStatusRefresh(true);
            }
            this.panelMessage=error.message||'서버 변경에 실패했습니다.';
            if(!this.provider.stale&&this.provider.initialized)this.applyServerState(this.provider.state());
            if(!$('modal').open||this.panel==='add')this.error(this.panelMessage);
        }finally{
            this.panelWriteBusy=false;
            if($('modal').open&&this.panel!=='add')this.renderPanel();
            this.addFormUpdate?.();
        }
    }
    // 곡 정보 수정과 파일 진단은 기존 모달을 재사용한다. 입력 중 폴링으로 폼을 재생성하지 않는다.
    openSongEditor(songId=null){this.editSongId=songId;this.editorFormId=null;this.openPanel('edit')}
    renderSongEditor(body){
        const state=this.state(),tracks=state.registered||[...(state.members||[]),...(state.archive||[]),...(state.unavailableArchive||[])];
        const track=tracks.find(t=>t.song_id===this.editSongId);
        if(!track){
            this.editorFormId=null;this.renderSongEditorList(body,tracks);return;
        }
        if(this.editorFormId===track.song_id&&body.querySelector('#editTitle')){this.updateEditorJob(track.song_id);return}
        this.editorFormId=track.song_id;body.replaceChildren();
        const back=create('button','retry','목록');back.type='button';back.onclick=()=>this.openSongEditor();body.append(back);
        const form=create('div','metadata');
        const fields={};for(const [key,label,id] of [['title','곡 제목','editTitle'],['artist','가수명 (선택)','editArtist']]){
            const l=create('label','form-label',label),input=create('input','field');l.htmlFor=id;input.id=id;input.type='text';input.maxLength=200;input.value=track[key]||'';form.append(l,input);fields[key]=input;
        }
        const save=create('button','primary','저장');save.type='button';save.onclick=()=>this.editorWrite(()=>this.provider.editSong(track.song_id,{title:fields.title.value.trim(),artist:fields.artist.value.trim()}),'곡 정보를 저장했습니다.');form.append(save);
        // 곡 정보 수정 창에서도 한글 조합 확정과 실제 Enter 입력을 구분한다.
        const bindEditorEnter=(input,action)=>{
            let composing=false;
            input.addEventListener('compositionstart',()=>{composing=true});
            input.addEventListener('compositionend',()=>{composing=false});
            input.addEventListener('keydown',event=>{
                if(event.key!=='Enter'||composing||event.isComposing||event.keyCode===229)return;
                event.preventDefault();
                // 키 반복과 닫힌 창 또는 교체된 입력 요소에서의 동작을 차단한다.
                if(event.repeat||input.disabled||!input.isConnected||!$('modal').open||this.panel!=='edit'||this.editSongId!==track.song_id)return;
                action();
            });
        };
        bindEditorEnter(fields.title,()=>{if(!fields.artist.disabled)fields.artist.focus()});
        // 기존 저장 버튼과 동일한 경로로 처리하며 저장 중 재입력을 차단한다.
        bindEditorEnter(fields.artist,()=>{if(!save.disabled&&!this.panelWriteBusy)save.click()});
        const message=create('div','message');message.id='editMessage';message.setAttribute('role','status');form.append(message);
        form.append(create('div','note','표시 정보만 수정하며 실제 파일명과 분석 데이터는 유지합니다.'));
        const diagnose=create('button','retry','파일 진단');diagnose.type='button';const recovery=create('button','retry','복구 후 동기화');recovery.type='button';recovery.disabled=true;
        const output=create('div','note');output.style.whiteSpace='pre-wrap';output.style.overflowWrap='anywhere';
        diagnose.onclick=async()=>{diagnose.disabled=true;recovery.disabled=true;try{const d=await this.provider.diagnoseSong(track.song_id);output.textContent=['등록 파일명: '+d.expected_filename,'상태: '+({present:'파일 존재',missing:'파일 누락',unsafe:'안전하지 않은 경로'}[d.status]||d.status),'파일 후보: '+(d.candidate_filenames.join(', ')||'없음'),'후보의 동일성은 확인되지 않았습니다. 원본을 확인하여 등록 파일명으로 복원해 주세요.'].join('\n');recovery.disabled=d.status!=='present'||!d.audio_available}catch(e){output.textContent=e.message}finally{diagnose.disabled=false}};
        recovery.onclick=()=>this.editorWrite(()=>this.provider.recoverSong(track.song_id),'파일 복구 후 목록을 동기화했습니다.');
        form.append(diagnose,recovery,output);
        const analysis=create('button','retry','분석');analysis.type='button';analysis.id='reanalyzeBtn';analysis.onclick=()=>this.startReanalysis(track.song_id);
        const status=create('div','note');status.id='reanalysisStatus';form.append(analysis,status);body.append(form);this.updateEditorJob(track.song_id);
        if(!this.panelWriteBusy)this.readAnalysisJob(track.song_id);
    }
    // STEP 20: 등록곡 목록의 표시 순서만 변경한다. 서버 수록 순서와 재생 상태는 수정하지 않는다.
    renderSongEditorList(body,tracks){
        this.editorSortKey??='added';this.editorSortDirection??='asc';
        let toolbar=body.querySelector(':scope > .editor-sort-toolbar');
        let list=body.querySelector(':scope > .editor-sort-list');
        if(!toolbar||!list){
            body.replaceChildren();
            toolbar=create('div','editor-sort-toolbar');
            const makeGroup=(label,field,options)=>{
                const group=create('div','editor-sort-group');group.setAttribute('role','group');group.setAttribute('aria-label',label);
                for(const [value,text] of options){
                    const button=create('button','editor-sort-button',text);button.type='button';
                    button.dataset.sortField=field;button.dataset.sortValue=value;
                    button.onclick=()=>{
                        if(this[field]===value)return;
                        this[field]=value;this.renderSongEditor(body);
                        $('modal').scrollTop=0;
                    };
                    group.append(button);
                }
                return group;
            };
            toolbar.append(makeGroup('정렬 기준','editorSortKey',[['added','추가순'],['title','제목순']]),
                makeGroup('정렬 방향','editorSortDirection',[['asc','오름차순'],['desc','내림차순']]));
            list=create('div','editor-sort-list');body.append(toolbar,list);
        }
        // 주기적 서버 갱신 시에도 정렬 버튼을 재생성하지 않아 키보드 포커스를 유지한다.
        for(const button of toolbar.querySelectorAll('button'))button.setAttribute('aria-pressed',String(this[button.dataset.sortField]===button.dataset.sortValue));
        // 등록 순서는 서버가 제공한 songs.rowid 순서이며 곡 ID의 숫자나 수록 순서로 대체하지 않는다.
        const ordered=tracks.slice();
        if(this.editorSortKey==='title'){
            const collator=new Intl.Collator('ko',{numeric:true,sensitivity:'base'});
            ordered.sort((a,b)=>collator.compare(a.title??'',b.title??''));
        }
        if(this.editorSortDirection==='desc')ordered.reverse();
        list.replaceChildren();
        if(!ordered.length)list.append(create('div','empty','등록된 곡이 없습니다.'));
        for(const t of ordered){
            const row=this.resultRow(t,null,()=>this.openSongEditor(t.song_id));
            if(t.audio_available===false)row.querySelector('.track-artist').append(create('span','',' · 누락 음원'));
            list.append(row);
        }
    }
    async editorWrite(action,message){
        const status=$('editMessage');const notify=text=>{if(status?.isConnected&&$('modal').open)status.textContent=text;else this.error(text)};
        if(!this.canQueueWrite()){notify('최신 상태를 확인한 후 다시 시도해 주세요.');return false}
        this.panelWriteBusy=true;notify('처리 중…');
        try{const r=await action();this.applyServerState(r.state);notify(message);return true}
        catch(e){if(e.committed||e.outcomeUnknown){this.panelUncertain=true;this.queueUncertain=true;this.addUncertain=true}notify(e.message);return false}
        finally{this.panelWriteBusy=false;this.scheduleStatusRefresh();this.updateEditorJob(this.editSongId)}
    }
    updateEditorJob(id){
        if(this.panel!=='edit'||this.editSongId!==id)return;
        const job=this.analysisJobs?.get(id),status=$('reanalysisStatus'),btn=$('reanalyzeBtn');if(!status||!btn)return;
        status.textContent=({idle:'분석 요청 가능',queued:'분석 대기 중',running:'분석 중',succeeded:'분석 완료 · 다음 재생부터 적용',failed:'분석 실패 · 기존 결과 유지',unknown:'분석 요청 결과 확인 필요'}[job?.status]||'분석 상태 조회 중')+(job?.error?' · '+job.error:'');
        btn.disabled=!job||['queued','running','unknown'].includes(job.status)||!!this.panelWriteBusy||!!this.panelUncertain;
    }
    async readAnalysisJob(id){
        if(this.analysisPolls.has(id))return;
        this.analysisPolls.set(id,true);
        const previous=this.analysisJobs.get(id);let retry=false;
        try{const job=await this.provider.reanalysisStatus(id);this.analysisJobs.set(id,job);retry=['queued','running'].includes(job.status);
            if(job.status==='succeeded'&&previous?.status!=='succeeded'){this.scheduleStatusRefresh(true,0)}
        }catch(e){retry=!previous||['queued','running','unknown'].includes(previous?.status);if(!previous)this.analysisJobs.set(id,{status:'unknown',error:e.message});}
        finally{this.analysisPolls.delete(id);this.updateEditorJob(id);if($('modal').open&&this.panel==='requests')this.renderPanel();if(retry){const timer=setTimeout(()=>{this.analysisPolls.delete(id);this.readAnalysisJob(id)},3000);this.analysisPolls.set(id,timer)}}
    }
    async startReanalysisFromWarning(id){
        if(!this.canQueueWrite()){this.openSongEditor(id);this.error('다른 요청을 처리 중입니다. 곡 정보 창에서 분석을 다시 눌러 주세요.');return}
        const promise=this.startReanalysis(id);this.openSongEditor(id);await promise;
    }
    async startReanalysis(id){
        if(!this.canQueueWrite()){this.error('최신 상태를 확인한 후 분석을 다시 눌러 주세요.');return}
        if(['queued','running','unknown'].includes(this.analysisJobs.get(id)?.status))return;
        this.analysisJobs.set(id,{status:'queued'});this.updateEditorJob(id);this.panelWriteBusy=true;
        try{const r=await this.provider.reanalyzeSong(id);this.analysisJobs.set(id,r.response);this.applyServerState(r.state)}
        catch(e){this.analysisJobs.set(id,{status:e.committed||e.outcomeUnknown?'unknown':'failed',error:e.message});if(e.committed||e.outcomeUnknown){this.panelUncertain=true;this.queueUncertain=true;this.addUncertain=true}this.error(e.message)}
        finally{this.panelWriteBusy=false;this.updateEditorJob(id);this.readAnalysisJob(id);this.scheduleStatusRefresh()}
    }
    renderPanel(){
        const state=this.state();
        let body=$("modalBody");
        if(this.panel!=='myPlaylists')this.myPlaylistsPanel?.dispose();
        // 곡 신청을 다시 그릴 때 저장 목록의 진행 화면과 스크롤은 유지한다.
        if(this.panel==='requests' && typeof installPlaylistStatus==='function'){
            body=installPlaylistStatus(this,body);
        }else{
            this.playlistStatus?.dispose();
        }
        if(this.panel==='myPlaylists' && typeof installMyPlaylists==='function'){
            $('restoreAllBtn')?.remove();installMyPlaylists(this,body);return;
        }
        if(this.panel==='edit'){$('restoreAllBtn')?.remove();this.renderSongEditor(body);return}
        // 전체 복원은 보관곡 창에만 표시하고 다른 팝업의 헤더는 유지한다.
        if(this.panel!=='archive')$('restoreAllBtn')?.remove();
        if(this.panel==='add'){this.panelSignature=null;body.replaceChildren();this.openAdd(body);return}
        const busy=!!(this.panelWriteBusy||this.panelRefreshBusy||this.addWriteBusy||this.queueWriteBusy||this.pendingSettings?.length);
        const blocked=busy||!!(this.panelUncertain||this.addUncertain)||!this.provider.initialized||!!this.provider.stale;
        const signature=JSON.stringify([this.panel,state[this.panel],state.unavailableArchive,[...(this.analysisJobs||new Map())],state.members?.map(t=>t.song_id),busy,blocked,this.panelMessage]);
        const live=signature===this.panelSignature&&body.childNodes.length>0;
        if(this.panel==='archive'){
            let all=$('restoreAllBtn');
            if(!all){
                all=create('button','retry','전체 복원');all.id='restoreAllBtn';all.type='button';
                all.style.marginLeft='auto';all.style.marginRight='.6em';
                all.onclick=()=>this.panelWrite('all');$('modalClose').before(all);
            }
            all.disabled=blocked||!state.archive.length;all.style.opacity=all.disabled?'.5':'1';
        }
        if(live)return;
        this.panelSignature=signature;
        const scroll=$('modal').scrollTop;body.replaceChildren();
        const message=this.panelUncertain||this.addUncertain?'이전 변경 결과를 확정할 수 없습니다. 최신 목록을 확인하고 페이지를 새로고침해 주세요.':this.panelMessage;
        if(message)body.append(create('div','message',message));
        if(busy)body.append(create('div','note',this.panelWriteBusy?'처리 중…':'목록 조회 중…'));
        if(this.panel==='archive'){
            if(!state.archive.length&&!state.unavailableArchive?.length)body.append(create('div','empty','보관곡이 없습니다.'));
            for(const track of state.archive){
                const row=this.resultRow(track,'plus',()=>this.panelWrite('restore',track.song_id));
                row.disabled=blocked;row.setAttribute('aria-label',track.title+' 복원');body.append(row);
            }
            for(const track of state.unavailableArchive||[]){const row=this.resultRow(track,null,()=>this.openSongEditor(track.song_id));row.querySelector('.track-artist').append(create('span','note',' · 누락 음원'));row.title='복원 불가 · 파일 진단';row.setAttribute('aria-label',track.title+' 누락 음원 파일 진단');body.append(row)}
        }else if(this.panel==='requests'){
            const labels={queued:'접수',downloading:'다운로드 중',fingerprinting:'지문 검사 중',awaiting_confirmation:'확인 대기',analyzing:'분석 중',failed:'실패'};
            const jobs=[...this.analysisJobs.entries()].filter(([,job])=>!['idle','succeeded'].includes(job.status));
            if(!state.requests.length&&!jobs.length)body.append(create('div','empty','처리 중이거나 실패한 신청이 없습니다.'));
            for(const [id,job] of jobs){const t=state.members.find(x=>x.song_id===id)||state.archive.find(x=>x.song_id===id)||{title:id,artist:''};const row=create('div','result-row');row.append(this.trackText(t),create('span','request-state',({queued:'재분석 대기',running:'재분석 중',succeeded:'재분석 완료',failed:'재분석 실패',unknown:'결과 확인 필요'}[job.status]||job.status)));body.append(row);if(job.error)body.append(create('div','message',job.error));}
            if(state.requests.some(request=>request.processing_state==='failed'))body.append(create('div','note','이용 권한과 원본 서비스 이용 조건을 확인한 뒤 재시도를 눌러 주세요.'));
            for(const request of state.requests){
                const row=create('div','result-row');row.append(this.trackText(request),create('span','request-state',labels[request.processing_state]||request.processing_state));
                if(request.processing_state==='awaiting_confirmation'){
                    const inspect=create('button','retry','비교');inspect.type='button';inspect.disabled=blocked;
                    inspect.onclick=()=>this.songReview?this.songReview.open(request):this.error('새로고침 후 다시 시도해 주세요.');row.append(inspect);
                }
                if(request.processing_state==='failed'){
                    const retry=create('button','retry','재시도');retry.type='button';retry.disabled=blocked;retry.onclick=()=>this.panelWrite('retry',request.request_id);row.append(retry);
                }
                body.append(row);if(request.processing_error)body.append(create('div','message',request.processing_error));
            }
        }
        $('modal').scrollTop=scroll;
    }
}

// STEP 10-4: 분석 구간을 실제 미디어 시간에 매핑한다. 구간이 없으면 원곡을 안전하게 재생한다.
function audioRanges(track,mode,duration){
    const source=track?.playback_modes?.[mode];
    if(mode==='C')return {ranges:[{start:0,end:duration}],fallback:false};
    let last=0;
    const valid=Array.isArray(source)&&source.length>0&&source.every(r=>{
        const ok=Number.isFinite(r.start)&&Number.isFinite(r.end)&&r.start>=last&&r.end>r.start&&r.start<duration&&r.end<=duration+0.5;
        last=r.end;return ok;
    });
    return valid?{ranges:source.map(r=>({start:r.start,end:Math.min(r.end,duration)})),fallback:false}:{ranges:[{start:0,end:duration}],fallback:true};
}
const playbackIdentity=t=>t?JSON.stringify([t.playback_id,t.created_at,t.song_id]):null;
// 동일 출처·동일 서버 재생 항목의 실제 누적 재생 위치만 저장한다.
const PLAYBACK_CHECKPOINT_KEY='christmas-player.playback-checkpoint.v1';
const checkpointSignature=t=>t?JSON.stringify([playbackIdentity(t),t.playback_mode,t.playback_modes?.[t.playback_mode]??null]):null;
function readPlaybackCheckpoint(track){
    if(!track)return 0;
    try{
        const record=JSON.parse(localStorage.getItem(PLAYBACK_CHECKPOINT_KEY)||'null');
        return record?.signature===checkpointSignature(track)&&Number.isFinite(record.position)&&record.position>=0?record.position:0;
    }catch(error){return 0}
}
function setPlaybackCheckpoint(track,position){
    if(!track||!Number.isFinite(position)||position<0)return;
    try{localStorage.setItem(PLAYBACK_CHECKPOINT_KEY,JSON.stringify({signature:checkpointSignature(track),position}))}catch(error){/* 저장소 제한은 재생을 차단하지 않는다. */}
}
function resolveMediaPosition(s,position){
    let remaining=Math.max(0,Math.min(position,s.total-0.01));let index=0;
    while(index<s.ranges.length-1&&remaining>=s.ranges[index].end-s.ranges[index].start){remaining-=s.ranges[index].end-s.ranges[index].start;index++}
    return {index,time:s.ranges[index].start+remaining};
}
function positionMedia(s,position){
    const target=resolveMediaPosition(s,position);
    s.index=target.index;s.audio.currentTime=target.time;
}
function waitForMedia(audio,ready,events,timeout=15000,signal=null){
    return new Promise((resolve,reject)=>{
        let timer;
        const clear=()=>{clearTimeout(timer);for(const event of events)audio.removeEventListener(event,check);audio.removeEventListener('error',fail);signal?.removeEventListener('abort',abort)};
        const abort=()=>{clear();reject(new Error('음원 준비 취소'))};
        const fail=()=>{clear();reject(Object.assign(new Error('음원 파일을 불러오거나 디코딩할 수 없습니다.'),{mediaCode:audio.error?.code}))};
        const check=()=>{if(audio.error)fail();else if(ready()){clear();resolve()}};
        for(const event of events)audio.addEventListener(event,check);audio.addEventListener('error',fail);
        timer=setTimeout(()=>{clear();reject(new Error('음원 준비 시간이 초과되었습니다.'))},timeout);signal?.addEventListener('abort',abort,{once:true});if(signal?.aborted)abort();else check();
    });
}
function releaseAudio(audio){if(!audio)return;audio.pause();audio.removeAttribute('src');audio.load()}
class ChristmasPlayerAudioBase extends ChristmasPlayerServerView {
    constructor(provider){
        super(provider);
        this.audioEngineEnabled=true;this.session=null;this.audioTransition=false;this.terminalTimer=null;
        this.lastCheckpointAt=0;this.crossfade=null;this.fadeFailedKey=null;this.initialAudio=null;
        if(this.safariContinuity)this.safariTrace('준비 완료');
        // 앱 전환 또는 페이지 종료 시 위치만 저장한다. 서버 세션을 종료하지 않는다.
        window.addEventListener('pagehide',()=>{this.stopAuto();this.cancelInitialAudio();this.cancelCrossfade();this.savePlaybackCheckpoint(true)});
        document.addEventListener('visibilitychange',()=>{if(document.hidden)this.savePlaybackCheckpoint(true)});
        // 시간 표시와 구간 전환은 실제 재생 위치만 사용한다. 가상의 경과시간은 만들지 않는다.
        setInterval(()=>this.mediaTick(),50);
    }
    bind(){
        super.bind();
        $('play').onclick=()=>this.toggleAudio();$('cover').onclick=()=>this.toggleAudio(true);
        $('next').onclick=()=>this.advanceAudio(false);$('previous').onclick=()=>this.previousAudio();
        $('progress').oninput=e=>this.seekAudio(+e.target.value);
        $('progress').step='0.1';
    }
    connectionLabel(connection,environment){
        if(connection==='연결됨')environment=this.session?'실제 음원 재생 · 구간 적용':this.state().current?'현재곡 재생 준비':'실제 음원 재생 준비';
        super.connectionLabel(connection,environment);
    }
    renderCurrent(){
        super.renderCurrent();
        const track=this.displayTrack();
        $('cover').setAttribute('aria-label',this.playbackDisplayActive()?'일시정지':'재생');
        $('cover').title=track?track.title:'';
    }
    trackDuration(track,mode){return this.session&&this.session.identity===playbackIdentity(track)?Math.floor(this.session.total):super.trackDuration(track,mode)}
    renderVolume(){super.renderVolume();if(this.session)this.setAudioVolume(this.session.audio,this.crossfade?.outGain??1);if(this.crossfade?.prepared)this.setAudioVolume(this.crossfade.prepared.audio,this.crossfade.inGain??0);if(this.committingAudio)this.setAudioVolume(this.committingAudio.audio)}
    setAudioVolume(audio,gain=1){
        // STEP 25: 표시 볼륨 0~100%를 실제 미디어 볼륨 0~75%에 선형 매핑한다.
        audio.volume=Math.max(0,Math.min(.5,this.volume/100*.5*gain));
        audio.muted=this.muted||this.volume===0;
    }
    // STEP 27-4: 곡 간 페이드의 분석 종료점부터 수신 음원의 논리 시간을 표시한다.
    // 서버의 현재곡, 탐색 대상, 재생 체크포인트는 실제 인계 전까지 변경하지 않는다.
    incomingTimelineSession(){
        const s=this.session,f=this.crossfade,p=f?.prepared;
        const valid=x=>!!x&&Number.isFinite(x.total)&&x.total>0&&!x.terminal&&!x.audio.error;
        const committing=this.committingAudio;
        if(valid(committing)&&committing!==s&&(!s||s.terminal==='ended'))return committing;
        if(!s||s.terminal||!['A','B'].includes(s.mode)||f?.phase!=='fading'||
            f.outgoing!==s||!f.started||!valid(p)||p.audio.paused||p.audio.ended||
            s.index!==s.ranges.length-1||!f.plan)return null;
        const end=s.ranges[s.index].end;
        // 실제 종료점과 물리적 끝 이후의 논리 페이드 꼬리를 모두 처리한다.
        return s.audio.currentTime>=end-.001||f.tailAt!=null?p:null;
    }
    renderProgress(){
        const session=this.session,incoming=this.incomingTimelineSession();
        const matched=!!session;
        const track=matched||incoming?null:this.displayTrack();
        const logicalMax=matched?session.total:incoming?incoming.total:this.trackDuration(track,track?.playback_mode||this.state().settings?.selected_mode||this.mode);
        const pos=matched?this.elapsedAudio(session):incoming?0:Math.min(logicalMax,readPlaybackCheckpoint(this.state().current));
        this.position=pos;
        const logicalDisplay=this.highlightDisplayPosition(session,pos);
        const max=incoming?incoming.total:logicalMax;
        const display=incoming?this.elapsedAudio(incoming):logicalDisplay;
        const progress=$('progress'),elapsed=$('elapsed'),duration=$('duration');
        // 다음곡 표시 중 이전곡을 잘못 탐색하지 않도록 실제 인계 완료까지만 입력을 제한한다.
        progress.disabled=!!incoming;
        progress.max=Math.max(max,1);progress.value=Math.min(display,max);
        const elapsedText=formatTime(display),durationText=formatTime(max);
        if(elapsed.textContent!==elapsedText)elapsed.textContent=elapsedText;
        if(duration.textContent!==durationText)duration.textContent=durationText;
        this.paintRange(progress);
    }
    // STEP 27-3-3: 내부 페이드부터 다음 구간 끝까지 동일한 수신 음원의 실제 시계를 사용한다.
    // 표시 총길이와 논리 위치는 유지한다. 페이드 시간은 다음 구간의 표시 길이에 분산한다.
    highlightDisplayPosition(s,logical){
        const clear=()=>{this.highlightDisplayBridge=null;return logical};
        if(!s||s.mode!=='B'||s.fallback||s.terminal||s.audio.error||s.audio.seeking)return clear();
        const f=this.highlightJoin;
        let b=this.highlightDisplayBridge;
        if(f?.phase==='fading'&&f.session===s&&f.index===s.index&&f.prepared?.audio){
            if(b?.join!==f){
                const r=s.ranges[s.index+1],start=f.plan.inStart;
                if(!r||!Number.isFinite(start)||start>=r.start||r.end<=r.start)return clear();
                const boundary=s.ranges.slice(0,s.index+1).reduce((sum,r)=>sum+r.end-r.start,0);
                b={join:f,source:s,audio:f.prepared.audio,index:s.index+1,range:r,
                    start,boundary,length:r.end-r.start,span:r.end-start};
                this.highlightDisplayBridge=b;
            }
            if(b.audio.error||b.audio.seeking||b.audio.ended||b.audio.paused)return clear();
        }else if(!b||s.audio!==b.audio||s.index!==b.index||s.identity!==b.source.identity||s.ranges!==b.source.ranges)return clear();
        const t=b.audio.currentTime;
        if(!Number.isFinite(t))return clear();
        // 인계 전후 같은 물리 시각을 동일한 값으로 변환한다. 추정 시간이나 추가 타이머는 사용하지 않는다.
        const fraction=Math.max(0,Math.min(1,(t-b.start)/b.span));
        return Math.min(s.total,b.boundary+b.length*fraction);
    }
    elapsedAudio(s=this.session){
        if(!s)return 0;if(s.terminal)return s.total;
        const r=s.ranges[s.index];return Math.max(0,Math.min(s.total,s.ranges.slice(0,s.index).reduce((sum,x)=>sum+x.end-x.start,0)+Math.max(0,Math.min(r.end-r.start,s.audio.currentTime-r.start))));
    }
    seekAudio(position,{duringTransition=false}={}){
        const s=this.session;if(!s||s.terminal||(!duringTransition&&(this.audioTransition||this.incomingTimelineSession()))||s.identity!==playbackIdentity(this.state().current)){this.renderProgress();return}
        // 사용자 탐색은 기존 논리 시간 좌표를 사용하며 이전 표시 보정을 폐기한다.
        this.highlightDisplayBridge=null;
        const target=resolveMediaPosition(s,position);
        const retained=!duringTransition&&this.retainPreparedSeek(s,target);
        if(!retained)this.cancelCrossfade();
        try{s.index=target.index;s.audio.currentTime=target.time}
        catch(error){if(retained)this.cancelCrossfade();throw error}
        this.renderProgress();
        if(!s.audio.seeking)this.savePlaybackCheckpoint(true);
    }
    // STEP 27-1: 탐색 전후에 동일한 전환을 사용할 수 있는 준비 완료 음원만 보존한다.
    retainPreparedSeek(s,target){
        if(s.audio.paused||s.audio.error||this.audioTransition||s.fallback||
            target.index!==s.index||!Number.isFinite(target.time))return false;
        const f=this.crossfade,h=this.highlightJoin;
        const ready=x=>x?.phase==='ready'&&x.prepared?.audio.paused&&
            !x.prepared.audio.error&&!x.prepared.audio.seeking&&x.prepared.audio.readyState>=2&&
            Number.isFinite(x.plan?.outStart)&&target.time<=x.plan.outStart;
        if(!h&&ready(f)&&f.outgoing===s&&s.index===s.ranges.length-1&&
            ['A','B'].includes(s.mode)&&this.fadeCandidate()?.key===f.key&&
            f.fadeConfig===(this.auto?'auto':`manual:${this.fadeDuration()}`)&&
            !this.provider.stale&&!this.queueUncertain&&!this.addUncertain&&!this.panelUncertain&&
            !this.pendingSettings?.length&&f.plan.outStart-target.time<=25){
            f.seekRetained=true;return true;
        }
        if(!f&&ready(h)&&s.mode==='B'&&h.session===s&&h.index===s.index&&
            s.index<s.ranges.length-1&&h.plan===this.highlightPlan(s)&&h.plan.outStart-target.time<=8){
            h.seekRetained=true;return true;
        }
        return false;
    }
    // 개발 08-02: 재생 객체와 별개로 최초 한 곡만 준비한다. 자동 재생 또는 서버 변경을 수행하지 않는다.
    initialAudioKey(track,mode,position){
        return JSON.stringify([track?.song_id,mode,position,track?.audio?.filename,track?.audio?.duration,
            track?.analysis?.analyzed_at,track?.playback_modes?.[mode]??null]);
    }
    initialAudioTarget(state){
        if(state.current)return {track:state.current,mode:state.current.playback_mode,position:readPlaybackCheckpoint(state.current)};
        if(state.cycle?.status==='ended')return null;
        const track=this.displayTrack();
        return track?{track,mode:state.settings.selected_mode,position:0}:null;
    }
    preloadInitialAudio(state){
        if(this.initialAudio||this.session||this.audioTransition||document.hidden)return;
        const target=this.initialAudioTarget(state);
        if(!target?.track?.song_id||target.track.audio_available===false)return;
        const {track,mode,position}=target;
        const entry={key:this.initialAudioKey(track,mode,position),controller:new AbortController(),prepared:null,cancelled:false};
        this.initialAudio=entry;
        entry.promise=this.prepareStartupPosition(track,mode,position,entry.controller.signal).then(prepared=>{
            if(entry.cancelled){releaseAudio(prepared.audio);return null;}
            entry.prepared=prepared;return prepared;
        },()=>{if(this.initialAudio===entry)this.initialAudio=null;return null;});
    }
    cancelInitialAudio(){
        const entry=this.initialAudio;if(!entry)return;
        this.initialAudio=null;entry.cancelled=true;entry.controller.abort();
        if(entry.prepared){releaseAudio(entry.prepared.audio);entry.prepared=null;}
    }
    pruneInitialAudio(state){
        if(!this.initialAudio)return;
        const target=this.initialAudioTarget(state);
        if(!target||target.track.audio_available===false||this.initialAudio.key!==this.initialAudioKey(target.track,target.mode,target.position))this.cancelInitialAudio();
    }
    async prepareStartupPosition(track,mode,position,signal=null){
        let prepared=null;
        try{
            prepared=await this.prepareAudio(track,mode,{signal,initial:true});
            if(position>0){positionMedia(prepared,position);await waitForMedia(prepared.audio,()=>!prepared.audio.seeking&&prepared.audio.readyState>=2,['seeked','loadeddata','canplay'],15000,signal);}
            if(signal?.aborted)throw new Error('음원 준비 취소');
            return prepared;
        }catch(error){if(prepared)releaseAudio(prepared.audio);throw error;}
    }
    async acquireInitialAudio(track,mode,position=0){
        if(!track||track.audio_available===false||!track.song_id){this.cancelInitialAudio();throw new Error('재생 가능한 음원이 없습니다.');}
        const entry=this.initialAudio;
        if(entry&&entry.key===this.initialAudioKey(track,mode,position)){
            // 단 한 번만 소유권을 이전한다. 이후 상태 갱신에서 재생 객체를 해제하지 않는다.
            this.initialAudio=null;
            const prepared=await entry.promise;
            if(prepared&&prepared.audio.paused&&!prepared.audio.ended&&!prepared.audio.error&&!prepared.audio.seeking&&prepared.audio.readyState>=2)return prepared;
            if(prepared)releaseAudio(prepared.audio);
        }else this.cancelInitialAudio();
        return this.prepareStartupPosition(track,mode,position);
    }
    async prepareAudio(track,mode,{signal=null,initial=false}={}){
        if(!initial)this.cancelInitialAudio();
        if(!track||track.audio_available===false||!track.song_id)throw Object.assign(new Error('재생 가능한 음원이 없습니다.'),{permanent:true});
        const audio=new Audio();audio.preload='auto';audio.setAttribute('playsinline','');this.setAudioVolume(audio);
        try{
            audio.src='/api/songs/'+encodeURIComponent(track.song_id)+'/audio';audio.load();
            await waitForMedia(audio,()=>audio.readyState>=2&&Number.isFinite(audio.duration)&&audio.duration>0,['loadedmetadata','loadeddata','canplay'],15000,signal);
            const {ranges,fallback}=audioRanges(track,mode,audio.duration);
            if(ranges[0].start>0){audio.currentTime=ranges[0].start;await waitForMedia(audio,()=>!audio.seeking&&audio.readyState>=2,['seeked','loadeddata','canplay'],15000,signal)}
            return {audio,ranges,fallback,mode,songId:track.song_id,index:0,total:ranges.reduce((n,r)=>n+r.end-r.start,0),identity:null,terminal:false};
        }catch(error){releaseAudio(audio);throw error}
    }
    savePlaybackCheckpoint(force=false){
        const s=this.session;
        if(!s||s.terminal||s.audio.seeking)return;
        const now=Date.now();if(!force&&now-this.lastCheckpointAt<1000)return;
        // 저장 시점에만 현재곡을 조회하고 전체 재생 이력은 복제하지 않는다.
        const t=(this.provider.transitionState?.()??this.state()).current;
        if(s.identity!==playbackIdentity(t))return;
        this.lastCheckpointAt=now;setPlaybackCheckpoint(t,this.elapsedAudio(s));
    }
    // 운영 정책: 한 번에 한 기기만 재생을 제어한다. 서버 identity는 소유권 토큰이 아니다.
    // 다른 출처/기기의 저장 위치는 공유되지 않으며, 다중 기기 소유권 보장은 별도 백엔드 기능이다.
    async refreshDetachedCurrent(expected){
        const state=await this.provider.refresh();this.applyServerState(state);
        if(playbackIdentity(state.current)!==expected)throw new Error('현재곡이 변경되었습니다. 최신 목록에서 다시 선택해 주세요.');
        return state.current;
    }
    async restoreCurrentAudio(track,feedback=false,{reset=false,play=true}={}){
        return this.transport(async()=>{
            const expected=playbackIdentity(track);let prepared=null;
            try{
                // 이미 조회된 현재곡을 먼저 준비하고 실제 인계 직전에 서버 identity와 분석 구간을 확인한다.
                // 서버에서 분석 구간이 바뀌었으면 이전 음원을 폐기하고 최신 구간을 다시 검증한다.
                let current=track;
                let position=reset?0:readPlaybackCheckpoint(current);
                prepared=await this.acquireInitialAudio(current,current.playback_mode,position);
                let latest=await this.refreshDetachedCurrent(expected);
                if(checkpointSignature(latest)!==checkpointSignature(current)||
                    this.initialAudioKey(latest,latest.playback_mode,position)!==this.initialAudioKey(current,current.playback_mode,position)){
                    releaseAudio(prepared.audio);prepared=null;current=latest;position=reset?0:readPlaybackCheckpoint(current);
                    prepared=await this.acquireInitialAudio(current,current.playback_mode,position);
                    latest=await this.refreshDetachedCurrent(expected);
                    if(checkpointSignature(latest)!==checkpointSignature(current)||
                        this.initialAudioKey(latest,latest.playback_mode,position)!==this.initialAudioKey(current,current.playback_mode,position))throw new Error('현재곡의 재생 구간이 변경되었습니다. 다시 선택해 주세요.');
                }
                if(latest.audio_available===false)throw new Error('재생 가능한 음원이 없습니다.');
                this.attachAudio(prepared,latest);prepared=null;this.savePlaybackCheckpoint(true);
                if(play)await this.playSession(feedback);
            }finally{if(prepared&&prepared!==this.session)releaseAudio(prepared.audio)}
        });
    }
    // 사파리에서 일반 자동 전환에만 기존 재생 요소를 유지한다.
    get safariContinuity(){
        const ua=navigator.userAgent||'';
        return /AppleWebKit/.test(ua)&&/Safari/.test(ua)&&/Version\//.test(ua)&&
            !/Chrome|Chromium|CriOS|FxiOS|EdgiOS|OPiOS|Android/.test(ua);
    }
    safariTrace(stage,detail=''){
        if(!this.safariContinuity)return;
        const log=window.ChristmasSafariLog??=[];
        log.push({at:new Date().toISOString(),stage,detail,hidden:document.hidden});
        if(log.length>100)log.shift();
        if(new URLSearchParams(location.search).get('diag')==='1'){
            let el=$('safariContinuityStatus');
            if(!el){
                el=document.createElement('div');el.id='safariContinuityStatus';
                el.style.cssText='position:fixed;bottom:4px;left:4px;z-index:99999;background:#17342f;color:white;font:12px sans-serif;padding:4px;pointer-events:none';
                document.body.appendChild(el);
            }
            el.textContent='S2 · '+stage+' '+detail;
        }
    }
    // 개발 09-02. 자동 전환 하나에 복구 작업 하나만 연결한다.
    beginAuto(s){
        if(this.autoJob)return this.autoJob;
        const from=s?.identity||playbackIdentity(this.state().current);
        return this.autoJob={from,attempt:0,controller:new AbortController(),sent:false,
            confirmed:false,to:null,source:s,errors:0};
    }
    autoNotice(job,message){
        if(this.autoJob!==job)return;
        this.error(message,{label:'중단',run:()=>{if(this.autoJob===job)this.stopAuto('자동 복구를 중단했습니다.')}});
        clearTimeout(this.errorTimer);
        job.notice=$('error')?.lastChild;
    }
    stopAuto(message=''){
        const j=this.autoJob;if(!j)return;
        this.autoJob=null;clearTimeout(j.timer);j.controller.abort();
        if(j.notice&&$('error')?.lastChild===j.notice)$('error').hidden=true;
        if(j.playing&&this.session===j.playing){j.playing.audio.pause();this.syncAudioUI()}
        if(j.held&&j.held!==this.session?.audio)releaseAudio(j.held);
        if(message)this.error(message);
    }
    completeAuto(j){
        if(this.autoJob!==j)return;
        j.playing=null;
        const notify=j.attempt>0&&!!this.session&&!this.session.audio.paused;
        this.stopAuto();
        if(notify){
            this.error('연속 재생이 정상적으로 복구되었습니다.');
            const box=$('error');box.style.backgroundColor='#254e40';
        }
    }
    // 권한·파일 오류는 재요청으로 해결되지 않는다. 일시 장애만 간격을 두고 다시 시도한다.
    retryAuto(j,error={}){
        if(!j||this.autoJob!==j||j.timer!=null)return;
        j.playing=null;
        if(error.name==='NotAllowedError'){
            this.stopAuto();this.error('브라우저가 자동 재생을 제한했습니다.',{label:'재생',run:()=>this.toggleAudio()});return;
        }
        const permanent=error.permanent||error.name==='NotSupportedError'||[3,4].includes(error.mediaCode)||
            (error.status>=400&&error.status<500&&![408,409,425,429].includes(error.status));
        if(permanent||error instanceof TypeError||error instanceof ReferenceError){this.stopAuto(error.message||'이 곡을 재생할 수 없습니다.');return}
        if(error.code==='RESPONSE'&&!error.outcomeUnknown&&!error.committed&&++j.errors>=3){
            this.stopAuto('서버 응답 형식을 확인할 수 없습니다. 새로고침해 주세요.');return;
        }
        const delay=[500,1000,2000,4000][j.attempt]??5000;
        j.attempt++;
        this.autoNotice(j,'연속 재생 복구 중 · '+j.attempt+'차 시도까지 '+delay/1000+'초');
        j.timer=setTimeout(()=>{j.timer=null;void this.runAutoRetry(j)},delay);
    }
    async runAutoRetry(j){
        if(this.autoJob!==j||j.running)return;
        j.running=true;
        try{
            if(this.audioTransition||this.queueWriteBusy||this.gestureBusy||this.provider.busy||
                this.addWriteBusy||this.panelWriteBusy||this.panelRefreshBusy||this.pendingSettings?.length){
                this.retryAuto(j);return;
            }
            this.autoNotice(j,'연속 재생 복구 중 · '+j.attempt+'차 시도');
            // 응답 유실 시 동일한 곡명이라도 재생 항목 번호·생성 시각이 다를 수 있다.
            const state=await this.provider.refresh();
            if(this.autoJob!==j)return;
            const id=playbackIdentity(state.current);
            this.applyServerState(state);
            if(this.autoJob!==j)return;
            if(this.queueUncertain||this.addUncertain||this.panelUncertain){
                this.stopAuto('다른 변경 요청의 결과가 불확실합니다. 새로고침해 주세요.');return;
            }
            if(!this.canQueueWrite()){this.retryAuto(j);return}
            if(!id){this.stopAuto();return}
            if(this.session?.identity===id&&!this.session.terminal&&!this.session.audio.paused&&!this.session.audio.error){
                this.completeAuto(j);return;
            }
            if(!j.confirmed&&id===j.from&&!j.committed){
                // 서버에 기존 항목이 남아 있는 경우에만 전환한다. 이전 상태로 보낸 요청은 서버 버전 검사로 보호된다.
                if(this.session!==j.source||this.session.terminal!=='ended'||
                    (j.sent&&j.revision!==state.state_revision)){
                    this.stopAuto('재생 상태가 변경되었습니다. 현재 곡을 확인해 주세요.');return;
                }
                await this.advanceAudio(true);return;
            }
            if(j.confirmed?id!==j.to:(!j.sent||id===j.from||
                (j.expected?j.expected!==id:!j.song||j.song!==state.current.song_id))){
                this.stopAuto('재생 항목이 변경되어 자동 복구를 중단했습니다.');return;
            }
            j.confirmed=true;j.to=id;
            if(this.session?.terminal==='error'&&this.safariContinuity){
                j.held=this.session.audio;this.discardSession(true);
            }
            if(state.current.audio_available===false){this.stopAuto('음원이 누락되었습니다. 다른 곡을 선택해 주세요.');return}
            // 이미 다음 곡이 확정됐다면 서버 전환 없이 해당 곡만 재생한다.
            await this.transport(async()=>{
                const s=this.session;
                if(s&&s.identity===id&&!s.terminal&&!s.audio.error){
                    if(s.audio.paused)await this.playSession();
                    return;
                }
                if(j.held&&this.safariContinuity){
                    await this.safariAdvance(j.source,{state},j);return;
                }
                const p=await this.prepareAudio(state.current,state.current.playback_mode,{signal:j.controller.signal});
                if(this.autoJob!==j||playbackIdentity(this.state().current)!==id){releaseAudio(p.audio);return}
                this.attachAudio(p,state.current);await this.playSession();
            },{natural:true});
        }catch(error){this.retryAuto(j,error)}
        finally{j.running=false}
    }
    async requestAutoNext(j,candidate,reservation){
        if(this.autoJob!==j)throw new Error('자동 전환이 취소되었습니다.');
        const context=this.provider.context();
        if(playbackIdentity(this.state().current)!==j.from)throw Object.assign(new Error('현재 곡이 변경되었습니다.'),{permanent:true});
        j.expected=reservation?playbackIdentity({...reservation,song_id:candidate?.song_id}):null;
        j.song=candidate?.song_id;j.revision=context.expected_revision;j.sent=true;
        const result=await this.provider.next(context,{natural:true,reservation});
        if(this.autoJob!==j){this.applyServerState(result.state);throw new Error('자동 전환이 취소되었습니다.')}
        j.confirmed=true;j.to=playbackIdentity(result.state.current);
        return result;
    }
    async safariAdvance(s,result,j=this.autoJob){
        const track=result.state.current;
        if(!track||(this.session!==s&&!j?.held))return this.acceptAudioResult(result,null,false,{transitionFrom:s.songId});
        const audio=j?.held||s.audio;
        if(j)j.held=audio;
        this.discardSession(true);
        let attached=false;
        try{
            // 서버가 확정한 곡만 사용한다. 실패해도 다음 곡 요청을 다시 보내지 않는다.
            this.queueTransitionFrom=s.songId;
            try{this.applyServerState(result.state)}finally{this.queueTransitionFrom=null}
            this.safariTrace('곡 정보 대기',String(track.song_id));
            audio.preload='auto';
            audio.src='/api/songs/'+encodeURIComponent(track.song_id)+'/audio';
            audio.load();
            // 재생 전에는 실제 데이터가 도착하지 않을 수 있으므로 메타데이터만 기다린다.
            await waitForMedia(audio,()=>audio.readyState>=1&&Number.isFinite(audio.duration)&&audio.duration>0,
                ['loadedmetadata','durationchange','loadeddata','canplay'],15000,j?.controller.signal);
            if(j&&this.autoJob!==j)return;
            if(this.session||playbackIdentity(this.state().current)!==playbackIdentity(track))
                throw new Error('재생목록이 변경되었습니다. 현재 곡을 확인해 주세요.');
            const mode=track.playback_mode;
            const {ranges,fallback}=audioRanges(track,mode,audio.duration);
            if(ranges[0].start>0)audio.currentTime=ranges[0].start;
            const p={audio,ranges,fallback,mode,songId:track.song_id,index:0,
                total:ranges.reduce((n,r)=>n+r.end-r.start,0),identity:null,terminal:false};
            this.attachAudio(p,track);attached=true;if(j)j.held=null;
            this.safariTrace('연속 재생 요청');
            await this.playSession();
        }catch(error){
            if(!attached&&this.session?.audio!==audio&&!j)releaseAudio(audio);
            this.safariTrace('인계 실패',error.name);
            throw error;
        }
    }
    discardSession(keepAudio=false){
        this.cancelCrossfade();this.fadeFailedKey=null;
        const s=this.session;this.session=null;clearTimeout(this.terminalTimer);this.terminalTimer=null;
        if(s){
            for(const [event,handler] of s.sessionListeners||[])s.audio.removeEventListener(event,handler);
            if(keepAudio===true)s.audio.pause();else releaseAudio(s.audio);
        }
        this.playing=false;
    }
    applyServerState(state){
        // 다른 세션에서 현재곡이 변경되면 로컬의 이전 음원을 즉시 중지한다.
        this.pruneInitialAudio(state);
        if(this.session&&this.session.identity!==playbackIdentity(state.current)){
            const j=this.autoJob;
            if(j&&j.sent&&j.source===this.session&&this.safariContinuity&&this.session.terminal==='ended'&&!this.committingAudio){
                j.held=this.session.audio;this.discardSession(true);
            }else this.discardSession();
        }
        else if(this.crossfade&&this.fadeCandidate(state)?.key!==this.crossfade.key)this.cancelCrossfade();
        super.applyServerState(state);
    }
    // STEP 26: 음원 객체의 교체와 화면의 재생 상태를 분리한다. 실제 재생 판단은 변경하지 않는다.
    playbackDisplayActive(){
        const s=this.session,f=this.crossfade,h=this.highlightJoin;
        const active=p=>!!p&&!p.terminal&&!p.audio.paused&&!p.audio.ended&&!p.audio.error;
        return active(s)||active(this.committingAudio)||
            (f?.phase==='fading'&&(active(f.prepared)||(!!s&&!s.terminal&&!s.audio.error&&f.tailAt!=null)))||
            (h?.phase==='fading'&&active(h.prepared))||
            (!!s&&s.terminal==='ended'&&!!s.naturalDisplayPending)||
            (!!this.playbackDisplayHold&&!s?.audio.error&&s?.terminal!=='error');
    }
    hasNaturalSuccessor(){
        // 다음 곡의 실제 결정은 서버가 수행한다. 표시 유지가 가능한 경우만 예측한다.
        const state=this.state(),mode=state.settings?.selected_mode;
        const available=(state.members||[]).filter(t=>t.audio_available!==false);
        const forward=state.navigation?.forward_song_id;
        return (state.waiting||[]).some(t=>t.audio_available!==false)||
            (!!forward&&available.some(t=>t.song_id===forward))||
            (available.length>0&&(['A','B'].includes(mode)||
                (mode==='C'&&(state.settings.repeat_mode==='all'||
                    (state.settings.repeat_mode==='one'&&state.current?.playback_mode==='C'&&available.some(t=>t.song_id===state.current?.song_id))))));
    }
    syncAudioUI(){this.playing=!!this.session&&!this.session.audio.paused&&!this.session.terminal;this.renderPlaying();this.renderProgress();this.renderQueue()}
    attachAudio(prepared,track,{internalHandoff=false}={}){
        const old=this.session,wasPlaying=this.playing;
        const same=internalHandoff&&old&&old.mode==='B'&&prepared.mode===old.mode&&prepared.ranges===old.ranges&&
            prepared.index===old.index+1&&old.identity===playbackIdentity(track)&&prepared.audio!==old.audio;
        const sameMetadata=same&&old.highlightTrack&&['title','artist','color','cover_url'].every(k=>old.highlightTrack[k]===track[k]);
        this.discardSession();const s=prepared;this.session=s;s.identity=playbackIdentity(track);this.activeMode=track.playback_mode;
        if(same)this.playing=!s.audio.paused&&!s.terminal;
        this.setAudioVolume(s.audio);
        // 요소를 다시 사용하기 전에 직전 곡의 이벤트를 모두 해제한다.
        s.sessionListeners=[];
        const on=(event,handler)=>{s.audio.addEventListener(event,handler);s.sessionListeners.push([event,handler])};
        for(const event of ['playing','pause','seeked'])on(event,()=>{if(this.session===s){this.syncAudioUI();this.savePlaybackCheckpoint(true)}});
        on('timeupdate',()=>{if(this.session===s)this.mediaTick()});
        on('ended',()=>{if(this.session===s)this.mediaTick(true)});
        on('error',()=>{if(this.session===s&&!s.terminal){this.cancelCrossfade();s.terminal='error';s.audio.pause();this.syncAudioUI();if(this.autoJob?.playing===s){this.autoJob.failure=Object.assign(new Error('음원 재생 오류가 발생했습니다.'),{mediaCode:s.audio.error?.code});return}
            this.error('재생 중 음원 오류가 발생했습니다.');this.finishAudioError(s)}});
        // 동일 곡 내부 인계에서는 커버와 목록 전체를 다시 갱신하지 않는다. 실제 상태가 바뀌면 기존 갱신을 수행한다.
        if(sameMetadata){this.renderProgress();this.renderPlaying();if(wasPlaying!==this.playing)this.renderQueue()}
        else{this.renderCurrent();this.renderQueue()}
        this.connectionLabel('연결됨','실제 음원 재생 · 구간 적용');this.savePlaybackCheckpoint(true);
        if(s.fallback)this.error('분석 구간이 없어 원곡으로 대체 재생합니다.',{label:'분석',run:()=>this.startReanalysisFromWarning(track.song_id)});
    }
    async playSession(feedback=false){
        const s=this.session;if(!s||s.terminal)return;
        if(s.playPending)return;
        const j=this.autoJob;
        if(j)j.playing=s;
        s.playPending=true;let timer;
        try{
            await Promise.race([s.audio.play(),new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('재생 시작 시간 초과')),15000)})]);
            if(this.session===s){
                if(j&&this.autoJob!==j){s.audio.pause();return}
                if(j&&(s.audio.paused||s.audio.error||s.audio.ended))throw new Error('음원 재생이 시작되지 않았습니다.');
                if(this.safariContinuity)this.safariTrace('재생 시작',String(s.songId));
                this.syncAudioUI();if(feedback)this.showCoverFeedback()
            }
        }catch(error){if(this.session===s){this.playbackDisplayHold=false;
            if(this.safariContinuity){
                this.safariTrace('재생 실패',error.name);
                if(this.audioTransition)this.safariPlayFailed=true;
            }
            s.audio.pause();this.syncAudioUI();
            if(j){if(this.autoJob===j)j.failure??=error;return}
            if(error.name==='NotAllowedError')this.error('브라우저가 자동 재생을 제한했습니다. 재생 버튼을 다시 눌러 주세요.');else this.error('음원 재생을 시작하지 못했습니다. 다시 시도해 주세요.')}}
        finally{clearTimeout(timer);s.playPending=false}
    }
    async toggleAudio(feedback=false){
        if(this.autoJob){this.stopAuto('자동 복구를 중단했습니다.');return}
        if(this.audioTransition)return;
        const s=this.session;
        if(s&&s.identity===playbackIdentity(this.state().current)){
            if(s.terminal){if(s.terminal==='ended')return this.advanceAudio(true);return this.finishAudioError(s)}
            if(!s.audio.paused){this.cancelCrossfade();s.audio.pause();this.syncAudioUI();if(feedback)this.showCoverFeedback();return}
            return this.playSession(feedback);
        }
        if(this.state().current)return this.restoreCurrentAudio(this.state().current,feedback);
        return this.startAudio(this.state().cycle?.status==='ended'?null:this.displayTrack(),feedback);
    }
    select(track){
        this.stopAuto();
        if(track.audio_available===false){this.openSongEditor(track.song_id);return}
        if(this.audioTransition)return;
        const s=this.session;
        if(s&&track.song_id===this.state().current?.song_id&&!s.terminal){this.seekAudio(0);return this.playSession()}
        if(!s&&track.song_id===this.state().current?.song_id)return this.restoreCurrentAudio(this.state().current,false,{reset:true});
        return this.startAudio(track);
    }
    async transport(action,{natural=false}={}){
        const j=natural?(this.autoJob||this.beginAuto(this.session)):null;
        if(this.audioTransition){if(j)this.retryAuto(j);return false}
        if(!this.canQueueWrite()){
            if(j)this.retryAuto(j);else this.error('최신 서버 상태를 확인할 수 없거나 다른 요청을 처리 중입니다.');
            return false;
        }
        // 이미 재생 중인 곡 인계에만 표시를 유지하고, 종료/실패 시 반드시 해제한다.
        this.safariPlayFailed=false;
        this.playbackDisplayHold=!!this.playbackDisplayActive();
        if(this.session)this.session.naturalDisplayPending=false;
        this.audioTransition=true;this.queueWriteBusy=true;let success=false;
        try{
            if(j)j.failure=null;
            await action();
            if(j&&this.autoJob!==j)return false;
            if(j?.failure)throw j.failure;
            success=!this.safariPlayFailed;this.statusFailures=0;this.scheduleStatusRefresh();
            if(j)this.completeAuto(j);
        }
        catch(error){
            this.playbackDisplayHold=false;
            if(j){
                if(error.committed)j.committed=true;
                this.retryAuto(j,error);
                return false;
            }
            if(error.committed||error.outcomeUnknown){this.queueUncertain=true;this.addUncertain=true;this.panelUncertain=true;this.discardSession();this.scheduleStatusRefresh(true)}
            if(!this.provider.stale&&this.provider.initialized)this.applyServerState(this.provider.state());
            this.error(error.message||'재생 제어에 실패했습니다.');
        }finally{
            this.playbackDisplayHold=false;
            this.audioTransition=false;this.queueWriteBusy=false;this.syncAudioUI();this.addFormUpdate?.();
            if($('modal').open&&this.panel!=='add')this.renderPanel();
        }
        return success;
    }
    async startAudio(track,feedback=false){
        if(!this.audioTransition)this.cancelCrossfade();
        return this.transport(async()=>{
            let prepared=null;
            try{
                // 기존 오디오 객체가 없는 경우에도 최신 상태와 identity를 확인하고 정상 선택 API를 사용한다.
                if(this.state().current&&!this.session)await this.refreshDetachedCurrent(playbackIdentity(this.state().current));
                const state=this.state();const mode=state.settings.selected_mode;
                if(track)prepared=await this.acquireInitialAudio(track,mode);
                else this.cancelInitialAudio();
                if(!this.provider.managed)this.applyServerState((await this.provider.settings({},this.provider.context(false))).state);
                const latest=this.state();const target=track&&this.queueRows(latest).find(t=>t.song_id===track.song_id&&t.audio_available!==false);
                if(track&&!target)throw new Error('선택한 곡이 대기열에서 변경되었습니다. 다시 선택해 주세요.');
                if(!target&&!latest.members.some(t=>t.audio_available!==false))throw new Error('재생할 곡이 없습니다.');
                const result=target?await this.provider.select(target,this.provider.context()):await this.provider.restart(this.provider.context());
                await this.acceptAudioResult(result,prepared,feedback);prepared=null;
            }finally{if(prepared&&prepared!==this.session)releaseAudio(prepared.audio)}
        });
    }
    async removeCurrentTrack(track){
        this.stopAuto();
        // 기존 전환 잠금과 오류 복구 정책을 그대로 사용한다.
        return this.transport(async()=>{
            if(playbackIdentity(this.state().current)!==playbackIdentity(track))throw new Error('현재곡이 변경되었습니다. 다시 조작해 주세요.');
            const context=this.provider.context();
            const s=this.session,f=this.crossfade;
            const wasPlaying=!!s&&!s.terminal&&(!s.audio.paused||(f?.phase==='fading'&&f.tailAt!=null));
            // 수동 다음곡과 동일하게 기존 페이드 예약을 취소한다. 새로운 페이드 정책은 추가하지 않는다.
            this.cancelCrossfade();
            const result=await this.provider.removeCurrent(track,context);
            // 제거는 서버에서 확정되었으므로 다음 음원 준비 실패로 제거를 되돌리지 않는다.
            await this.acceptAudioResult(result,null,false,{play:wasPlaying});
        });
    }
    async acceptAudioResult(result,prepared,feedback=false,{play=true,transitionFrom=null}={}){
        const track=result.state.current,j=this.autoJob;
        // 자연 곡 전환이 확정된 최초의 목록 갱신에만 효과를 허용한다.
        this.queueTransitionFrom=transitionFrom;
        try{this.applyServerState(result.state)}finally{this.queueTransitionFrom=null}
        if(!track){if(prepared)releaseAudio(prepared.audio);this.discardSession();this.renderCurrent();this.renderQueue();return}
        try{
            if(!prepared||prepared.songId!==track.song_id||prepared.mode!==track.playback_mode||JSON.stringify(prepared.ranges)!==JSON.stringify(audioRanges(track,track.playback_mode,prepared.audio.duration).ranges)){if(prepared)releaseAudio(prepared.audio);prepared=await this.prepareAudio(track,track.playback_mode,{signal:j?.controller.signal})}
            if(j&&this.autoJob!==j){releaseAudio(prepared.audio);return}
            this.attachAudio(prepared,track);if(play)await this.playSession(feedback);
        }catch(error){
            if(prepared&&prepared!==this.session)releaseAudio(prepared.audio);
            if(j)throw error;
            // 전환 후 실제 음원 준비에 실패한 항목은 정상 재생으로 기록하지 않는다.
            if(playbackIdentity(this.state().current)===playbackIdentity(track)&&!this.provider.stale){this.applyServerState((await this.provider.finishInterrupted(this.provider.context(),{confirmed:true})).state)}
            throw error;
        }
    }
    async previousAudio(){
        this.stopAuto();
        if(!this.audioTransition)this.cancelCrossfade();
        const s=this.session,current=this.state().current;
        const elapsed=s?this.elapsedAudio(s):readPlaybackCheckpoint(current);
        if(s&&!s.terminal&&elapsed>3){this.seekAudio(0);return}
        if(!s&&current&&elapsed>3)return this.restoreCurrentAudio(current,false,{reset:true,play:false});
        return this.transport(async()=>{
            if(current&&!s)await this.refreshDetachedCurrent(playbackIdentity(current));
            if(!this.provider.managed){if(s)this.seekAudio(0);return}
            const state=this.state();const sid=state.navigation?.previous_song_id;
            const target=sid&&state.members.find(t=>t.song_id===sid);let prepared=null;
            try{
                if(target)prepared=await this.prepareAudio(target,state.settings.selected_mode);
                const result=await this.provider.previous(this.provider.context(),{elapsedSeconds:elapsed});
                if(result.seekToStart&&s&&!s.terminal){this.applyServerState(result.state);this.seekAudio(0,{duringTransition:true});return}
                if(result.seekToStart&&!s&&result.state.current){
                    this.applyServerState(result.state);const t=result.state.current;
                    if(prepared)releaseAudio(prepared.audio);prepared=await this.prepareAudio(t,t.playback_mode);
                    await this.refreshDetachedCurrent(playbackIdentity(t));this.attachAudio(prepared,t);prepared=null;return;
                }
                if(!result.state.current){this.applyServerState(result.state);return}
                await this.acceptAudioResult(result,prepared);prepared=null;
            }finally{if(prepared&&prepared!==this.session)releaseAudio(prepared.audio)}
        });
    }
    async advanceAudio(natural=false){
        if(!natural)this.stopAuto();
        if(!this.audioTransition)this.cancelCrossfade();
        const s=this.session,current=this.state().current;
        if(natural&&(!s||s.terminal!=='ended'))return false;
        const j=natural?this.beginAuto(s):null;
        if(natural)s.naturalDisplayPending=this.hasNaturalSuccessor()&&this.canQueueWrite()&&!this.audioTransition;
        return this.transport(async()=>{
            let prepared=null;
            try{
                if(current&&!s)await this.refreshDetachedCurrent(playbackIdentity(current));
                if(!this.provider.managed)this.applyServerState((await this.provider.settings({},this.provider.context(false))).state);
                const state=this.state(),mode=state.settings.selected_mode;
                const repeat=natural&&mode==='C'&&state.settings.repeat_mode==='one'&&state.current?.playback_mode==='C'&&state.members.some(t=>t.song_id===state.current.song_id);
                const forward=state.navigation?.forward_song_id;
                const candidate=repeat?state.current:forward?state.members.find(t=>t.song_id===forward):state.waiting[0];
                const retain=natural&&this.safariContinuity&&this.session===s;
                if(candidate&&!retain)prepared=await this.prepareAudio(candidate,mode,{signal:j?.controller.signal});
                const waiting=candidate&&state.waiting.find(t=>t.song_id===candidate.song_id);
                // 예약 가능한 대기곡의 identity를 함께 제출한다. 새 주기는 서버가 결정한다.
                const reservation=waiting?this.provider.reserve(waiting):undefined;
                const result=j?await this.requestAutoNext(j,candidate,reservation):await this.provider.next(this.provider.context(),{natural,reservation});
                if(retain)return this.safariAdvance(s,result);
                await this.acceptAudioResult(result,prepared,false,{transitionFrom:natural?current?.song_id:null});prepared=null;
            }finally{if(prepared&&prepared!==this.session)releaseAudio(prepared.audio)}
        },{natural});
    }
    // STEP 10-5-1: 기존 HTMLAudioElement 재생 경로를 유지하는 2음원 중첩 엔진.
    // Auto의 실제 다운비트 계산과 정밀 예약, B 내부 구간 페이드는 후속 단계에서 적용한다.
    fadeDuration(){return this.auto?2:Math.max(.5,Math.min(7,Number(this.fade)||2))}
    fadeCandidate(state=null){
        const s=this.session;if(!s||s.fallback||!['A','B'].includes(s.mode))return null;
        // 페이드 예약에 필요한 현재곡과 예정곡만 조회한다. 명시적으로 전달된 상태는 그대로 사용한다.
        state=state||(this.provider.transitionState?.()??this.state());const mode=state.settings?.selected_mode;
        if(!['A','B'].includes(mode)||s.identity!==playbackIdentity(state.current))return null;
        const forward=state.navigation?.forward_song_id;
        const target=forward?state.waiting.find(t=>t.song_id===forward):state.waiting[0];
        if(!target||target.audio_available===false||!target.playback_modes?.[mode]?.length)return null;
        return {target,mode,key:JSON.stringify([s.identity,playbackIdentity(target),mode,target.playback_modes[mode]])};
    }
    cancelCrossfade(failed=false){
        const f=this.crossfade;if(!f)return;
        this.crossfade=null;
        if(failed)this.fadeFailedKey=f.key;
        f.controller.abort();
        if(f.prepared&&f.prepared!==this.session)releaseAudio(f.prepared.audio);
        if(this.session)this.setAudioVolume(this.session.audio);
    }
    async preloadCrossfade(candidate){
        const f={...candidate,controller:new AbortController(),phase:'loading',prepared:null,outGain:1,inGain:0};
        this.crossfade=f;
        try{
            const p=await this.prepareAudio(candidate.target,candidate.mode,{signal:f.controller.signal});
            if(this.crossfade!==f){releaseAudio(p.audio);return}
            f.prepared=p;
            // 음량 제어가 지원되지 않는 환경에서는 두 곡의 최대 음량 중첩을 방지한다.
            p.audio.volume=.25;
            if(p.fallback||Math.abs(p.audio.volume-.25)>.01){this.cancelCrossfade(true);return}
            this.setAudioVolume(p.audio,0);f.phase='ready';
        }catch(error){if(this.crossfade===f)this.cancelCrossfade(true)}
    }
    async beginCrossfade(f){
        if(this.crossfade!==f||f.phase!=='ready')return;
        f.phase='checking';
        try{
            // 미리 받은 스냅샷만으로 전환하지 않는다. 최신 후보 및 분석 구간을 다시 확인한다.
            const latest=await this.provider.refresh();this.applyServerState(latest);
            const s=this.session;
            if(this.crossfade!==f)return;
            if(!s||s.audio.paused||s.audio.seeking||s.terminal||!this.canQueueWrite()||this.fadeCandidate(latest)?.key!==f.key){this.cancelCrossfade();return}
            const remaining=s.ranges[s.index].end-s.audio.currentTime;
            const cap=Math.min(this.fadeDuration(),f.prepared.ranges[0].end-f.prepared.ranges[0].start-.1);
            if(remaining<.15||cap<.15){this.cancelCrossfade(true);return}
            if(remaining>cap+.06){f.phase='ready';return}
            f.phase='starting';
            // 다음 음원은 무음에서 시작한다. 재생 거부 시 기존 자연 전환을 유지한다.
            this.setAudioVolume(f.prepared.audio,0);
            await f.prepared.audio.play();
            if(this.crossfade!==f){releaseAudio(f.prepared.audio);return}
            const left=s.ranges[s.index].end-s.audio.currentTime;
            if(this.session!==s||s.audio.paused||left<.1||this.fadeCandidate()?.key!==f.key){this.cancelCrossfade(true);return}
            f.start=s.audio.currentTime;f.end=s.ranges[s.index].end;f.inStart=f.prepared.audio.currentTime;f.phase='fading';
        }catch(error){if(this.crossfade===f)this.cancelCrossfade(true)}
    }
    crossfadeTick(s){
        const candidate=this.fadeCandidate(),f=this.crossfade;
        if(f&&(f.key!==candidate?.key||this.provider.stale||this.queueUncertain||this.addUncertain||this.panelUncertain||s.audio.paused||s.audio.seeking||this.audioTransition||this.pendingSettings?.length))this.cancelCrossfade();
        if(!candidate||s.audio.paused||s.audio.seeking||this.audioTransition||s.index!==s.ranges.length-1||this.provider.stale)return;
        const remaining=s.ranges[s.index].end-s.audio.currentTime;
        if(!this.crossfade){
            if(remaining>0.2&&remaining<=this.fadeDuration()+8&&this.fadeFailedKey!==candidate.key&&this.canQueueWrite())this.preloadCrossfade(candidate);
            return;
        }
        const active=this.crossfade;
        if(active.phase==='ready'&&this.canQueueWrite()){
            const length=Math.min(this.fadeDuration(),active.prepared.ranges[0].end-active.prepared.ranges[0].start-.1);
            if(remaining<=length+.05&&remaining>.15)this.beginCrossfade(active);
        }else if(active.phase==='fading'){
            const next=active.prepared.audio;
            // 버퍼링·오류·구간 초과가 발생하면 중첩을 취소하고 기존 곡을 유지한다.
            if(next.paused||next.error||next.seeking||next.readyState<2||next.currentTime>=active.prepared.ranges[0].end-.03){this.cancelCrossfade(true);return}
            const p=Math.max(0,Math.min(1,(s.audio.currentTime-active.start)/(active.end-active.start)));
            // 음량과 화면 진행률을 독립적으로 유지한다.
            const g=equalPowerGains(p);
            active.progress=p;active.outGain=g.out;active.inGain=g.in;
            this.setAudioVolume(s.audio,active.outGain);this.setAudioVolume(next,active.inGain);
        }
    }
    async commitCrossfade(s,f){
        // DB는 중첩 종료 시점에 한 번만 전환한다. 전환 요청 실패 시 다음 음원을 폐기한다.
        this.crossfade=null;
        const p=f.prepared;this.committingAudio=p;
        // 서버 응답이 늦더라도 분석 구간 밖의 음원을 재생하지 않는다.
        const guard=()=>{if(this.session!==p&&p.audio.currentTime>=p.ranges[0].end-.03){p.audio.pause();p.audio.currentTime=Math.max(p.ranges[0].start,p.ranges[0].end-.04)}};
        const guardTimer=setInterval(guard,30);p.audio.addEventListener('timeupdate',guard);
        s.terminal='ended';setPlaybackCheckpoint(this.state().current,0);s.audio.pause();
        this.setAudioVolume(p.audio);this.syncAudioUI();
        const ok=await this.transport(async()=>{
            const candidate=this.fadeCandidate();
            if(candidate?.key!==f.key)throw new Error('예정곡이 변경되었습니다. 재생 버튼을 눌러 계속해 주세요.');
            const reservation=this.provider.reserve(candidate.target);
            const result=await this.requestAutoNext(this.autoJob,candidate.target,reservation);
            await this.acceptAudioResult(result,p,false,{transitionFrom:this.queueFadeHandled===f?null:s.songId});
        },{natural:true});
        clearInterval(guardTimer);p.audio.removeEventListener('timeupdate',guard);this.committingAudio=null;
        if(this.session!==p){releaseAudio(p.audio);this.renderProgress()}
        if(!ok&&this.session===s){this.setAudioVolume(s.audio);this.syncAudioUI()}
        else this.renderPlaying();
    }
    mediaTick(ended=false){
        const s=this.session;if(!s||s.terminal)return;
        if(!s.audio.paused||ended){
            const range=s.ranges[s.index];
            if(ended||(!s.audio.seeking&&s.audio.currentTime>=range.end)){
                if(s.index+1<s.ranges.length){
                    if(s.mode==='B')recordHighlightJoin('direct-skip',s,null,s.highlightFailedIndex===s.index?'fade-failed':s.highlightPlan?'fade-not-completed':'no-plan');
                    s.index++;s.audio.currentTime=s.ranges[s.index].start;if(ended)this.playSession();
                }
                else{
                    const f=this.crossfade;
                    if(f?.phase==='fading'&&!f.prepared.audio.paused&&!f.prepared.audio.error&&f.prepared.audio.currentTime<f.prepared.ranges[0].end&&this.fadeCandidate()?.key===f.key&&this.canQueueWrite()&&!this.audioTransition){this.commitCrossfade(s,f);return}
                    this.cancelCrossfade();setPlaybackCheckpoint(this.state().current,0);
                    // 정상 자동 인계에서만 종료 이벤트와 전환 요청 사이의 표시 공백을 막는다.
                    s.naturalDisplayPending=this.hasNaturalSuccessor()&&this.canQueueWrite()&&!this.audioTransition;
                    s.terminal='ended';s.audio.pause();this.syncAudioUI();this.scheduleNaturalEnd(s);return;
                }
            }
            this.crossfadeTick(s);this.renderProgress();this.savePlaybackCheckpoint();
        }else if(this.crossfade)this.cancelCrossfade();
    }
    scheduleNaturalEnd(s){
        if(this.session!==s||s.terminal!=='ended')return;
        if(this.autoJob)return;
        if(!this.canQueueWrite()||this.audioTransition){
            s.naturalDisplayPending=false;this.renderPlaying();this.retryAuto(this.beginAuto(s));return;
        }
        this.advanceAudio(true);
    }
    finishAudioError(s){
        if(this.session!==s||s.terminal!=='error')return;
        if(!this.canQueueWrite()||this.audioTransition){if(!this.provider.stale&&!this.queueUncertain&&!this.addUncertain&&!this.panelUncertain)this.terminalTimer=setTimeout(()=>this.finishAudioError(s),100);return}
        return this.transport(async()=>{if(s.identity===playbackIdentity(this.state().current)){const result=await this.provider.finishInterrupted(this.provider.context(),{confirmed:true});this.applyServerState(result.state)}});
    }
}

// STEP 14-2: 음량과 화면 진행률을 분리하고 두 전환에서 등전력 이득을 공유한다.
function equalPowerGains(progress){
    const p=Math.max(0,Math.min(1,progress));
    if(p===0)return {out:1,in:0};
    if(p===1)return {out:0,in:1};
    const theta=p*Math.PI/2;
    return {out:Math.cos(theta),in:Math.sin(theta)};
}

// STEP 10-5-2A: 오디오 엔진에 읽기 전용 화면 효과만 추가한다.
class ChristmasPlayerVisualView extends ChristmasPlayerAudioBase {
    clearCoverBlend(){
        const v=this.coverBlend;if(!v)return;
        this.coverBlend=null;
        const state=this.covers?.states.get(v.layer);
        if(state){clearTimeout(state.retryTimer);state.controller?.abort();this.covers.states.delete(v.layer)}
        v.layer.remove();
        const track=this.displayTrack();
        $('songTitle').style.opacity='';$('songArtist').style.opacity='';
        setSongTitle(track?.title||'재생할 곡이 없습니다',track?.song_id??null);$('songArtist').textContent=track?.artist||'';
    }
    updateCoverBlend(){
        const f=this.crossfade;
        if(!f){if(!this.committingAudio)this.clearCoverBlend();return}
        if(!this.coverBlend||this.coverBlend.fade!==f){
            this.clearCoverBlend();
            const host=$('cover'),layer=create('span','crossfade-cover-layer');
            layer.setAttribute('aria-hidden','true');
            if(getComputedStyle(host).position==='static')host.style.position='relative';
            Object.assign(layer.style,{position:'absolute',inset:'0',borderRadius:'inherit',overflow:'hidden',pointerEvents:'none',opacity:'0',display:'block',zIndex:'1'});
            host.append(layer);this.coverBlend={fade:f,layer,outTrack:this.displayTrack()};
            // 이미지 조회가 오디오 재생을 기다리게 하지 않는다.
            this.covers?.show(layer,f.target);
        }
        const v=this.coverBlend;
        const p=f.phase==='fading'?Math.max(0,Math.min(1,f.progress??f.inGain)):0;
        v.layer.style.opacity=String(v.layer.querySelector('.server-cover-image')?p:0);
        if(p>0){
            const track=p<.5?v.outTrack:f.target;
            const opacity=String(Math.abs(1-2*p));
            const title=track?.title||'재생할 곡이 없습니다',artist=track?.artist||'';
            setSongTitle(title,track?.song_id??null);
            if($('songArtist').textContent!==artist)$('songArtist').textContent=artist;
            $('songTitle').style.opacity=opacity;$('songArtist').style.opacity=opacity;
        }
    }
    renderCurrent(){
        // 이미 준비된 커버를 인계해 재조회 및 깜빡임을 피한다.
        try{
        const v=this.coverBlend,track=v?this.displayTrack():null;
        if(v&&!this.crossfade&&track?.song_id===v.fade.target.song_id&&this.committingAudio===v.fade.prepared){
            const host=$('cover'),image=v.layer.querySelector('.server-cover-image'),state=this.covers?.states.get(v.layer);
            if(image&&state?.path===track.cover_url){
                const old=this.covers.states.get(host);clearTimeout(old?.retryTimer);old?.controller?.abort();
                host.querySelector(':scope > .server-cover-image')?.remove();host.append(image);
                this.covers.states.set(host,{path:state.path,retries:0,retryTimer:null,controller:null});
            }
            this.clearCoverBlend();
        }
        }catch(error){try{this.clearCoverBlend()}catch(_){/* 화면 실패로 재생을 중단하지 않는다. */}}
        super.renderCurrent();
        if(this.crossfade||this.coverBlend)this.safeCoverBlend();
    }
    safeCoverBlend(){
        // 화면 오류가 기존 오디오 엔진으로 전파되지 않도록 격리한다.
        try{this.updateCoverBlend()}catch(error){try{this.clearCoverBlend()}catch(_){/* 재생에는 영향 없음 */}}
    }
    cancelCrossfade(failed=false){
        super.cancelCrossfade(failed);
        if(!this.committingAudio){
            this.queueFadeVisual?.cleanup();
            this.queueFadeHandled=null;
            this.safeCoverBlend();
        }
    }
    async commitCrossfade(s,f){
        // 서버 응답을 기다리는 동안 마지막 표시 상태를 유지한다. 실제 DOM 변경 시 효과만 정리한다.
        if(this.queueFadeVisual?.fade===f)this.safeQueueFade(f,1);
        try{return await super.commitCrossfade(s,f)}
        finally{
            // 전환 실패 또는 예상과 다른 서버 결과에서도 임시 표시가 남지 않게 한다.
            if(this.queueFadeVisual?.fade===f)this.queueFadeVisual.cleanup();
            if(this.queueFadeHandled===f)this.queueFadeHandled=null;
        }
    }
    mediaTick(ended=false){
        super.mediaTick(ended);
        // 서버 확정 중 기존 세션이 종료되어도 수신 음원의 실제 위치 표시를 이어 간다.
        if(this.committingAudio&&this.committingAudio!==this.session&&this.incomingTimelineSession())this.renderProgress();
        if(this.crossfade||this.coverBlend)this.safeCoverBlend();
        const f=this.crossfade;
        if(f?.phase==='fading')this.safeQueueFade(f,f.progress??f.inGain);
        else if(!this.committingAudio)this.queueFadeVisual?.cleanup();
    }
}

// STEP 10-5-2B: 동일 곡 내부의 잘린 구간에만 별도의 전환 계획을 생성한다.
function highlightJoinCap(track,a,b,auto,manual){
    const structure=track?.analysis?.structure||{},d=structure.downbeats;
    const ordered=x=>Array.isArray(x)&&x.every((t,i)=>Number.isFinite(t)&&t>=0&&(!i||t>x[i-1]));
    if(!ordered(d)||d.length<3||!a||!b||b.start-a.end<.6)return null;
    // 실제 경계 부근의 연속 두 마디를 사용한다. 박자표를 4/4로 가정하지 않는다.
    const span=(time,forward)=>{
        let best=null;
        for(let i=0;i+2<d.length;i++){
            const x=d[i+1]-d[i],y=d[i+2]-d[i+1];
            if(x<.4||x>8||y<.4||y>8)continue;
            const distance=Math.abs((forward?d[i]:d[i+2])-time);
            if(!best||distance<best.distance)best={distance,length:x+y};
        }
        return best&&best.distance<=Math.min(3,best.length/2)?best.length:0;
    };
    const cap=Math.min(span(a.end,true),span(b.start,false),(b.start-a.end)/2,auto?Infinity:Math.max(.5,Math.min(7,Number(manual)||2)));
    return cap>=.3?cap:null;
}
function planHighlightJoin(track,a,b,auto,manual){
    const cap=highlightJoinCap(track,a,b,auto,manual);
    if(cap===null)return null;
    const structure=track?.analysis?.structure||{},d=structure.downbeats;
    const ordered=x=>Array.isArray(x)&&x.every((t,i)=>Number.isFinite(t)&&t>=0&&(!i||t>x[i-1]));
    const beats=structure.beats,positions=structure.beat_positions;
    const grid=ordered(beats)&&Array.isArray(positions)&&beats.length===positions.length?beats.map((t,i)=>({t,beat:positions[i]})):d.map(t=>({t,beat:1}));
    // 대응하는 정박 또는 같은 마디 내 박의 위치가 실제로 일치하는 길이를 찾는다.
    const left=grid.filter(x=>x.t>=a.end-.001&&x.t<=a.end+cap+.001&&Number.isInteger(x.beat)&&x.beat>0);
    const right=grid.filter(x=>x.t>=b.start-cap-.001&&x.t<=b.start+.001&&Number.isInteger(x.beat)&&x.beat>0);
    let best=null;
    for(const x of left)for(const y of right){
        if(x.beat!==y.beat)continue;
        const u=x.t-a.end,v=b.start-y.t,aligned=u+v,length=Math.min(cap,aligned);
        // 분석값은 소수점 두 자리로 반올림되어 있다. 80ms 이내 편차만 허용한다.
        if(length<.3||aligned>cap+.08||length<cap*.65||u<.08||v<.08||u>length||v>length)continue;
        const center=Math.abs(u-v)/2;
        if(center>length*.3)continue;
        const score=(cap-length)*2+center+Math.abs(aligned-length)*5+(x.beat===1?0:.15);
        if(!best||score<best.score)best={length,score,outStart:a.end,outEnd:a.end+length,inStart:b.start-length,inEnd:b.start,beat:x.beat,outBeat:x.t,inBeat:y.t};
    }
    if(best)return best;
    // 수동 길이가 정박과 맞지 않으면 두 마디 여유 범위 안에서 시간 기반으로만 중첩한다.
    // 자동 모드에서는 맞는 박이 없을 때 기존 구간 이동을 사용한다.
    return auto?null:{length:cap,outStart:a.end,outEnd:a.end+cap,inStart:b.start-cap,inEnd:b.start,beat:null};
}
// STEP 27-3: 내부 구간 전환의 진단은 메모리에만 보존하며 재생을 기다리게 하지 않는다.
const highlightDiagnostics=[];
function recordHighlightJoin(type,s,f=null,reason=''){
    try{
        const a=s?.audio,b=f?.prepared?.audio;
        highlightDiagnostics.push({at:new Date().toISOString(),type,reason,songId:s?.songId??null,
            title:s?.highlightTrack?.title??null,artist:s?.highlightTrack?.artist??null,index:s?.index??null,
            range:s?.ranges?.[s.index]??null,nextRange:s?.ranges?.[s.index+1]??null,plan:f?.plan??s?.highlightPlan??null,
            phase:f?.phase??null,outTime:a?.currentTime??null,inTime:b?.currentTime??null,
            outReady:a?.readyState??null,inReady:b?.readyState??null,outSeeking:a?.seeking??null,inSeeking:b?.seeking??null,
            outPaused:a?.paused??null,inPaused:b?.paused??null,progress:f?.progress??null});
        if(highlightDiagnostics.length>240)highlightDiagnostics.shift();
    }catch(error){/* 진단 실패를 재생에 전파하지 않는다. */}
}
window.ChristmasPlayerHighlightDiagnostics=Object.freeze({
    read:()=>JSON.parse(JSON.stringify(highlightDiagnostics)),
    download:()=>{
        const blob=new Blob([JSON.stringify(highlightDiagnostics,null,2)],{type:'application/json'});
        const url=URL.createObjectURL(blob),a=document.createElement('a');
        a.href=url;a.download='highlight_diagnostics.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    }
});
// 개발 07-02-1: 곡 내 전환에서도 초기 시계 지연과 지속적인 재생 장애를 구분한다.
const HIGHLIGHT_STARTUP_MS=650,HIGHLIGHT_STALL_MS=650;
const HIGHLIGHT_SOFT_DRIFT=.25,HIGHLIGHT_HARD_DRIFT=.65,HIGHLIGHT_DRIFT_HOLD_MS=250;
// 짧은 페이드에서도 최소 절반의 중첩 시간을 남긴다.
const highlightStartLateLimit=plan=>Math.min(HIGHLIGHT_HARD_DRIFT,plan.length/2);
// 실제 인계는 계획 범위 안에서만 허용한다. 짧은 페이드의 위치 허용 범위는 제한한다.
const highlightHandoffMin=(plan,nextRange)=>Math.max(plan.inStart,nextRange.start-.25,
    plan.inEnd-Math.max(.25,Math.min(HIGHLIGHT_HARD_DRIFT,plan.length/2)));

// 표시와 배속 적용을 분리한다. 조작 중에는 목표값만 갱신한다.
function bindOriginalTempo(view){
    const dock=$('tempoDock'),toggle=$('tempoSwitch'),dial=$('tempoDial');
    if(!dock||typeof ChristmasBpmEngine==='undefined')return;
    const info=dock.parentElement,engine=ChristmasBpmEngine,source=$('tempoDetail'),sourceButton=$('tempoSource');
    const reduce=matchMedia('(prefers-reduced-motion: reduce)');
    let minTarget=80,maxTarget=220;
    const clamp=n=>Math.min(maxTarget,Math.max(minTarget,Math.round(n)));
    let enabled=false,active=false,target=null,reference=null,session,track;
    let shown=null,drag=null,frame=0,coast=0,timer=0,pending=false,sum=0,last=0;
    // 원곡으로 복귀할 때 화면의 반올림된 값과 실제 원속도가 일치하도록 한다.
    function plannedRate(value){
        if(!reference||value===Math.round(reference))return 1;
        if(value>=80&&value<=220)return engine.plan(reference,value,{enabled:true,factor:1}).rate;
        // 80 미만 또는 220 초과 원곡으로의 복귀에도 기존 배속 한계를 지킨다.
        return Math.max(engine.limits.minRate,Math.min(engine.limits.maxRate,value/reference));
    }
    function paint(){
        frame=0;
        if(!active)return;
        const value=target??160;
        if(shown!==value){
            const direction=Math.sign(value-shown);
            const reel=$('tempoReel');
            $('tempoAbove').textContent=value<maxTarget?value+1:'';
            $('tempoNumber').textContent=value;
            $('tempoBelow').textContent=value>minTarget?value-1:'';
            reel.getAnimations?.().forEach(a=>a.cancel());
            if(shown!==null&&!reduce.matches&&reel.animate){
                reel.animate([{transform:'translateY('+-direction*33.333+'%)'},{transform:'translateY(0)'}],
                    {duration:145,easing:'cubic-bezier(.2,.65,.26,1)'});
            }
            shown=value;
            dial.setAttribute('aria-valuenow',value);
            dial.setAttribute('aria-valuetext','목표 '+value+' BPM');
            dial.title='목표 '+value+' BPM · 휠 또는 위아래 드래그';
        }
        // 원곡 박자를 고정하여 목표값이 증가할 때 바늘 및 배속이 역전되지 않도록 한다.
        const rate=plannedRate(value);
        // 배속 한계에 해당하는 끝 칸과 글자만 함께 강조한다.
        if(rate<=engine.limits.minRate+1e-9)toggle.dataset.limit='low';
        else if(rate>=engine.limits.maxRate-1e-9)toggle.dataset.limit='high';
        else delete toggle.dataset.limit;
        const span=rate<1?1-engine.limits.minRate:engine.limits.maxRate-1;
        $('tempoPointer').style.transform='rotate('+(90*(rate-1)/span)+'deg)';
    }
    function commit(){
        clearTimeout(timer);timer=0;pending=false;
        if(!active||!session||session!==view.session||session.mode!=='C'||session.terminal||session.audio.ended)return;
        const audio=session.audio;
        const key=['preservesPitch','webkitPreservesPitch','mozPreservesPitch'].find(k=>k in audio);
        const rate=plannedRate(target??160);
        try{
            if(!key)throw Error();
            if(!audio[key])audio[key]=true;
            if(!audio[key])throw Error();
            if(Math.abs(audio.playbackRate-rate)>1e-7)audio.playbackRate=rate;
            session.tempoManaged=true;
        }catch{
            audio.playbackRate=1;
            dial.title+=' · 원속도 유지';
            delete toggle.dataset.limit;
            $('tempoPointer').style.transform='rotate(0deg)';
        }
    }
    function stopMotion(){
        cancelAnimationFrame(coast);coast=0;
        clearTimeout(timer);timer=0;
        drag=null;
    }
    function sync(){
        const s=view.session,t=s?.highlightTrack??view.state().current;
        const visible=view.mode==='C',open=visible&&enabled;
        const changed=session!==s||track!==t;
        dock.hidden=!visible;
        info.classList.toggle('tempoVisible',visible);
        info.classList.toggle('tempoOpen',open);
        dial.hidden=sourceButton.hidden=!open;
        toggle.setAttribute('aria-pressed',String(open));
        if(!open||changed){
            $('tempoReel').getAnimations?.().forEach(a=>a.cancel());
            stopMotion();cancelAnimationFrame(frame);frame=0;pending=false;sum=0;
        }
        const opening=open&&!active;
        active=open;
        if(!open){
            shown=null;
            delete toggle.dataset.limit;
            $('tempoPointer').style.transform='rotate(0deg)';
            if(s?.mode==='C'&&s.tempoManaged){
                s.audio.playbackRate=1;s.tempoManaged=false;
            }
            return;
        }
        if(!changed&&!opening)return;
        session=s;track=t;
        const analyzed=t?engine.analyze(t,'C',s?.audio.duration??t.audio?.duration).referenceBpm:null;
        // 반올림 전 분석값으로 곡마다 한 번 환산한다. 목표값을 바꿔도 박자 기준은 고정한다.
        reference=analyzed!=null&&analyzed<=105?analyzed*2:analyzed;
        // 기본 조절 범위는 80~220이다. 예외 원곡과 이미 설정한 목표는 범위에 포함한다.
        const original=reference?Math.round(reference):null;
        minTarget=Math.min(80,original??80,target??80);
        maxTarget=Math.max(220,original??220,target??220);
        dial.setAttribute('aria-valuemin',minTarget);
        dial.setAttribute('aria-valuemax',maxTarget);
        if(target===null&&reference&&(!s||s.mode==='C'))target=clamp(reference);
        source.textContent=original??'—';
        sourceButton.disabled=!reference;
        sourceButton.title=reference?'원곡 '+original+' BPM으로 복귀':'원곡 BPM 분석 없음';
        sourceButton.setAttribute('aria-label',sourceButton.title);
        shown=null;
        paint();commit();
    }
    view.syncTempo=sync;
    function step(n){
        const next=clamp((target??160)+n);
        if(!active||next===(target??160))return false;
        target=next;pending=true;
        if(!frame)frame=requestAnimationFrame(paint);
        return true;
    }
    function settle(){
        clearTimeout(timer);
        if(pending)timer=setTimeout(commit,130);
    }
    // 원곡 수치를 누르면 이동 거리에 맞춰 다이얼을 돌린 뒤 실제 배속은 한 번만 적용한다.
    sourceButton.onclick=()=>{
        if(!active||!reference)return;
        stopMotion();
        const from=target??160,to=clamp(reference),distance=to-from;
        if(!distance||reduce.matches){
            if(distance){step(distance);cancelAnimationFrame(frame);paint()}
            commit();return;
        }
        const duration=Math.min(620,Math.max(320,180+Math.abs(distance)*8));
        let start=null;
        function rewind(now){
            if(start===null)start=now;
            const t=Math.min(1,Math.max(0,(now-start)/duration));
            const next=Math.round(from+distance*(2*t-t*t));
            if(next!==target)step(next-(target??160));
            if(t<1)coast=requestAnimationFrame(rewind);
            else{coast=0;cancelAnimationFrame(frame);paint();commit()}
        }
        coast=requestAnimationFrame(rewind);
    };
    toggle.onclick=()=>{enabled=!enabled;sync()};
    dock.addEventListener('keydown',e=>{
        if(e.key===' ')e.stopPropagation();
        if(!active||!['ArrowUp','ArrowDown'].includes(e.key))return;
        e.preventDefault();e.stopPropagation();
        stopMotion();step(e.key==='ArrowUp'?1:-1);settle();
    });
    dock.addEventListener('wheel',e=>{
        if(!active||e.ctrlKey||!e.deltaY)return;
        e.preventDefault();e.stopPropagation();
        stopMotion();
        if(e.timeStamp-last>180||sum*e.deltaY<0)sum=0;
        last=e.timeStamp;sum+=e.deltaMode?Math.sign(e.deltaY)*40:e.deltaY;
        if(Math.abs(sum)>=35){step(-Math.sign(sum));sum=0}
        settle();
    },{passive:false});
    dial.onpointerdown=e=>{
        if(!active||!e.isPrimary||e.button!==0)return;
        stopMotion();dial.setPointerCapture(e.pointerId);
        drag={id:e.pointerId,y:e.clientY,time:e.timeStamp,touch:e.pointerType==='touch',moved:false,samples:[{y:e.clientY,t:e.timeStamp}]};
    };
    // 최근 120ms의 손가락 이동을 속도로 환산한다. 아래로 밀면 큰 숫자가 내려온다.
    function recordMotion(d,e){
        const now=e.timeStamp,y=e.clientY;
        if(!Number.isFinite(now)||!Number.isFinite(y))return;
        d.samples.push({y,t:now});
        while(d.samples.length>2&&d.samples[1].t<now-120)d.samples.shift();
        d.time=now;
        const n=Math.trunc((y-d.y)/10);
        if(n){d.y+=n*10;d.moved=true;step(n)}
    }
    dial.onpointermove=e=>{
        const d=drag;
        if(!d||d.id!==e.pointerId)return;
        recordMotion(d,e);
    };
    function finish(e){
        const d=drag;
        if(!d||d.id!==e.pointerId)return;
        drag=null;
        // 정상적인 터치 종료에서만 관성을 계산한다. 멈춘 후 놓으면 관성이 없다.
        const canGlide=e.type==='pointerup'&&d.touch&&!reduce.matches&&
            e.timeStamp-d.time<=85;
        if(e.type==='pointerup')recordMotion(d,e);
        if(!canGlide||!d.moved){
            if(pending)commit();return;
        }
        const end=d.samples[d.samples.length-1],first=d.samples[0];
        const velocity=(end.y-first.y)/Math.max(8,end.t-first.t);
        // 이탈 속도(px/ms)에 비례하는 거리: 등감속 360ms의 이동량 / 10px.
        // 이례적으로 큰 이벤트 속도만 제한하고 목표 BPM 전체 범위를 넘지 않는다.
        const speed=Math.max(-3,Math.min(3,velocity));
        const duration=360;
        const extra=Math.round(speed*duration/2/10);
        if(!extra){if(pending)commit();return}
        let done=0;
        const start=performance.now();
        function glide(now){
            const t=Math.min(1,Math.max(0,(now-start)/duration));
            const next=Math.round(extra*(2*t-t*t));
            if(next!==done){
                const moved=step(next-done);done=next;
                if(!moved){coast=0;if(pending)commit();return}
            }
            if(t<1&&done!==extra)coast=requestAnimationFrame(glide);
            else{coast=0;if(pending)commit()}
        }
        coast=requestAnimationFrame(glide);
    }
    dial.onpointerup=dial.onpointercancel=dial.onlostpointercapture=finish;
    document.addEventListener('visibilitychange',()=>{
        if(document.hidden){stopMotion();if(pending)commit()}
    });
    sync();
}


class ChristmasPlayerAudioView extends ChristmasPlayerVisualView {
    attachAudio(prepared,track,options={}){
        prepared.highlightTrack=track;
        super.attachAudio(prepared,track,options);
        this.syncTempo?.();
    }
    highlightPlan(s){
        const key=JSON.stringify([s.index,this.auto,this.fade]);
        if(s.highlightPlanKey!==key){
            s.highlightPlanKey=key;s.highlightPlan=planHighlightJoin(s.highlightTrack,s.ranges[s.index],s.ranges[s.index+1],this.auto,this.fade);
        }
        return s.highlightPlan;
    }
    cancelHighlightJoin(failed=false,reason=''){
        const f=this.highlightJoin;if(!f)return;
        recordHighlightJoin('cancel',f.session,f,reason||(failed?'failed':'state-or-control'));
        this.highlightJoin=null;
        if(failed)f.session.highlightFailedIndex=f.index;
        f.controller.abort();
        if(f.prepared&&f.prepared.audio!==this.session?.audio)releaseAudio(f.prepared.audio);
        if(this.session===f.session)this.setAudioVolume(f.session.audio);
    }
    cancelCrossfade(failed=false){this.cancelHighlightJoin();super.cancelCrossfade(failed)}
    seekAudio(position,options={}){
        if(this.session)this.session.highlightFailedIndex=null;
        return super.seekAudio(position,options);
    }
    renderVolume(){
        super.renderVolume();const f=this.highlightJoin;
        if(f?.phase==='fading'){const g=equalPowerGains(f.progress);this.setAudioVolume(f.session.audio,g.out);this.setAudioVolume(f.prepared.audio,g.in)}
    }
    async prepareHighlightJoin(s,plan){
        const f={session:s,index:s.index,plan,phase:'loading',controller:new AbortController(),prepared:null,progress:0};
        this.highlightJoin=f;recordHighlightJoin('prepare',s,f);
        try{
            const track=s.highlightTrack;
            // 동일한 등록 음원에서 뒤쪽 여유 구간만 미리 준비한다. 서버 재생 상태는 변경하지 않는다.
            const preview={...track,playback_modes:{B:[{start:plan.inStart,end:s.ranges[s.index+1].end}]}};
            const p=await super.prepareAudio(preview,'B',{signal:f.controller.signal});
            if(this.highlightJoin!==f){releaseAudio(p.audio);return}
            f.prepared=p;p.audio.volume=.25;
            if(p.fallback||Math.abs(p.audio.volume-.25)>.01){this.cancelHighlightJoin(true,p.fallback?'fallback-ranges':'volume-unsupported');return}
            this.setAudioVolume(p.audio,0);f.phase='ready';recordHighlightJoin('ready',s,f);
        }catch(error){if(this.highlightJoin===f)this.cancelHighlightJoin(true,'prepare-error:'+String(error?.message||error).slice(0,180))}
    }
    async beginHighlightJoin(f){
        if(this.highlightJoin!==f||f.phase!=='ready')return;
        f.phase='starting';recordHighlightJoin('start-request',f.session,f);
        try{
            const audio=f.prepared.audio,startTime=audio.currentTime;
            this.setAudioVolume(audio,0);await audio.play();
            if(this.highlightJoin!==f){releaseAudio(audio);return}
            const s=f.session;
            if(this.session!==s||s.audio.paused||s.audio.seeking||s.audio.currentTime>f.plan.outStart+highlightStartLateLimit(f.plan)){this.cancelHighlightJoin(true,'start-state-or-late');return}
            f.startedAt=performance.now();f.incomingAdvanceAt=f.startedAt;
            f.incomingProgressTime=audio.currentTime;f.incomingAdvanced=audio.currentTime>startTime+.02;
            f.phase='fading';recordHighlightJoin('fade-start',s,f);
        }catch(error){if(this.highlightJoin===f)this.cancelHighlightJoin(true,'play-error:'+String(error?.message||error).slice(0,180))}
    }
    finishHighlightJoin(f){
        const s=f.session,p=f.prepared,track=this.state().current,nextRange=s.ranges[s.index+1];
        if(this.highlightJoin!==f||this.session!==s||s.index!==f.index||playbackIdentity(track)!==s.identity||
            !nextRange||p.audio.paused||p.audio.error||p.audio.ended||p.audio.seeking||p.audio.readyState<2||
            !Number.isFinite(p.audio.currentTime)||!f.incomingAdvanced||performance.now()-f.incomingAdvanceAt>=HIGHLIGHT_STALL_MS||
            p.audio.currentTime<highlightHandoffMin(f.plan,nextRange)||p.audio.currentTime>=nextRange.end){
            this.cancelHighlightJoin(true,'handoff-invalid');return false;
        }
        // 충분히 진행된 수신 음원은 재탐색하지 않고 실제 위치로 인계한다.
        // 계획된 경계와 다음 구간의 범위를 지키면서 초기 위치 지연만 완화한다.
        recordHighlightJoin('handoff',s,f,'delta-ms:'+Math.round((p.audio.currentTime-f.plan.inEnd)*1000));
        // STEP 27-3-1: 기존 객체의 pause/load 전에 다음 구간을 정상 음량으로 확보한다.
        this.setAudioVolume(p.audio,1);this.setAudioVolume(s.audio,0);
        // 마지막 표시 기준을 인계 전에 확정한다. 음량 및 객체 해제 순서는 STEP 27-3-1 그대로 유지한다.
        this.highlightDisplayPosition(s,this.elapsedAudio(s));
        this.highlightJoin=null;
        const handoffAt=performance.now();
        this.attachAudio({...s,audio:p.audio,index:s.index+1,terminal:false,playPending:false,highlightPlanKey:null,highlightFailedIndex:null},track,{internalHandoff:true});
        recordHighlightJoin('handoff-ui',s,f,'attach-ms:'+Math.round(performance.now()-handoffAt));
        return true;
    }
    highlightTick(s,ended){
        const retained=this.highlightJoin;
        if(retained?.seekRetained){
            // 탐색이 진행 중인 동안에만 준비 완료 음원을 폐기하지 않는다.
            if(s?.audio.seeking&&!ended&&!s.audio.paused&&!s.audio.error&&!s.terminal&&
                !this.audioTransition&&!this.crossfade&&retained.phase==='ready'&&
                retained.session===s&&retained.index===s.index&&retained.plan===this.highlightPlan(s))return true;
            delete retained.seekRetained;
        }
        // 최종 구간과 원곡/리믹스에는 기존 STEP 10-5-1 경로만 적용한다.
        if(!s||s.mode!=='B'||s.fallback||s.terminal||s.index>=s.ranges.length-1||ended||s.audio.paused||s.audio.seeking||this.audioTransition||this.crossfade){
            this.cancelHighlightJoin();return false;
        }
        const plan=this.highlightPlan(s),f=this.highlightJoin;
        if(f&&(f.session!==s||f.index!==s.index||f.plan!==plan)){this.cancelHighlightJoin();return false}
        if(!plan||s.highlightFailedIndex===s.index)return false;
        const now=s.audio.currentTime,remaining=plan.outStart-now;
        if(!f){if(remaining>.15&&remaining<=8)this.prepareHighlightJoin(s,plan);return false}
        if(f.phase==='loading'){
            if(remaining<=.035)this.cancelHighlightJoin(true,'prepare-late');
            return false;
        }
        if(f.phase==='ready'){
            if(remaining>.035)return false;
            if(now>plan.outStart+Math.min(.25,highlightStartLateLimit(plan))){this.cancelHighlightJoin(true,'fade-start-late');return false}
            this.beginHighlightJoin(f);this.renderProgress();return true;
        }
        if(f.phase==='starting'){
            if(now>plan.outStart+highlightStartLateLimit(plan)){this.cancelHighlightJoin(true,'play-start-late');return false}
            this.renderProgress();return true;
        }
        if(f.phase==='fading'){
            const audio=f.prepared.audio;
            const tickAt=performance.now();
            if(f.displayTickAt!=null&&tickAt-f.displayTickAt>150)recordHighlightJoin('timeline-tick-gap',s,f,Math.round(tickAt-f.displayTickAt)+'ms');
            f.displayTickAt=tickAt;
            if(audio.paused||audio.error||audio.seeking||audio.readyState<2||audio.ended){
                this.cancelHighlightJoin(true,audio.error?'incoming-error':audio.ended?'incoming-ended':audio.paused?'incoming-paused':audio.seeking?'incoming-seeking':'incoming-buffering');return false;
            }
            const time=audio.currentTime,nextRange=s.ranges[s.index+1];
            if(!Number.isFinite(time)||time>=nextRange.end){
                this.cancelHighlightJoin(true,'incoming-range-or-time-invalid');return false;
            }
            const age=tickAt-f.startedAt;
            if(time>f.incomingProgressTime+.02){
                f.incomingProgressTime=time;f.incomingAdvanceAt=tickAt;f.incomingAdvanced=true;
            }
            if(age>=HIGHLIGHT_STARTUP_MS&&tickAt-f.incomingAdvanceAt>=HIGHLIGHT_STALL_MS){
                this.cancelHighlightJoin(true,'incoming-stalled:'+Math.round(tickAt-f.incomingAdvanceAt)+'ms');return false;
            }
            const drift=(time-plan.inStart)-(now-plan.outStart),magnitude=Math.abs(drift);
            const delta=time-plan.inEnd;
            // 기존 250ms 실패 기준을 넘는 경우 진단만 남기며, 위치나 속도를 강제 변경하지 않는다.
            if(magnitude>HIGHLIGHT_SOFT_DRIFT&&!f.incomingDriftLogged){
                f.incomingDriftLogged=true;
                recordHighlightJoin('incoming-drift-tolerated',s,f,'drift-ms:'+Math.round(drift*1000)+
                    (age<HIGHLIGHT_STARTUP_MS?':startup':':monitoring'));
            }
            // 늦은 틱에서는 계획된 경계에 이미 도달한 정상 음원을 그대로 인계하는 기존 정책을 유지한다.
            const boundaryReady=Math.abs(delta)<=.25;
            if(now>=plan.outEnd&&boundaryReady){
                if(magnitude>HIGHLIGHT_SOFT_DRIFT)recordHighlightJoin('handoff-recovered',s,f,'end-drift-ms:'+Math.round(drift*1000));
                return this.finishHighlightJoin(f);
            }
            if(magnitude>HIGHLIGHT_SOFT_DRIFT&&now>=plan.outEnd-.15&&boundaryReady&&delta>=0){
                recordHighlightJoin('handoff-recovered',s,f,'early-drift-ms:'+Math.round(drift*1000));
                return this.finishHighlightJoin(f);
            }
            // 안정화 기간 이후 650ms 초과 오차가 250ms 이상 지속되는 경우에만 위치 오차로 취소한다.
            if(age>=HIGHLIGHT_STARTUP_MS&&magnitude>HIGHLIGHT_HARD_DRIFT){
                if(f.incomingDriftSince===undefined)f.incomingDriftSince=tickAt;
                if(tickAt-f.incomingDriftSince>=HIGHLIGHT_DRIFT_HOLD_MS){
                    this.cancelHighlightJoin(true,'incoming-drift-persistent:'+Math.round(drift*1000)+'ms');return false;
                }
            }else delete f.incomingDriftSince;
            if(now>=plan.outEnd){
                // 종료까지 기다린 경우라도 큰 오차 또는 불완전한 수신 음원을 강제로 인계하지 않는다.
                if(magnitude>HIGHLIGHT_HARD_DRIFT){this.cancelHighlightJoin(true,'handoff-drift:'+Math.round(drift*1000)+'ms');return false}
                if(delta<-.25&&time>=highlightHandoffMin(plan,nextRange))
                    recordHighlightJoin('handoff-recovered',s,f,'end-delta-ms:'+Math.round(delta*1000));
                return this.finishHighlightJoin(f);
            }
            f.progress=Math.max(0,Math.min(1,(now-plan.outStart)/plan.length));
            const g=equalPowerGains(f.progress);
            this.setAudioVolume(s.audio,g.out);this.setAudioVolume(audio,g.in);
            // 표시와 실제 논리 시간은 분리하고 종료 인계 전후 수신 음원의 시계를 유지한다.
            this.renderProgress();this.savePlaybackCheckpoint();return true;
        }
        return false;
    }
    mediaTick(ended=false){
        if(this.highlightTick(this.session,ended))return;
        super.mediaTick(ended);
    }
}


// STEP 17: 운영체제 미디어 제어를 기존 재생 엔진에 연결한다.
// 별도의 재생 객체, 서버 요청, 상시 타이머를 만들지 않는다.
class ChristmasPlayerSystemMedia {
    constructor(view,api){
        this.view=view;this.api=api;this.metadataKey=undefined;this.last=null;
        this.commitTrack=null;this.commitSource=null;this.pauseRequested=false;this.pauseScheduled=false;
        // 브라우저별 미지원 명령은 개별적으로 처리한다.
        for(const action of ['play','pause','previoustrack','nexttrack','seekto']){
            try{api.setActionHandler(action,detail=>{
                try{Promise.resolve(this.command(action,detail)).catch(()=>{})}catch(error){/* 시스템 제어 실패를 기존 재생에 전파하지 않는다. */}
            })}catch(error){/* 해당 명령을 지원하지 않는 환경 */}
        }
    }
    static create(view){
        try{
            const api=navigator.mediaSession;
            return api&&typeof api.setActionHandler==='function'?new ChristmasPlayerSystemMedia(view,api):null;
        }catch(error){return null}
    }
    activeFade(){
        const f=this.view.crossfade;
        return f?.phase==='fading'&&f.prepared?f:null;
    }
    showingIncoming(){
        const f=this.activeFade();
        return !!f&&(f.progress??0)>=.5;
    }
    isPlaying(){
        const v=this.view,s=v.session,f=this.activeFade();
        const active=p=>!!p&&!p.terminal&&!p.audio.paused&&!p.audio.ended&&!p.audio.error;
        return active(s)||active(f?.prepared)||active(v.committingAudio)||active(v.highlightJoin?.phase==='fading'?v.highlightJoin.prepared:null)||
            (!!f&&f.tailAt!=null&&!!s&&!s.terminal);
    }
    command(action,detail){
        const v=this.view,s=v.session;
        // 전환 확정 중의 일시정지는 잃지 않고 기존 전환이 종료된 후 실행한다.
        if(action==='pause'){
            if(v.autoJob){v.stopAuto();this.pauseRequested=false;return}
            if(v.audioTransition){this.pauseRequested=true;return}
            this.pauseRequested=false;
            if(s&&!s.terminal&&this.isPlaying()){
                // 물리적 끝에 도달한 페이드 꼬리는 기존 경계 처리의 일시정지를 사용한다.
                if(!s.audio.paused||this.activeFade()?.tailAt!=null)return v.toggleAudio();
                // 현재 객체가 이미 정지된 경우 토글이 다시 재생시키지 않도록 한다.
                v.cancelCrossfade();v.syncAudioUI();
            }
            return;
        }
        if(action==='play'){
            this.pauseRequested=false;
            if(!v.audioTransition&&!this.isPlaying())return v.toggleAudio();
            return;
        }
        // 후반 페이드에서는 표시곡과 서버 현재곡이 다르므로 탐색 및 건너뛰기를 잠시 제한한다.
        if(v.audioTransition||v.committingAudio||this.showingIncoming())return;
        if(action==='nexttrack')return v.advanceAudio(false);
        if(action==='previoustrack')return v.previousAudio();
        if(action==='seekto'&&s&&!s.terminal&&Number.isFinite(detail?.seekTime)){
            if(Number.isFinite(s.total)&&s.total>0)return v.seekAudio(Math.max(0,Math.min(s.total,detail.seekTime)));
        }
    }
    beginCommit(f){this.commitSource=f.prepared;this.commitTrack=f.target}
    endCommit(f){
        if(this.commitSource===f.prepared){this.commitSource=null;this.commitTrack=null}
        this.sync(true);
    }
    frame(){
        const v=this.view,s=v.session,f=this.activeFade();
        if(v.committingAudio&&v.committingAudio!==s){
            return {source:v.committingAudio,track:this.commitSource===v.committingAudio?this.commitTrack:null,alternate:true};
        }
        if(this.showingIncoming())return {source:f.prepared,track:f.target,alternate:true};
        return {source:s,track:null,alternate:false};
    }
    publishMetadata(track){
        let artwork=[];
        if(track?.song_id&&track.cover_url===`/api/songs/${encodeURIComponent(track.song_id)}/cover`){
            artwork=[{src:new URL(track.cover_url,location.href).href}];
        }
        const key=track?JSON.stringify([track.song_id,track.title,track.artist,artwork]):null;
        if(key===this.metadataKey)return;
        if(track&&typeof MediaMetadata!=='function')return;
        try{
            this.api.metadata=track?new MediaMetadata({title:track.title||'',artist:track.artist||'',artwork}):null;
            this.metadataKey=key;
        }catch(error){/* 메타데이터 오류로 음원 재생을 중단하지 않는다. */}
    }
    publishPosition(position){
        try{if(typeof this.api.setPositionState==='function'){
            if(position)this.api.setPositionState(position);else this.api.setPositionState();
        }}catch(error){/* 위치 표시를 지원하지 않는 환경 */}
    }
    sync(force=false){
        try{
            const v=this.view;
            if(this.pauseRequested&&!v.audioTransition&&!this.pauseScheduled){
                this.pauseScheduled=true;
                // 기존 렌더링 호출 내부에서 재생 함수를 재진입하지 않는다.
                Promise.resolve().then(()=>{
                    this.pauseScheduled=false;
                    if(this.pauseRequested&&!v.audioTransition)return this.command('pause');
                }).catch(()=>{});
            }
            const {source,track,alternate}=this.frame();
            const now=performance.now(),last=this.last;
            const playing=this.isPlaying();
            const duration=source?.total;
            const valid=!!source&&Number.isFinite(duration)&&duration>0;
            const position=valid?v.elapsedAudio(source):0;
            const playbackRate=source?.audio.playbackRate;
            const rate=Number.isFinite(playbackRate)&&playbackRate>0?playbackRate:1;
            const actual=valid&&Number.isFinite(position)?Math.max(0,Math.min(duration,position)):0;
            const changed=!last||last.source!==source||last.audio!==source?.audio||last.alternate!==alternate||last.playing!==playing||last.index!==source?.index||last.seeking!==source?.audio.seeking||last.duration!==duration||last.rate!==rate;
            const expected=last?last.position+(last.playing?(now-last.at)/1000*last.rate:0):0;
            // 위치는 최대 초당 한 번 정기 갱신하며 곡/재생/탐색 변경은 즉시 반영한다.
            if(!force&&!changed&&now-last.at<1000&&Math.abs(actual-expected)<.75)return;
            let current=track;
            if(source&&!alternate){
                const state=v.provider.transitionState?.()??v.state();
                if(playbackIdentity(state.current)===source.identity)current=state.current;
                else current=source.highlightTrack??null;
            }
            // 실제 재생 세션이 없을 때는 대기곡을 현재 재생곡으로 표시하지 않는다.
            this.publishMetadata(source?current:null);
            const playbackState=source?(playing?'playing':'paused'):'none';
            if(!last||last.playbackState!==playbackState){
                try{this.api.playbackState=playbackState}catch(error){/* 미지원 상태 표시 */}
            }
            if(valid)this.publishPosition({duration,playbackRate:rate,position:actual});
            else if(!last||last.source)this.publishPosition(null);
            this.last={source,audio:source?.audio,alternate,playing,playbackState,index:source?.index,seeking:source?.audio.seeking,duration,rate,position:actual,at:now};
        }catch(error){/* 운영체제 연동 실패가 기존 재생 엔진으로 전파되지 않게 한다. */}
    }
}

// 기존 클래스와 외부 크로스페이드 모듈의 수정 지점을 보존한다.
class ChristmasPlayerSystemMediaView extends ChristmasPlayerAudioView {
    constructor(provider){
        super(provider);
        this.systemMedia=ChristmasPlayerSystemMedia.create(this);
        this.systemMedia?.sync(true);
    }
    renderProgress(){super.renderProgress();this.systemMedia?.sync()}
    renderPlaying(){super.renderPlaying();this.systemMedia?.sync(true)}
    async commitCrossfade(s,f){
        this.systemMedia?.beginCommit(f);
        try{return await super.commitCrossfade(s,f)}
        finally{this.systemMedia?.endCommit(f)}
    }
}

// HTML 직접 실행은 기존 모의 디자인 검증용, 서버 /player/는 실제 DB 및 음원 재생용이다.
// 실제 서버 오류가 발생해도 모의 데이터로 자동 전환하지 않는다.
if(location.protocol==="file:"){
    new ChristmasPlayerPreview(new MockMusicProvider());
}else{
    // 로딩 실패 시에도 가상의 곡과 가짜 재생 상태를 표시하지 않는다.
    const emptyProvider={state:()=>({current:null,waiting:[],completed:[],history:[],archive:[],requests:[]}),member:()=>null};
    const view=new ChristmasPlayerSystemMediaView(emptyProvider);
    bindOriginalTempo(view);
    if(typeof SongReview==='function'&&$('songReview')&&$('reviewBadge'))view.songReview=new SongReview(view);
    import("/player/js/api_provider.js?review=07D").then(({ApiMusicProvider})=>{
        view.provider=new ApiMusicProvider();return view.initialize();
    }).catch(error=>{
        view.connectionLabel("연결 실패","공급자 로딩 실패 · 새로고침 필요");view.error(error.message || "API 공급자를 불러올 수 없습니다.");
    });
}
