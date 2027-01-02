'use strict';
(() => {
 const $ = id => document.getElementById(id);
 const music = $('music'), slider = $('slider'), pitch = $('pitch');
 const testRates = [0.80,0.85,0.90,0.95,1,1.05,1.10,1.15,1.20];
 const engine = typeof ChristmasBpmEngine === "undefined" ? null : ChristmasBpmEngine;
 const {minRate,maxRate} = engine?.limits ?? {minRate:0.80,maxRate:1.20};
 const rates = testRates.filter(rate=>rate>=minRate && rate<=maxRate);
 const key = ['preservesPitch','webkitPreservesPitch','mozPreservesPitch'].find(k => k in music);
 let url, speed = 1, busy = false, cancel = false;
 function display() {
   $('rate').textContent = music.playbackRate.toFixed(3)+'배';
   slider.value = Math.round(music.playbackRate*1000);
   for (const b of $('buttons').children)
     b.setAttribute('aria-pressed', Math.abs(music.playbackRate-Number(b.value))<1e-6);
 }
 function setSpeed(value, message='수동 배속') {
   try {
     // 기본 재생기에서도 확정된 재생 속도 범위를 벗어나지 않도록 제한한다.
     value = Math.max(minRate,Math.min(maxRate,value));
     if (key) music[key] = pitch.checked;
     music.playbackRate = value;
     speed = music.playbackRate;
     $('plan').textContent = Math.abs(speed-value)<1e-5 ? message : '요청 배속과 적용 배속이 다릅니다.';
     display();
   } catch (e) { $('plan').textContent = '배속 적용 실패 · '+e.message; }
 }
 for (const rate of rates) {
   const b = document.createElement('button');
   b.value = rate;
   b.textContent = rate.toFixed(2)+'×';
   b.onclick = () => setSpeed(rate);
   $('buttons').append(b);
 }
 if (!key) {
   pitch.checked = false;
   pitch.disabled = $('run').disabled = true;
   $('support').textContent = '이 브라우저에서는 음정 유지 설정을 확인할 수 없습니다.';
 } else $('support').textContent = key+' 지원 · 감속 20%, 가속 20%까지 허용합니다.';
 $('file').onchange = () => {
   const f = $('file').files[0];
   if (!f) return;
   music.pause();
   if (url) URL.revokeObjectURL(url);
   music.src = url = URL.createObjectURL(f);
   $('track').textContent = f.name;
   $('original').value = '';
   setSpeed(1,'새 음원 · 원속도');
 };
 music.onloadedmetadata = () => setSpeed(speed,$('plan').textContent);
 music.onerror = () => $('track').textContent = '재생할 수 없는 음원입니다. 파일 형식을 확인하세요.';
 music.onratechange = () => {
   if (music.playbackRate<minRate || music.playbackRate>maxRate) {
     setSpeed(music.playbackRate,'허용 배속 범위 적용');
     return;
   }
   if (music.readyState && Math.abs(music.playbackRate-speed)>1e-6) {
     speed = music.playbackRate;
     $('plan').textContent = '브라우저에서 배속 변경';
   }
   display();
 };
 $('form').onsubmit = e => {
   e.preventDefault();
   if (!engine?.limits) return;
   const p = engine.plan(+$('original').value,+$('target').value,{enabled:true});
   setSpeed(p.rate,(p.status==='exact'?'목표 도달':'한계 적용')+' · 환산 '+p.achievedBpm.toFixed(2)+' BPM · 오차 '+p.errorBpm.toFixed(2)+' BPM'+(p.factor===1?'':' · 박자 ×'+p.factor+' 해석은 청취 확인 필요'));
 };
 for (const id of ['original','target']) $(id).oninput = () => $('plan').textContent = '입력 변경 · 보정 적용을 눌러야 반영됩니다.';
 slider.oninput = () => setSpeed(slider.value/1000);
 $('reset').onclick = () => setSpeed(1,'원속도');
 pitch.onchange = () => setSpeed(speed,$('plan').textContent);
 if (!engine?.limits) {
   $('form').querySelector('button').disabled = true;
   $('support').textContent += ' BPM 엔진 버전 확인 필요 · 자동 보정 불가';
 }
 display();
 // 재생 속도 처리를 거치도록 기준 신호를 무압축 파형 파일로 만든다.
 function tone() {
   const n = 48000*24, data = new DataView(new ArrayBuffer(44+n*2));
   const word = (i,v) => data.setUint16(i,v,true);
   const long = (i,v) => data.setUint32(i,v,true);
   const tag = (i,s) => [...s].forEach((c,j)=>data.setUint8(i+j,c.charCodeAt(0)));
   tag(0,'RIFF'); long(4,36+n*2); tag(8,'WAVEfmt '); long(16,16);
   word(20,1); word(22,1); long(24,48000); long(28,96000); word(32,2); word(34,16);
   tag(36,'data'); long(40,n*2);
   for(let i=0;i<n;i++) data.setInt16(44+i*2,Math.round(3000*Math.sin(2*Math.PI*440*i/48000)),true);
   return URL.createObjectURL(new Blob([data.buffer],{type:'audio/wav'}));
 }
 // 가장 강한 주파수 주변 세 점을 보간한다. 무신호는 통과시키지 않는다.
 function measure(ctx,a) {
   const bins = new Float32Array(a.frequencyBinCount);
   a.getFloatFrequencyData(bins);
   const step = ctx.sampleRate/a.fftSize;
   let i = 1;
   for(let j=2;j<bins.length-1;j++) if(bins[j]>bins[i]) i=j;
   if (!(bins[i]>-65)) return NaN;
   const x=bins[i-1], y=bins[i], z=bins[i+1];
   return step*(i+0.5*(x-z)/(x-2*y+z));
 }
 const wait = ms => new Promise(resolve=>setTimeout(resolve,ms));
 $('stop').onclick = () => {cancel=true;};
 document.addEventListener('visibilitychange',()=>{if(document.hidden && busy) cancel=true;});
 $('run').onclick = async () => {
   if (busy || !key) return;
   busy=true; cancel=false; music.pause();
   $('run').disabled=true; $('stop').disabled=false;
   $('rows').textContent='';
   const status = s => $('status').textContent=s;
   status('기준 신호 준비 중');
   let ctx,src,passed=0;
   const test = new Audio();
   try {
     ctx = new (window.AudioContext || window.webkitAudioContext)();
     const a = ctx.createAnalyser(), gain = ctx.createGain();
     a.fftSize=16384; a.smoothingTimeConstant=0; gain.gain.value=0;
     ctx.createMediaElementSource(test).connect(a);
     a.connect(gain); gain.connect(ctx.destination);
     test.src = src = tone();
     test.loop=true;
     await Promise.race([Promise.all([ctx.resume(),test.play()]),wait(5000).then(()=>{throw Error('재생 시작 시간 초과');})]);
     for (const rate of testRates) {
       const values=[];
       for (const keep of [true,false]) {
         status(rate.toFixed(2)+'배 · 음정 '+(keep?'유지':'해제')+' 측정 중');
         test[key]=keep; test.playbackRate=rate;
         const start=test.currentTime;
         await wait(720);
         if(cancel) throw Error('검사 중지');
         if(test[key]!==keep || Math.abs(test.playbackRate-rate)>1e-5 || test.currentTime===start || ctx.state!=='running')
            throw Error('재생 상태 또는 설정 확인 실패');
         const samples=[];
         for(let j=0;j<3;j++){await wait(85);samples.push(measure(ctx,a));}
         if(cancel) throw Error('검사 중지');
         values.push(samples.every(Number.isFinite)?samples.sort((x,y)=>x-y)[1]:NaN);
       }
       const ok=Math.abs(values[0]-440)<=3 && Math.abs(values[1]-440*rate)<=3;
       if(ok) passed++;
       const row=$('rows').insertRow();
       for(const v of [rate.toFixed(2),...values.map(x=>Number.isFinite(x)?x.toFixed(1):'미측정'),Math.round(440*rate),ok?'통과':'확인'])
         row.insertCell().textContent=v;
     }
     status(passed+'/'+testRates.length+' 통과 · 허용 오차 ±3 Hz');
   } catch(e) {status('미완료 · '+e.message);}
   finally {
     test.pause();
     if(src) URL.revokeObjectURL(src);
     if(ctx) ctx.close().catch(()=>{});
     busy=false; $('run').disabled=false; $('stop').disabled=true;
   }
 };
})();
