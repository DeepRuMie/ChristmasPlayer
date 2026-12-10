// 실제 운영 코드의 계산 함수와 안정 버전 본문을 검사한다.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=path.resolve(__dirname,'../..');
const source=fs.readFileSync(path.join(root,'frontend/ui_preview/js/player.js'),'utf8');
const start=source.indexOf('function planHighlightJoin('),end=source.indexOf('class ChristmasPlayerAudioView extends ChristmasPlayerVisualView {',start);
assert(start>=0&&end>start);
const plan=new Function(source.slice(start,end)+'\nreturn planHighlightJoin;')();
let count=0;function check(name,fn){fn();count++;console.log('PASS '+name)}
function song(meter=4){const beats=Array.from({length:160},(_,i)=>i*.5);return {analysis:{structure:{beats,downbeats:beats.filter((_,i)=>i%meter===0),beat_positions:beats.map((_,i)=>i%meter+1)}}}}
const a={start:2,end:12},b={start:36,end:48};
check('4/4 120 BPM 두 마디',()=>assert.equal(plan(song(4),a,b,true,2).length,4));
check('3/4 120 BPM 두 마디',()=>assert.equal(plan(song(3),a,b,true,2).length,3));
check('수동 0.5초의 짧은 전환',()=>assert.equal(plan(song(),a,b,false,.5).length,.5));
check('수동 5초의 두 마디 상한',()=>assert.equal(plan(song(),a,b,false,5).length,4));
check('짧은 제외 구간은 양쪽 영역이 겹치지 않음',()=>{const p=plan(song(),a,{start:14,end:24},false,5);assert(p&&p.length<=1&&p.outEnd<=p.inStart)});
check('분석 누락은 기존 구간 이동',()=>assert.equal(plan({},a,b,true,2),null));
check('연속/극단적으로 짧은 구간은 기존 재생',()=>assert.equal(plan(song(),a,{start:12.2,end:24},true,2),null));
const example=JSON.parse(fs.readFileSync(path.join(root,'tests/frontend/fixtures/highlight_join_examples.json'),'utf8'));
for(const t of example.songs.filter(t=>t.playback_modes?.B?.length>1)){
    const [x,y]=t.playback_modes.B;
    check('실제 분석 예제 '+t.title,()=>{const p=plan(t,x,y,true,2);assert(p&&p.outStart===x.end&&p.inEnd===y.start&&p.outEnd<=p.inStart);assert(Math.abs((p.outBeat-p.outStart)-(p.inBeat-p.inStart))<=.080001)});
}
// 수동 상한 확장 및 자동 길이 유지 여부를 실제 함수에서 검사한다.
const duration=new Function('return function '+source.match(/fadeDuration\(\)\{[^}]+\}/)[0])();
for(const [auto,fade,want] of [[true,7,2],[false,7,7],[false,8,7],[false,.1,.5],[false,5,5],[false,6.3,6.3]]){
    check(`곡 간 전환 길이 ${auto}/${fade}`,()=>assert.equal(duration.call({auto,fade}),want));
}
const slowBeats=Array.from({length:150},(_,i)=>i);
const slowSong={analysis:{structure:{beats:slowBeats,downbeats:slowBeats.filter(x=>x%4===0),beat_positions:slowBeats.map(x=>x%4+1)}}};
for(const [auto,manual,want] of [[false,7,7],[false,9,7],[false,5,4],[true,7,8]]){
    check(`내부 전환 길이 ${auto}/${manual}`,()=>assert.equal(plan(slowSong,{start:0,end:16},{start:48,end:64},auto,manual).length,want));
}
// 승인된 팝업 이벤트와 수동 상한 변경을 제외하고 기존 안정 엔진 본문을 비교한다.
check('기존 엔진 및 초기화 코드의 동일성',()=>{
    const i=source.indexOf('// STEP 10-5-2A:'),j=source.indexOf('// HTML 직접 실행은');
    const restored=(source.slice(0,i)+source.slice(j)).replace('onpointerdown=e=>{if(e.isPrimary&&e.button===0&&e.target===$("modal"))','onclick=e=>{if(e.target===$("modal"))').replace('Math.min(7,Number(this.fade)','Math.min(5,Number(this.fade)').replace('class ChristmasPlayerAudioBase extends ChristmasPlayerServerView','class ChristmasPlayerAudioView extends ChristmasPlayerServerView');
    assert.equal(crypto.createHash('sha256').update(restored).digest('hex'),'0eaac46aa85ccaa0a718fbfce116718d9b882b5adeccc8ad217fce1cd62aa557');
});
console.log(`${count}개 통과`);
