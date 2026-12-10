// 통신 예외와 경합은 주입한 HTTP 응답으로 검증한다. 실제 서버 및 DB에는 접근하지 않는다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { ApiMusicProvider } from '../../frontend/ui_preview/js/api_provider.js';

const json = (data,status=200) => new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}});
const settings={managed:true,state_revision:7,settings:{selected_mode:'C',shuffle_enabled:false,repeat_mode:'none'},cycle:{id:1,status:'active',total:2,consumed:1,remaining:1},completed_song_ids:[],navigation:{can_previous:false,can_forward:false}};
const current={song_id:'song_1',playback_id:21,created_at:'2026-12-08T02:04:00.000001',position:1,playlist_item_id:3,playback_mode:'A',title:'첫 곡'};
const waiting={song_id:'song_2',playback_id:24,created_at:'2026-12-08T02:04:00.000002',position:1,playlist_item_id:9,playback_mode:'C',title:'다음 곡'};
function fixture(){return {schema_version:1,playlist:{items:[{item_id:3,song_id:'song_1'},{item_id:9,song_id:'song_2'}]},songs:[{id:'song_1',audio:{duration:90},playback_durations:{A:80,B:0,C:90}},{id:'song_2',audio:{duration:100}}],queue:{playlist_id:'playlist_0001',current:{...current},waiting:[{...waiting}],unavailable_song_ids:[],...structuredClone(settings)},history:[],pending_requests:[]}}
function setup(handler){
    let snapshot=fixture();const calls=[];
    const fetchImpl=async(path,opts)=>{
        const call={path,method:opts.method,body:opts.body?JSON.parse(opts.body):undefined,signal:opts.signal};calls.push(call);
        const custom=await handler?.(call,snapshot);if(custom!==undefined)return custom;
        if(path==='/api/playback/settings'&&call.method==='GET')return json(settings);
        if(path==='/api/playback/snapshot')return json(snapshot);
        if(path==='/api/playlist/available')return json({songs:[]});
        return json({detail:'테스트 미등록 경로'},404);
    };
    return {provider:new ApiMusicProvider({fetchImpl,timeoutMs:1000}),calls,setSnapshot:s=>{snapshot=s}};
}

test('캐시의 반환 객체를 수정해도 내부 상태 및 원본 시각은 변경되지 않는다',async()=>{
    const {provider,calls}=setup();const s=await provider.initialize();
    assert.equal(s.current.playback_mode,'A');assert.equal(s.settings.selected_mode,'C');assert.equal(s.current.playback_durations.B,0);
    s.current.created_at='변조'; s.waiting.length=0; provider.snapshot().songs.length=0;
    assert.equal(provider.context().created_at,current.created_at);assert.equal(provider.state().waiting.length,1);
    assert.ok(calls.every(c=>c.method==='GET'));
});
test('중복 상태 변경 요청을 전송하지 않는다',async()=>{
    let release;const gate=new Promise(r=>release=r);
    const {provider,calls}=setup(async c=>{if(c.method==='PATCH'){await gate;return json({})}});
    await provider.initialize();const ctx=provider.context();const first=provider.settings({repeat_mode:1},ctx);
    await assert.rejects(provider.settings({repeat_mode:2},ctx),e=>e.code==='BUSY');
    release();await first;assert.equal(calls.filter(c=>c.method==='PATCH').length,1);
    assert.equal(calls.find(c=>c.method==='PATCH').body.repeat_mode,'all');
});
test('오래된 조작과 대상 식별자를 전송하지 않는다',async()=>{
    const {provider,calls}=setup();await provider.initialize();const n=calls.length;
    await assert.rejects(provider.next({...provider.context(),created_at:'stale'}),e=>e.code==='STALE_CONTEXT');
    await assert.rejects(provider.select({...waiting,created_at:'stale'},provider.context()),e=>e.code==='STALE_TARGET');
    assert.equal(calls.length,n);
});
test('성공한 변경 뒤 재조회 실패 시 성공 여부를 명확히 구분하고 추가 변경을 차단한다',async()=>{
    let written=false;
    const {provider,calls}=setup(c=>{if(c.method==='PATCH'){written=true;return json({ok:true})}if(written&&c.path==='/api/playback/snapshot')throw new TypeError('offline')});
    await provider.initialize();const ctx=provider.context();
    await assert.rejects(provider.settings({repeat_mode:1},ctx),e=>e.code==='COMMITTED_REFRESH_FAILED'&&e.committed&&e.response.ok);
    assert.equal(provider.stale,true);assert.equal(provider.state().current.song_id,current.song_id);
    await assert.rejects(provider.next(ctx),e=>e.code==='STALE');assert.equal(calls.filter(c=>c.method==='PATCH').length,1);
});
test('변경 응답을 잃어버리면 미확정 상태를 알리고 재전송하지 않는다',async()=>{
    const {provider,calls}=setup(c=>{if(c.method==='POST')throw new TypeError('offline')});
    await provider.initialize();await assert.rejects(provider.next(provider.context()),e=>e.code==='NETWORK'&&e.outcomeUnknown);
    assert.equal(calls.filter(c=>c.method==='POST').length,1);assert.equal(provider.stale,false);
});
test('외부 API 오류 503/429를 원문 상태 코드와 함께 전달하고 중복 조회를 차단한다',async()=>{
    let release;const gate=new Promise(r=>release=r);
    const {provider,calls}=setup(async c=>{if(c.path.startsWith('/api/music/search')){await gate;return json({detail:'키 미설정'},503)}if(c.path==='/api/music/metadata')return json({detail:'호출 한도'},429)});
    const first=provider.search('곡 이름');await assert.rejects(provider.search('중복'),e=>e.code==='BUSY');release();
    await assert.rejects(first,e=>e.status===503&&e.message==='키 미설정');
    await assert.rejects(provider.metadata('https://youtu.be/abcdefghijk'),e=>e.status===429);
    assert.equal(calls.length,2);
});
test('예약 이후 새 대기열이 조회되면 세대 번호가 갱신된다',async()=>{
    const {provider,setSnapshot}=setup();await provider.initialize();const r=provider.reserve(waiting);
    assert.ok(provider.reservationValid(r));const next=fixture();next.queue.state_revision++;setSnapshot(next);await provider.refresh();
    assert.equal(provider.reservationValid(r),false);
    await assert.rejects(provider.next(provider.context(),{reservation:r}),e=>e.code==='STALE_RESERVATION');
});
test('비정상 JSON 또는 스냅샷 구조는 기존 정상 캐시를 교체하지 않는다',async()=>{
    let corrupt=false;const {provider}=setup(c=>{if(corrupt&&c.path==='/api/playback/snapshot')return json({schema_version:99})});
    await provider.initialize();corrupt=true;await assert.rejects(provider.refresh(),e=>e.code==='RESPONSE');
    assert.equal(provider.state().current.song_id,current.song_id);assert.equal(provider.stale,true);
});
test('응답 시간 초과는 네트워크 장애와 구분한다',async()=>{
    const provider=new ApiMusicProvider({timeoutMs:25,fetchImpl:(_,options)=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true}))});
    await assert.rejects(provider.search('곡'),e=>e.code==='TIMEOUT');
});

test('관리 활성화 전에도 명시적 설정 변경은 revision 0을 사용하며 재생은 차단한다',async()=>{
    const inactive={...structuredClone(settings),managed:false,state_revision:0};
    const snapshot=fixture();Object.assign(snapshot.queue,inactive);
    const {provider,calls}=setup((call,snap)=>{
        if(call.path==='/api/playback/settings'&&call.method==='GET')return json(inactive);
        if(call.path==='/api/playback/settings'&&call.method==='PATCH'){
            Object.assign(snap.queue,settings);return json(snap.queue);
        }
    });
    // 조회 전 상태는 비활성 상태로 준비한다.
    const fetchImpl=provider._fetch;
    provider._fetch=async(path,opts)=>{
        if(path==='/api/playback/snapshot'&&opts.method==='GET'&&!calls.some(c=>c.method==='PATCH')){
            await fetchImpl(path,opts);return json(snapshot);
        }
        return fetchImpl(path,opts);
    };
    await provider.initialize({activate:false});
    assert.equal(provider.managed,false);
    assert.throws(()=>provider.context(),e=>e.code==='NOT_MANAGED');
    const ctx=provider.context(false);assert.equal(ctx.expected_revision,0);
    await provider.settings({selected_mode:'C'},ctx);
    assert.equal(provider.managed,true);
    assert.deepEqual(calls.filter(c=>c.method==='PATCH').map(c=>c.body),[{expected_revision:0,selected_mode:'C'}]);
});
test('삭제 직전 수록 ID가 재사용되면 이전 대상의 삭제를 차단한다',async()=>{
    const {provider,calls,setSnapshot}=setup();await provider.initialize();
    const changed=fixture();changed.playlist.items[1]={item_id:9,song_id:'song_3',added_at:'new'};
    setSnapshot(changed);
    await assert.rejects(provider.remove(9,'song_2'),e=>e.code==='STALE_TARGET');
    assert.equal(calls.filter(c=>c.method==='DELETE').length,0);
});
test('현재곡 수록 제외 요청은 재검증 후 차단한다',async()=>{
    const {provider,calls}=setup();await provider.initialize();
    await assert.rejects(provider.remove(3,'song_1'),e=>e.message.includes('현재 재생곡'));
    assert.equal(calls.filter(c=>c.method==='DELETE').length,0);
});
