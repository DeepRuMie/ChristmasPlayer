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

// 신청 현황에서 추가할 위치를 선택한다.
function showPlaylistDestination(host,source,name,onDone,onCancel,onImportMerge){
    const box=create('div','my-list-form');
    const message=create('div','list-message');message.setAttribute('role','status');
    const mode=myPlaylistSelect('저장 방식 선택',[
        ['new','새 플레이리스트로 저장'],['merge','기존 플레이리스트에 합치기'],
        ['history','다른 신청 목록에 합치기']
    ]);
    mode.value='new';
    const input=myPlaylistInput(myPlaylistNameSuggestion(name));
    const target=myPlaylistSelect('재생목록 선택',[]);
    const help=create('div','list-hint');
    const buttons=create('div','saved-actions');
    let lists=[],loading=true,busy=false;
    const back=playlistButton('돌아가기','list-soft',()=>{if(!busy)onCancel()});
    const apply=playlistButton('확인','list-save',async()=>{
        if(apply.disabled||busy)return;
        const choice=mode.value;
        if(choice==='history'){onImportMerge();return}
        busy=true;render();
        try{
            let result,notice;
            if(choice==='new'){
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
        apply.textContent=choice==='history'?'신청 목록 선택':choice==='new'?'저장':'합치기';
        help.textContent=choice==='history'?'신청 현황의 다른 목록에 합칩니다. 저장된 플레이리스트는 변경되지 않습니다.':
            choice==='new'?'다음 트랙을 바꾸지 않고 별도로 저장합니다.':
            choice==='merge'?(loading?'불러오는 중…':lists.length?'중복 곡은 제외하고 원본은 유지합니다.':'선택할 플레이리스트가 없습니다.'):'';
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
    $('modalTitle').textContent='저장된 플레이리스트';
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
        if(back)header.append(playlistButton('‹ 저장된 플레이리스트','list-link',()=>{if(!busy)catalog()}));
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
            ['빈 목록 만들기','list-soft',()=>newList('empty')],
            ['다음 트랙 저장','list-save',()=>newList('queue')]
        ]);
        const shelf=create('div','saved-catalog');f.pane.append(shelf);
        myPlaylistRequest().then(data=>{
            if(!f.live())return;
            f.msg.textContent=notice||(!data.length?'저장한 재생목록이 없습니다.':'');
            for(const item of data){
                const row=playlistButton('','saved-row',()=>detail(item.id));
                row.append(create('span','',item.name),create('span','',item.count+'곡  ›'));
                const line=create('div','playlist-library-row');
                const menu=create('div','my-list-form');
                menu.hidden=true;
                const more=playlistButton('⋯','playlist-more',()=>{
                    const open=menu.hidden;
                    for(const other of shelf.querySelectorAll('.my-list-form'))other.hidden=true;
                    for(const b of shelf.querySelectorAll('.playlist-more'))b.setAttribute('aria-expanded','false');
                    menu.hidden=!open;
                    more.setAttribute('aria-expanded',String(open));
                    if(open)menu.scrollIntoView({block:'nearest'});
                });
                more.setAttribute('aria-label',item.name+' 관리');
                more.setAttribute('aria-expanded','false');
                const input=myPlaylistInput(item.name);
                const form=create('div','my-list-form');
                form.hidden=true;
                async function change(action,body,notice){
                    if(busy||!f.live())return;
                    busy=true;
                    const controls=[...root.querySelectorAll('button,input')];
                    controls.forEach(el=>el.disabled=true);
                    try{
                        await myPlaylistRequest('/'+item.id+'/'+action,{...body,revision:item.revision});
                        if(f.live())catalog(notice);
                    }catch(err){if(f.live())catalog(err.message)}
                    finally{if(f.live()){busy=false;controls.forEach(el=>el.disabled=false)}}
                }
                form.append(input,playlistButton('이름 저장','list-save',()=>{
                    if(input.value.trim())change('rename',{name:input.value.trim()},'이름을 변경했습니다.');
                }));
                buttons(menu,[
                    ['이름 변경','list-soft',()=>{form.hidden=!form.hidden;if(!form.hidden)input.focus()}],
                    ['현재 구성으로 덮어쓰기','list-soft',()=>{
                        if(window.confirm('「'+item.name+'」 '+item.count+'곡을 현재 다음 트랙 구성으로 덮어쓸까요? 기존 구성은 사라집니다.'))change('overwrite',{source:'queue'},'다음 트랙 구성을 저장했습니다.');
                    }],
                    ['목록 삭제','list-link',()=>{
                        if(window.confirm('「'+item.name+'」 목록만 삭제할까요? 음원과 다음 트랙은 유지됩니다.'))change('delete',{},'목록을 삭제했습니다.');
                    }]
                ]);
                menu.append(form);
                line.append(row,more);
                shelf.append(line,menu);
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
                f.msg.textContent='저장 직후 목록이 변경되었습니다. 저장된 플레이리스트에서 다시 확인해 주세요.';
                return;
            }
            f.msg.textContent=notice;
            const title=create('h4','my-list-title',data.name);
            const total=create('div','list-hint',data.count+'곡');
            const list=create('ol','list-songs my-list-songs');
            async function transfer(mode){
                if(busy||!f.live())return;
                if(mode==='replace'&&!window.confirm('다음 트랙을 「'+data.name+'」 구성으로 교체할까요? 저장된 목록은 유지됩니다.'))return;
                busy=true;
                const controls=root.querySelectorAll('button');
                controls.forEach(el=>el.disabled=true);
                try{
                    const result=await myPlaylistTransfer(view,{source:'saved',source_id:id},mode);
                    if(!f.live())return;
                    let status=mode==='replace'?'다음 트랙을 '+result.count+'곡으로 교체했습니다.':result.added+'곡을 다음 트랙에 추가했습니다.';
                    if(result.skipped)status+=' 중복 또는 재생 불가 '+result.skipped+'곡 제외.';
                    if(result.refreshPending)status+=' 화면을 다시 조회합니다.';
                    f.msg.textContent=status;
                }catch(err){if(f.live())f.msg.textContent=err.message}
                finally{if(f.live()){busy=false;controls.forEach(el=>el.disabled=false)}}
            }
            data.items.forEach((track,i)=>{
                const row=create('li','list-entry');
                const song=create('div','list-track');
                song.append(create('div','list-name',track.title),create('div','list-artist',track.artist));
                row.append(create('span','list-number',String(i+1)),song);
                list.append(row);
            });
            f.pane.append(title,total);
            if(data.count)buttons(f.pane,[
                ['다음 트랙으로 교체','list-save',()=>transfer('replace')],
                ['다음 트랙에 추가','list-soft',()=>transfer('append')]
            ]);
            else f.pane.append(create('div','list-hint','빈 목록입니다. 신청 현황에서 곡을 추가할 수 있습니다.'));
            f.pane.append(list);
        }).catch(err=>{if(f.live())f.msg.textContent=err.message});
    }
    queueMicrotask(()=>catalog());
}
