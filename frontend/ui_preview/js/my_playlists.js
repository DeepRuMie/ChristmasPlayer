// 사용자 목록은 서버의 단일 재생 대기열과 분리하여 관리한다.
async function myPlaylistRequest(path='',body) {
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),30000);
    try {
        const response=await fetch('/api/my-playlists'+path,{
            credentials:'same-origin',cache:'no-store',signal:controller.signal,
            method:body===undefined?'GET':'POST',
            headers:body===undefined?{}:{'Content-Type':'application/json'},
            body:body===undefined?undefined:JSON.stringify(body)
        });
        if(!path && (response.status===404 || response.status===405)){
            throw new Error('재생목록 API를 찾을 수 없습니다. 서버 PC에서 Check_03F1.bat을 실행하고 로컬 주소로 다시 접속해 주세요.');
        }
        const data=await response.json().catch(()=>null);
        if(!response.ok||!data)throw new Error(typeof data?.detail==='string'?data.detail:'재생목록 요청에 실패했습니다.');
        return data;
    }catch(err){
        if(err instanceof TypeError||controller.signal.aborted)throw new Error('응답을 확인할 수 없습니다. 다시 조회해 주세요.');
        throw err;
    }finally{clearTimeout(timer)}
}

function myPlaylistInput(value=''){
    const input=create('input','field my-list-input');
    input.type='text';input.maxLength=100;input.placeholder='재생목록 이름';input.value=value;
    input.setAttribute('aria-label','재생목록 이름');
    return input;
}
function myPlaylistSelect(label,options){
    const select=create('select','list-destination my-list-select');
    select.setAttribute('aria-label',label);
    select.append(new Option(label,''));
    for(const [value,text] of options)select.append(new Option(text,value));
    return select;
}
function myPlaylistNameSuggestion(name){
    return Array.from(name||'').slice(0,100).join('');
}
function myPlaylistBusy(view){
    return !!(view.provider?.busy||view.queueWriteBusy||view.addWriteBusy||view.panelWriteBusy||
        view.panelRefreshBusy||view.gestureBusy||view.audioTransition||view.committingAudio||view.crossfade?.phase==='fading');
}
async function myPlaylistTransfer(view,source,mode){
    if(!view.provider?.initialized||view.provider.stale)throw new Error('서버 연결을 확인한 후 다시 시도해 주세요.');
    if(myPlaylistBusy(view))throw new Error('재생 또는 목록 처리 중입니다. 잠시 후 다시 시도해 주세요.');
    // 재생 전환이 진행 중이면 기존 요청과 경쟁하지 않도록 하고, 성공 후 실제 서버 상태를 반영한다.
    view.panelWriteBusy=true;
    try{
        const result=await myPlaylistRequest('/transfer',{
            ...source,mode,queue_revision:view.state().state_revision||null
        });
        try{
            view.applyServerState(await view.provider.refresh());
        }catch(err){
            view.scheduleStatusRefresh?.(true,0);
            return {...result,refreshPending:true};
        }
        return result;
    }finally{view.panelWriteBusy=false;view.scheduleStatusRefresh?.(true,0)}
}

// 신청 현황과 내 재생목록 상세에서 동일한 추가 선택지를 사용한다.
function showPlaylistDestination(view,host,source,name,onDone,onCancel){
    const box=create('div','my-list-form');
    const message=create('div','list-message');message.setAttribute('role','status');
    const mode=myPlaylistSelect('추가할 위치 선택',[
        ['append','다음 트랙에 추가'],['replace','다음 트랙으로 교체'],
        ['new','새 재생목록 만들기'],['merge','기존 재생목록에 추가']
    ]);
    const input=myPlaylistInput(myPlaylistNameSuggestion(name));
    const target=myPlaylistSelect('재생목록 선택',[]);
    const help=create('div','list-hint');
    const buttons=create('div','saved-actions');
    let lists=[],loading=true,busy=false;
    const back=playlistButton('돌아가기','list-soft',()=>{if(!busy)onCancel()});
    const apply=playlistButton('확인','list-save',async()=>{
        if(apply.disabled||busy)return;
        const choice=mode.value;
        if(choice==='replace'&&!window.confirm('다음 트랙의 구성을 교체합니다. 현재 재생곡과 보관 음원은 유지됩니다. 진행하시겠습니까?'))return;
        busy=true;render();
        try{
            let result,notice;
            if(choice==='append'||choice==='replace'){
                result=await myPlaylistTransfer(view,source,choice);
                notice=choice==='replace'?'다음 트랙 '+result.count+'곡으로 교체했습니다.':
                    result.added+'곡을 다음 트랙에 추가했습니다.';
                if(result.skipped)notice+=' 중복 또는 재생 불가 '+result.skipped+'곡 제외.';
                if(result.refreshPending)notice+=' 화면을 다시 조회합니다.';
            }else if(choice==='new'){
                result=await myPlaylistRequest('',{...source,name:input.value.trim()});
                notice='「'+result.name+'」 '+result.count+'곡을 저장했습니다.';
            }else{
                const existing=lists.find(x=>x.id===target.value);
                result=await myPlaylistRequest('/'+existing.id+'/merge',{...source,revision:existing.revision});
                notice='「'+result.name+'」에 '+result.added+'곡을 추가했습니다.';
            }
            if(box.isConnected)onDone(notice);
        }catch(err){if(box.isConnected)message.textContent=err.message}
        finally{busy=false;if(box.isConnected)render()}
    });
    function render(){
        const choice=mode.value;
        input.hidden=choice!=='new';target.hidden=choice!=='merge';
        mode.disabled=input.disabled=target.disabled=back.disabled=busy;
        apply.disabled=busy||!choice||(choice==='new'&&!input.value.trim())||
            (choice==='merge'&&(loading||!target.value));
        help.textContent=choice==='replace'?'현재 재생곡은 끝까지 유지됩니다. 다음 곡 목록과 순환 순서를 갱신합니다.':
            choice==='append'?'기존 대기곡을 유지하고 중복 없이 추가합니다.':
            choice==='new'?'독립 목록으로 저장합니다. 다음 트랙은 변경되지 않습니다.':
            choice==='merge'?'선택된 목록에 중복 없이 추가합니다. 원본은 유지됩니다.':'';
    }
    mode.onchange=target.onchange=input.oninput=render;
    input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();apply.click()}};
    buttons.append(back,apply);box.append(mode,input,target,help,message,buttons);host.replaceChildren(box);
    render();mode.focus({preventScroll:true});
    myPlaylistRequest().then(data=>{
        if(!box.isConnected)return;
        lists=data.filter(x=>!(source.source==='saved'&&source.source_id===x.id));
        for(const item of lists)target.append(new Option(item.name+' · '+item.count+'곡',item.id));
        loading=false;render();
    }).catch(err=>{if(box.isConnected){loading=false;message.textContent=err.message;render()}});
}

function installMyPlaylists(view,body){
    if(view.myPlaylistsPanel?.root.isConnected)return;
    view.myPlaylistsPanel?.dispose();
    const modal=$('modal'),root=create('section','list-preview my-playlists');
    modal.classList.add('playlist-mode');
    let page=0,busy=false;
    function dispose(){
        page++;modal.removeEventListener('close',dispose);modal.classList.remove('playlist-mode');
        if(view.myPlaylistsPanel?.root===root)view.myPlaylistsPanel=null;
    }
    view.myPlaylistsPanel={root,dispose};
    modal.addEventListener('close',dispose);
    body.replaceChildren(root);
    function frame(back){
        const ticket=++page;busy=false;
        const header=create('div','list-line');
        if(back)header.append(playlistButton('‹ 내 재생목록','list-link',()=>catalog()));
        const msg=create('div','list-message');msg.setAttribute('role','status');
        const pane=create('div');
        root.replaceChildren(header,msg,pane);
        return {ticket,header,msg,pane,live:()=>root.isConnected&&page===ticket&&modal.open};
    }
    function buttons(pane,items){
        const row=create('div','saved-actions my-list-actions');
        for(const args of items)row.append(playlistButton(...args));
        pane.append(row);
    }
    function catalog(notice=''){
        const f=frame(false);f.msg.textContent=notice||'불러오는 중…';
        buttons(f.header,[
            ['새 목록','list-soft',()=>newList('empty')],
            ['현재 구성 저장','list-save',()=>newList('queue')]
        ]);
        const shelf=create('div','saved-catalog');f.pane.append(shelf);
        myPlaylistRequest().then(data=>{
            if(!f.live())return;
            f.msg.textContent=notice||(!data.length?'저장한 재생목록이 없습니다.':'');
            for(const item of data){
                const row=playlistButton('','saved-row',()=>detail(item.id));
                row.append(create('span','',item.name),create('span','',item.count+'곡  ›'));
                shelf.append(row);
            }
        }).catch(err=>{if(f.live())f.msg.textContent=err.message});
    }
    function newList(source){
        const f=frame(true);
        const input=myPlaylistInput(),help=create('div','list-hint',source==='queue'?'현재 재생목록의 구성과 순서를 저장합니다. 현재곡도 수록되어 있다면 포함됩니다.':'빈 재생목록을 만들고 이후 곡을 추가할 수 있습니다.');
        const save=playlistButton('저장','list-save',async()=>{
            if(busy||!input.value.trim())return;
            busy=true;save.disabled=input.disabled=true;
            try{
                const result=await myPlaylistRequest('',{source,name:input.value.trim()});
                if(f.live())detail(result.id,'저장했습니다.',result);
            }catch(err){if(f.live())f.msg.textContent=err.message}
            finally{if(f.live()){busy=false;save.disabled=input.disabled=false}}
        });
        input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();save.click()}};
        f.pane.append(input,help,save);input.focus({preventScroll:true});
    }
    function detail(id,notice='',saved=null){
        const f=frame(true);f.msg.textContent=saved?'저장 결과 확인 중…':notice||'불러오는 중…';
        myPlaylistRequest('/'+id).then(data=>{
            if(!f.live())return;
            if(saved && (data.id!==saved.id || data.name!==saved.name || data.count!==saved.count ||
                data.items.some((item,i)=>item.song_id!==saved.items[i]?.song_id))){
                f.msg.textContent='저장 직후 목록이 변경되었습니다. 내 재생목록에서 다시 확인해 주세요.';
                return;
            }
            f.msg.textContent=notice;
            const title=create('h4','my-list-title',data.name);
            const total=create('div','list-hint',data.count+'곡');
            const list=create('ol','list-songs my-list-songs');
            const ids=data.items.map(r=>r.song_id);
            async function mutate(path,payload,success='변경했습니다.'){
                if(busy)return;
                busy=true;f.pane.querySelectorAll('button,input,select').forEach(el=>el.disabled=true);
                try{
                    await myPlaylistRequest('/'+id+'/'+path,{...payload,revision:data.revision});
                    if(f.live())path==='delete'?catalog('재생목록을 삭제했습니다.'):detail(id,success);
                }catch(err){if(f.live())detail(id,err.message)}
                finally{if(f.live())busy=false}
            }
            function edit(i,step){
                const order=ids.slice();
                if(step===0)order.splice(i,1);
                else [order[i],order[i+step]]=[order[i+step],order[i]];
                mutate('edit',{song_ids:order});
            }
            data.items.forEach((track,i)=>{
                const row=create('li','list-entry');
                const song=create('div','list-track');
                song.append(create('div','list-name',track.title),create('div','list-artist',track.artist));
                const controls=create('div','my-list-track-actions');
                for(const [symbol,desc,step,disabled] of [['↑','위로',-1,i===0],['↓','아래로',1,i===ids.length-1],['×','목록에서 제거',0,false]]){
                    const b=playlistButton(symbol,'list-link',()=>edit(i,step));b.setAttribute('aria-label',track.title+' '+desc);b.disabled=disabled;controls.append(b);
                }
                row.append(create('span','list-number',String(i+1)),song,controls);list.append(row);
            });
            f.pane.append(title,total,list);
            if(!ids.length)f.pane.append(create('div','list-hint','신청 현황에서 이 재생목록으로 곡을 추가할 수 있습니다.'));
            const rename=myPlaylistInput(data.name);
            const renameBox=create('div','my-list-form');renameBox.hidden=true;
            renameBox.append(rename,playlistButton('이름 저장','list-save',()=>mutate('rename',{name:rename.value.trim()})));
            f.pane.append(renameBox);
            buttons(f.pane,[
                ['이름 변경','list-soft',()=>{renameBox.hidden=!renameBox.hidden;if(!renameBox.hidden)rename.focus()}],
                ['현재 구성으로 덮어쓰기','list-soft',()=>{if(window.confirm('저장된 목록을 현재 재생목록 구성으로 바꾸시겠습니까?'))mutate('overwrite',{source:'queue'})}],
                ['목록 삭제','list-link',()=>{if(window.confirm('이 재생목록만 삭제하시겠습니까? 음원과 다음 트랙은 유지됩니다.'))mutate('delete',{})}]
            ]);
            if(ids.length)buttons(f.pane,[
                ['재생목록에 추가','list-save',()=>{
                    if(busy)return;
                    showPlaylistDestination(view,f.pane,{source:'saved',source_id:id},data.name,
                        result=>detail(id,result),()=>detail(id));
                }]
            ]);
        }).catch(err=>{if(f.live())f.msg.textContent=err.message});
    }
    queueMicrotask(()=>catalog());
}
