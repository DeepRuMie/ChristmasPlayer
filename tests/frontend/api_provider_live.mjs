// 실제 FastAPI 임시 서버를 통해 JS 공급자의 요청과 SQLite 상태 변경을 검증한다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { ApiMusicProvider } from '../../frontend/ui_preview/js/api_provider.js';

const origin = process.env.CP_TEST_ORIGIN;
const ids = JSON.parse(process.env.CP_TEST_IDS || '[]');
const calls = [];
const fetchImpl = (path, options) => {
    calls.push([options.method,path,options.body ? JSON.parse(options.body) : undefined]);
    return fetch(origin + path, options);
};
const provider = new ApiMusicProvider({fetchImpl});
const external = (method, path, body) => fetchImpl(path, {method, headers:{'Content-Type':'application/json'}, body:body === undefined ? undefined : JSON.stringify(body)}).then(async r=>{assert.ok(r.ok,`${r.status}: ${path}`);return r.json()});

test('실제 서버 연동: 초기화, 설정, 대기열, 재생 탐색, 복원, 충돌 및 검색', {skip:!origin}, async t => {
    await t.test('실제 정적 파일 경로에서 API 공급자 자바스크립트 제공',async()=>{
        const response=await fetch(origin+'/player/js/api_provider.js');
        assert.ok(response.ok);assert.match(response.headers.get('content-type'),/javascript/);
        assert.match(await response.text(),/export class ApiMusicProvider/);
    });
    await t.test('읽기 전용 초기 조회는 관리 활성화 또는 재생 이력을 만들지 않음', async()=>{
        let s=await provider.initialize({activate:false});
        assert.equal(s.managed,false); assert.equal(s.current,null); assert.equal(s.history.length,0);
        assert.equal(s.archive[0].song_id,ids[3]); assert.ok(calls.every(x=>x[0]==='GET'));
    });
    await t.test('관리 활성화, 누락 음원 제외, 분석 데이터 보존', async()=>{
        const s=await provider.initialize({selectedMode:'C'});
        assert.equal(s.managed,true); assert.equal(s.settings.selected_mode,'C');
        assert.equal(s.waiting.length,3); assert.ok(s.unavailable_song_ids.includes(ids[4]));
        assert.equal(s.waiting[0].duration,100); assert.equal(s.waiting[0].playback_durations.B,0);
        assert.deepEqual(s.waiting[0].analysis.structure.downbeats,[.2]);
        assert.equal(s.waiting[0].audio_url,`/api/songs/${ids[0]}/audio`);
        assert.equal(s.current,null); assert.equal(s.history.length,0);
        const again=await provider.initialize({selectedMode:'A'}); assert.equal(again.settings.selected_mode,'C');
    });
    await t.test('대기곡 이동은 수록 ID가 아닌 재생 ID와 원본 시각을 사용',async()=>{
        const s=provider.state(), from=s.waiting[2],to=s.waiting[0];
        const r=await provider.move(from,to,provider.context());
        assert.equal(r.state.waiting[0].song_id,from.song_id); assert.equal(r.state.waiting[0].is_locked,true);
        const move=calls.find(x=>x[0]==='PATCH'&&x[1].includes('/position'));
        assert.equal(move[2].created_at,from.created_at); assert.equal(move[2].position,to.position);
    });
    await t.test('실제 제어 요청, 현재곡 실제 모드 유지 및 3초 초과 seek',async()=>{
        const s=provider.state(), row=s.waiting[0];
        let r=await provider.select(row,provider.context()); assert.equal(r.state.current.song_id,row.song_id);
        const first=provider.context();
        r=await provider.settings({selected_mode:'A'},first);
        assert.equal(r.state.current.playback_mode,'C'); assert.equal(r.state.settings.selected_mode,'A');
        await provider.settings({selected_mode:'C',repeat_mode:0},provider.context());
        const n=calls.length; r=await provider.previous(provider.context(),{elapsedSeconds:4});
        assert.equal(r.seekToStart,true); assert.equal(calls.length,n);
        r=await provider.select(provider.state().current,provider.context()); assert.equal(r.seekToStart,true); assert.equal(r.state.history.length,0);
    });
    await t.test('서버 탐색 경로 및 원곡 완료곡 식별자 매핑',async()=>{
        const first=provider.state().current.song_id;
        let r=await provider.next(provider.context()); const second=r.state.current.song_id; assert.notEqual(second,first);
        assert.ok(r.state.completed.some(row=>row.song_id===first && row.playlist_item_id===provider.member(first).playlist_item_id));
        r=await provider.previous(provider.context(),{elapsedSeconds:1}); assert.equal(r.state.current.song_id,first);
        r=await provider.next(provider.context()); assert.equal(r.state.current.song_id,second);
        assert.ok(r.state.history.length>=3);
    });
    await t.test('원곡 한 곡 반복, 자연 종료 및 새 주기는 서버 정책 사용',async()=>{
        await provider.settings({repeat_mode:2},provider.context());
        const before=provider.state().current;
        let r=await provider.next(provider.context(),{natural:true}); assert.equal(r.state.current.song_id,before.song_id);
        assert.notEqual(r.state.current.playback_id,before.playback_id);
        await provider.settings({repeat_mode:0},provider.context());
        for(let i=0;i<6&&provider.state().current;i++) await provider.next(provider.context(),{natural:true});
        assert.equal(provider.state().current,null); assert.equal(provider.state().cycle.status,'ended');
        assert.equal(provider.state().completed.length,3);
        r=await provider.restart(provider.context()); assert.ok(r.state.current);
    });
    await t.test('수록 해제 및 단건/전체 복원은 서버에 반영',async()=>{
        const waiting=provider.state().waiting[0];
        await provider.remove(waiting.playlist_item_id); assert.ok(provider.state().archive.some(x=>x.song_id===waiting.song_id));
        await provider.restore(waiting.song_id); assert.ok(provider.member(waiting.song_id));
        const r=await provider.restoreAll(); assert.equal(r.response.restored_count,1); assert.equal(r.state.archive.length,0);
        await assert.rejects(provider.restoreAll(),e=>e.code==='VALIDATION');
        await assert.rejects(provider.remove(provider.state().current.playlist_item_id));
    });
    await t.test('외부 상태 변경으로 인한 409는 재전송 없이 동기화하고 예약 취소',async()=>{
        const ctx=provider.context(), reservation=provider.reserve(provider.state().waiting[0]);
        const events=[];const unsubscribe=provider.subscribe(e=>events.push(e.type));
        await external('PATCH','/api/playback/settings',{expected_revision:ctx.expected_revision,shuffle_enabled:true});
        const n=calls.filter(x=>x[1]==='/api/playback/next').length;
        await assert.rejects(provider.next(ctx,{reservation}),e=>e.status===409);
        assert.equal(calls.filter(x=>x[1]==='/api/playback/next').length,n+1);
        assert.equal(provider.reservationValid(reservation),false); assert.ok(events.includes('conflict'));
        assert.equal(provider.state().settings.shuffle_enabled,true); assert.equal(provider.stale,false);
        await assert.rejects(provider.next(ctx),e=>e.code==='STALE_CONTEXT'); unsubscribe();
    });
    await t.test('중단 확인 전 finish 금지, 확인 후 ERROR 기록',async()=>{
        const ctx=provider.context();const n=calls.length;
        await assert.rejects(provider.finishInterrupted(ctx)); assert.equal(calls.length,n);
        const r=await provider.finishInterrupted(ctx,{confirmed:true});assert.equal(r.state.current,null);
        assert.equal(r.state.history.at(-1).status,'ERROR');
    });
    await t.test('검색/메타데이터 및 권한 확인 후 실패 신청 재시도',async()=>{
        const result=await provider.search({title:'겨울',artist:'가수'},{limit:5}); assert.equal(result[0].metadata_status,'inferred');
        const meta=await provider.metadata(result[0].source_url);assert.equal(meta.official_verified,false);
        await assert.rejects(provider.submit(meta));
        let r=await provider.submit(meta,{rightsConfirmed:true});const rid=r.response.request.request_id;
        // 백그라운드 실패 상태가 반영된 이후 조회한다.
        for(let i=0;i<20;i++){if(provider.state().requests.some(x=>x.request_id===rid&&x.processing_state==='failed'))break;await new Promise(r=>setTimeout(r,30));await provider.refresh()}
        assert.ok(provider.state().requests.some(x=>x.request_id===rid&&x.processing_state==='failed'));
        r=await provider.retry(rid,{rightsConfirmed:true}); assert.equal(r.response.request.request_id,rid);
    });
});
