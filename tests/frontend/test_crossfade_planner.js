/* 실제 player.js에서 순수 계획 함수를 로드하여 음원 범위·정박·2마디 정책을 검증한다. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.resolve(__dirname,'../../frontend/ui_preview/js/player.js'),'utf8');
const begin=source.indexOf('function audioRanges('),end=source.indexOf('const playbackIdentity=',begin);
assert(begin>=0&&end>begin);
const sandbox={};vm.createContext(sandbox);
vm.runInContext(source.slice(begin,end)+'\nObject.assign(globalThis,{audioRanges,fadeGrid,localBar,chooseBeatFade,trackFadePlan,internalFadePlan,configureInternalRanges});',sandbox);
const {audioRanges,fadeGrid,localBar,trackFadePlan,internalFadePlan,configureInternalRanges}=sandbox;
const near=(actual,expected,tolerance=1e-6)=>assert(Math.abs(actual-expected)<=tolerance,`${actual} != ${expected}`);
let count=0;
function test(name,fn){fn();count++;console.log('PASS '+name)}
function grid(beat=.5,meter=4,offset=0){
    const beats=Array.from({length:160},(_,i)=>offset+i*beat),positions=beats.map((_,i)=>i%meter+1);
    return fadeGrid({analysis:{bpm:60/beat,structure:{beats,downbeats:beats.filter((_,i)=>i%meter===0),beat_positions:positions,bpm:60/beat}}});
}
const g=grid(),a={start:0,end:12},b={start:32,end:44};
test('120 BPM 4/4 실제 두 마디는 4초',()=>{
    const p=internalFadePlan(g,a,b,true,2);near(p.length,4);near(p.outStart,12);near(p.outEnd,16);near(p.inStart,28);near(p.join,32);assert.equal(p.alignment,'downbeat');near(p.outBeat-p.outStart,p.inBeat-p.inStart);
});
test('3/4 박자도 실제 다운비트 간격 사용',()=>{const h=grid(.5,3);near(localBar(h,12,2,1),3);const p=internalFadePlan(h,{start:0,end:12},{start:30,end:42},true,2);near(p.length,3);near(p.outEnd,15);near(p.inStart,27)});
test('느린 템포의 실제 2마디 길이를 임의로 8초에서 자르지 않음',()=>{const h=grid(1.25,4);const p=internalFadePlan(h,{start:0,end:20},{start:50,end:65},true,2);near(p.length,10)});
test('짧은 제외 구간은 양쪽 여유 구간 비침범 제한',()=>{const p=internalFadePlan(g,a,{start:15,end:30},true,2);assert(p.length<=1.5);assert(p.outEnd<=p.inStart+1e-6)});
test('너무 짧은 제외 구간 또는 연속 구간은 중첩하지 않음',()=>{assert.equal(internalFadePlan(g,a,{start:12.2,end:20},true,2),null);assert.equal(internalFadePlan(g,a,{start:12,end:20},true,2),null)});
test('수동 0.5~5초의 실제 요청 길이는 여유 구간 범위 내에서 유지',()=>{near(internalFadePlan(g,a,b,false,.5).length,.5);near(internalFadePlan(g,a,b,false,3).length,3);near(internalFadePlan(g,a,b,false,5).length,4)});
test('비트 정보 누락 시 BPM 기반 길이만 추정하고 정박으로 표기하지 않음',()=>{const h=fadeGrid({analysis:{bpm:120}}),p=internalFadePlan(h,a,b,true,2);near(p.length,4);assert.equal(p.alignment,'time-only');assert.equal(p.error,null)});
test('비정상 비트 배열은 무시하고 음수·중복을 사용하지 않음',()=>{const h=fadeGrid({analysis:{structure:{beats:[1,1,2],downbeats:[-1,0,2],bpm:120}}});assert.equal(h.beats.length,0);assert.equal(h.downbeats.length,0);assert.equal(internalFadePlan(h,a,b,true,2).alignment,'time-only')});
test('곡 간 Auto에서 중앙 다운비트 후보와 실제 한 마디 길이 사용',()=>{const p=trackFadePlan({ranges:[{start:0,end:12}],index:0,grid:g},{rawRanges:[{start:0,end:16}],grid:g},true,2);near(p.length,4);assert.equal(p.alignment,'downbeat');near(p.outBeat-p.outStart,p.inBeat-p.inStart);near(p.outEnd,12);near(p.inStart,0)});
test('곡 간 수동 3초 길이·기존 시작/끝 보존',()=>{const p=trackFadePlan({ranges:[{start:0,end:12}],index:0,grid:g},{rawRanges:[{start:4,end:16}],grid:g},false,3);near(p.length,3);near(p.outEnd,12);near(p.inStart,4)});
test('다른 BPM 곡 간 Auto 상한 5초 및 원본 구간 보존',()=>{const h=grid(.75),p=trackFadePlan({ranges:[{start:0,end:12}],index:0,grid:g},{rawRanges:[{start:3,end:19}],grid:h},true,2);assert(p.length<=5);near(p.outEnd,12);near(p.inStart,3)});
test('다음 곡의 원본 첫 구간이 짧으면 내부 여유 구간을 곡 간 전환에 사용하지 않음',()=>{const p=trackFadePlan({ranges:[{start:0,end:12}],index:0,grid:g},{rawRanges:[{start:4,end:5}],ranges:[{start:4,end:9}],grid:g},true,2);assert(p.length<=.85+1e-6)});
test('기존 AI 원본 구간을 수정하지 않고 실제 누적 재생시간만 4초 증가',()=>{const s={mode:'B',fallback:false,grid:g,rawRanges:[{...a},{...b}],ranges:[{...a},{...b}],internalPlans:[]};configureInternalRanges(s,true,2);near(s.total,28);near(s.ranges[0].end,16);near(s.rawRanges[0].end,12);near(s.ranges[1].start,32)});
test('원곡 모드는 분석 구간 및 페이드 계획의 영향 없음',()=>{const r=audioRanges({playback_modes:{C:[a]}},'C',44);near(r.ranges[0].start,0);near(r.ranges[0].end,44);const s={mode:'C',fallback:false,ranges:r.ranges,total:44};configureInternalRanges(s,true,2);near(s.total,44)});
console.log(`계산 검증 ${count}개 통과`);
