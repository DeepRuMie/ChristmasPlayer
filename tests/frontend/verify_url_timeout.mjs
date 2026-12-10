// 실제 대기 없이 URL 조회의 독립 제한 시간 및 취소 처리를 검증한다.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const source=await readFile(new URL('../../frontend/ui_preview/js/api_provider.js',import.meta.url),'utf8');
const {ApiMusicProvider}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
const timers=[];const requests=[];
const realSet=globalThis.setTimeout,realClear=globalThis.clearTimeout;
const response=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'content-type':'application/json'}});
const meta={video_id:'abcdefghijk',title:'곡',artist:'가수',source_url:'https://music.youtube.com/watch?v=abcdefghijk',thumbnail_url:null,album:'앨범',metadata_sources:{title:'track',artist:'artist',album:'album'},official_verified:false};
const fetchImpl=async(path,opts)=>{requests.push({path,opts});return response(path.includes('metadata')?meta:{items:[]});};
try{
    globalThis.setTimeout=(callback,delay)=>{const timer={callback,delay,cleared:false};timers.push(timer);return timer;};
    globalThis.clearTimeout=timer=>{timer.cleared=true;};
    const provider=new ApiMusicProvider({fetchImpl});
    assert.deepEqual(await provider.metadata(' '+meta.source_url+' '),meta);
    assert.equal(timers.at(-1).delay,50000);assert.equal(timers.at(-1).cleared,true);
    assert.equal(requests[0].path,'/api/music/metadata');assert.equal(requests[0].opts.method,'POST');
    assert.deepEqual(JSON.parse(requests[0].opts.body),{source_url:meta.source_url});
    console.log('PASS URL 조회 50초, 기존 요청 규격 및 부가 필드 보존');
    await provider.search('곡');assert.equal(timers.at(-1).delay,20000);assert.equal(timers.at(-1).cleared,true);
    await provider._request('GET','/api/playback/snapshot');assert.equal(timers.at(-1).delay,20000);
    console.log('PASS 검색 및 일반 통신의 기존 20초 유지');
    const pending=new ApiMusicProvider({fetchImpl:(path,{signal})=>new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(new Error('abort')),{once:true}))});
    const work=pending.metadata(meta.source_url);
    const timer=timers.at(-1);assert.equal(timer.delay,50000);
    await assert.rejects(pending.metadata(meta.source_url),e=>e.code==='BUSY');
    timer.callback();await assert.rejects(work,e=>e.code==='TIMEOUT');assert.equal(timer.cleared,true);
    assert.equal(pending._lookupBusy,false);
    console.log('PASS 중복 조회 차단, 제한 시간 초과 및 잠금 해제');
    const serverError=new ApiMusicProvider({fetchImpl:async()=>response({detail:'서버의 URL 조회 제한 시간 초과'},504)});
    await assert.rejects(serverError.metadata(meta.source_url),e=>e.status===504&&e.code==='HTTP');
    console.log('PASS 서버 504와 클라이언트 TIMEOUT 구분');
}finally{globalThis.setTimeout=realSet;globalThis.clearTimeout=realClear;}
