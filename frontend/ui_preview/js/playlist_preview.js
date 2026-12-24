"use strict";

// 기존 곡 추가 폼은 그대로 두고, 같은 창 안에서 목록 조회 화면만 전환한다.
function installPlaylistPreview(view, body) {
    const modal = $('modal'), title = $('modalTitle');
    view.removeAddTabs?.();
    const tabs = create('div', 'add-mode-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', '추가 대상');
    const songPanel = create('section'), listPanel = create('section', 'list-preview');
    songPanel.append(...body.childNodes);
    body.append(songPanel, listPanel);

    function makeTab(key, label, panel) {
        const tab = create('button', '', label);
        tab.type = 'button';
        tab.id = key + 'Tab';
        panel.id = key + 'Panel';
        tab.setAttribute('role', 'tab');
        tab.setAttribute('aria-controls', panel.id);
        panel.setAttribute('role', 'tabpanel');
        panel.setAttribute('aria-labelledby', tab.id);
        tabs.append(tab);
        return tab;
    }
    const songTab = makeTab('songAdd', '곡 추가', songPanel);
    const listTab = makeTab('playlistAdd', '리스트 추가', listPanel);
    listTab.disabled = !!view.addWriteBusy;
    title.hidden = true;
    title.after(tabs);

    const label = create('label', 'list-url-label', 'YouTube Music 목록 URL');
    label.htmlFor = 'playlistUrl';
    const form = create('form', 'list-url-form');
    const input = create('input', 'field');
    input.id = label.htmlFor;
    input.type = 'url';
    input.maxLength = 2048;
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.placeholder = 'https://music.youtube.com/playlist?list=…';
    input.setAttribute('autocapitalize', 'none');
    input.setAttribute('enterkeyhint', 'go');
    const submit = create('button', 'list-lookup', '목록 조회');
    submit.type = 'submit';
    form.noValidate = true;
    form.append(input, submit);
    const hint = create('div', 'list-hint', '목록을 저장할 때 보관곡은 재사용하고, 나머지는 다운로드 후 지문을 확인합니다.');
    const message = create('div', 'list-message');
    message.setAttribute('role', 'status');
    message.setAttribute('aria-live', 'polite');
    const output = create('div', 'list-output');

    let pending = null;

    function busy(value) {
        submit.disabled = value;
        submit.textContent = value ? '조회 중…' : '목록 조회';
        output.setAttribute('aria-busy', String(value));
    }
    function cancel() {
        if (!pending) return;
        pending.abort();
        pending = null;
        busy(false);
        message.textContent = '';
    }
    function select(tab) {
        if (tab === listTab && view.addWriteBusy) return;
        if (tab === songTab) cancel();
        for (const button of [songTab, listTab]) {
            const active = button === tab;
            button.setAttribute('aria-selected', String(active));
            button.tabIndex = active ? 0 : -1;
        }
        songPanel.hidden = tab !== songTab;
        listPanel.hidden = tab !== listTab;
        modal.classList.toggle('playlist-mode', tab === listTab);
        if (tab===songTab) clearTimeout(timer);
        else if (currentId && !shelf.hidden) showDetail(currentId);
        title.textContent = tab.textContent;
        modal.scrollTop = 0;
    }
    songTab.onclick = () => select(songTab);
    listTab.onclick = () => select(listTab);
    tabs.onkeydown = event => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const next = event.key === 'Home' ? songTab : event.key === 'End' ? listTab
            : event.target === songTab ? listTab : songTab;
        if (next.disabled) return;
        select(next);
        next.focus();
    };

    const button = (text, cls, action) => {
        const control = create('button', cls, text);
        control.type = 'button';
        control.onclick = action;
        return control;
    };
    const library = button('저장 목록 ›', 'list-link', showLibrary);
    const heading = create('div', 'list-line');
    heading.append(label, library);
    const editor = create('div');
    editor.append(heading, form, hint, message, output);
    const shelf = create('div', 'saved-shelf');
    shelf.hidden = true;
    listPanel.append(editor, shelf);
    let timer = 0, page = 0, currentId = null, saving = false;
    select(songTab);
    const base = '/api/saved-playlists';

    async function request(path, body) {
        const controller = new AbortController();
        const limit = setTimeout(() => controller.abort(), 30000);
        try {
            const response = await fetch(base+path, {
                credentials:'same-origin', cache:'no-store', signal:controller.signal,
                method:body ? 'POST':'GET',
                headers:body ? {'Content-Type':'application/json'} : {},
                body:body ? JSON.stringify(body):undefined
            });
            const data = await response.json().catch(()=>null);
            if (!response.ok || !data) {
                if (response.status===404 && data?.detail==='Not Found') {
                    throw new Error('목록 저장 API가 없습니다. 서버를 재시작해 주세요.');
                }
                throw new Error(typeof data?.detail==='string' ? data.detail:'목록 요청을 처리할 수 없습니다.');
            }
            return data;
        } catch (error) {
            if (error instanceof TypeError || controller.signal.aborted) {
                throw new Error('서버 응답을 받지 못했습니다. 저장 목록에서 처리 상태를 확인해 주세요.');
            }
            throw error;
        } finally { clearTimeout(limit); }
    }
    function resetShelf(id = null) {
        clearTimeout(timer);
        currentId = id;
        page++;
        shelf.replaceChildren();
        modal.scrollTop = 0;
    }
    function showEditor() {
        resetShelf();
        editor.hidden = false;
        shelf.hidden = true;
    }
    function openShelf(id) {
        cancel();
        resetShelf(id);
        editor.hidden = true;
        shelf.hidden = false;
        const header = create('div', 'list-line');
        header.append(id ? button('‹ 저장 목록','list-link',showLibrary) : create('strong','','저장 목록'),
            button('목록 조회로','list-link',showEditor));
        const alert = create('div','list-message');
        alert.setAttribute('role','status');
        alert.textContent = '불러오는 중…';
        const pane = create('div');
        shelf.append(header,alert,pane);
        return {ticket:page,alert,pane};
    }
    async function showLibrary() {
        if (saving) return;
        const {ticket,alert,pane} = openShelf(null);
        try {
            const lists = await request('');
            if (page!==ticket) return;
            alert.textContent = lists.length ? '' : '아직 저장한 목록이 없습니다.';
            pane.className = 'saved-catalog';
            for (const item of lists) {
                const row = button('', 'saved-row', ()=>showDetail(item.id));
                row.append(create('span','',item.name),create('span','',
                    (item.active?'가져오는 중 · ':'')+item.ready+'곡  ›'));
                pane.append(row);
            }
        } catch (error) { alert.textContent = error.message; }
    }
    function showDetail(id) {
        const {ticket,alert,pane} = openShelf(id);
        const header = create('div','list-summary');
        const name = create('h4'), counts = create('div');
        header.append(name,counts);
        const bar = create('progress','saved-progress');
        bar.setAttribute('aria-label','처리 진행률');
        const rows = create('ol','list-songs');
        rows.tabIndex = 0;
        const actions = create('div','saved-actions');
        const info = create('div','list-hint');
        pane.append(header,bar,rows,actions,info);
        let writing=false, last='', notice='';
        async function action(path) {
            if (writing || ticket!==page) return;
            writing=true;
            clearTimeout(timer);
            actions.querySelectorAll('button').forEach(b=>b.disabled=true);
            try {
                const result = await request('/'+id+'/'+path,{});
                if (path==='append') {
                    notice = result.added ? '다음 트랙에 '+result.added+'곡을 추가했습니다.' : '추가할 수 있는 새 곡이 없습니다.';
                    view.scheduleStatusRefresh?.(true,0);
                }
            } catch (error) { notice=error.message; }
            finally { writing=false;last='';update(); }
        }
        function draw(data) {
            const labels = {queued:'대기', working:'처리 중', new:'신규', reused:'보관곡', review:'중복 확인',
                failed:'실패', cancelled:'취소', duplicate:'중복 제외'};
            const phases = {importing:'다운로드',fingerprinting:'지문 검사',analyzing:'분석 중'};
            const tally = {};
            const oldScroll = rows.scrollTop;
            const focused = document.activeElement?.dataset?.review;
            const fragment = document.createDocumentFragment();
            for (const item of data.items) {
                tally[item.state]=(tally[item.state]||0)+1;
                const row=create('li','list-entry');
                const song=create('div','list-track');
                song.append(create('div','list-name',item.title),create('div','list-artist',item.error||item.artist));
                const text=item.state==='working' ? phases[item.phase]||labels.working : labels[item.state];
                let status=create('span',item.state==='failed'?'list-issue':'list-time',text);
                if (item.state==='review' && view.songReview) {
                    status=button('중복 확인','list-link',async()=>{
                        await view.refreshPanel();
                        if (page===ticket) view.songReview.open(item);
                    });
                    status.dataset.review=item.request_id;
                }
                row.append(create('span','list-number',String(item.position)),song,status);
                fragment.append(row);
            }
            rows.replaceChildren(fragment);
            rows.scrollTop=oldScroll;
            if (focused) Array.from(rows.querySelectorAll('[data-review]')).find(b=>b.dataset.review===focused)?.focus({preventScroll:true});
            const total=data.items.length, ready=(tally.reused||0)+(tally.new||0);
            const done=total-(tally.queued||0)-(tally.working||0)-(tally.review||0);
            bar.max=total;bar.value=done;
            name.textContent=data.name;
            counts.textContent=[(data.active?'처리 중 ':tally.queued?'일시정지 ':'')+done+'/'+total,
                ...['reused','new','review','failed','duplicate','cancelled'].filter(k=>tally[k]).map(k=>labels[k]+' '+tally[k])].join(' · ');
            actions.replaceChildren();
            if (data.active) {
                const pause=button(data.pausing?'정지 예약됨':'일시정지','list-soft',()=>action('pause'));
                pause.disabled=data.pausing;
                actions.append(pause);
            } else if (tally.queued) {
                actions.append(button('이어서 가져오기','list-save',()=>action('resume')));
            } else {
                if (tally.failed) actions.append(button('실패한 곡 재시도','list-soft',()=>action('retry')));
                if (ready && !tally.review && !tally.working) {
                    actions.append(button('다음 트랙에 추가','list-save',()=>action('append')));
                }
            }
            info.textContent=data.active ? '창을 닫아도 계속 처리합니다. 일시정지는 현재 곡 처리 후 적용됩니다.'
                : tally.review ? '중복 확인을 눌러 같은 녹음인지 확인해 주세요.'
                : tally.queued ? '남은 곡은 이어서 가져올 수 있습니다.'
                : ready+'곡 저장됨 · 다음 트랙에는 직접 추가할 때만 반영됩니다.';
        }
        async function update() {
            if (page!==ticket || !modal.open || listPanel.hidden || writing) return;
            clearTimeout(timer);
            try {
                const data=await request('/'+id);
                if (page!==ticket || writing || listPanel.hidden) return;
                alert.textContent=notice;
                const stamp=JSON.stringify(data);
                if (stamp!==last) { draw(data); last=stamp; }
                if (data.active || data.items.some(item=>['review','working'].includes(item.state))) {
                    timer=setTimeout(update,2500);
                }
            } catch (error) {
                if (page===ticket) {alert.textContent=error.message;timer=setTimeout(update,8000);}
            }
        }
        update();
    }

    function render(data) {
        if (!Array.isArray(data?.items) || data.count !== data.items.length ||
            data.items.some(item => !Number.isInteger(item?.position) || typeof item.title !== 'string')) {
            throw new Error('목록 응답을 확인할 수 없습니다. 다시 조회해 주세요.');
        }
        const summary = create('div','list-summary');
        const name = create('input','list-name-input');
        name.type = 'text';
        name.maxLength = 200;
        name.value = (data.title || '제목 없는 재생목록').slice(0,200);
        name.setAttribute('aria-label','저장할 목록 이름');
        name.title='목록 이름 수정';
        const heading = create('div','list-line');
        const info=[data.owner,data.count+'곡'];
        if (data.unavailable_count) info.push('접근 불가 '+data.unavailable_count+'곡');
        const tools = create('div','list-pick-tools');
        const exclude = button('보관곡 제외','list-link list-exclude',toggleKnown);
        const all = button('전체 해제','list-link list-all',toggleAll);
        tools.append(exclude,all);
        heading.append(create('span','',info.filter(Boolean).join(' · ')),tools);
        summary.append(name,heading);
        output.append(summary);
        hint.hidden=true;
        message.textContent=data.partial?'일부 곡이 누락되었을 수 있습니다. 불러온 항목만 저장됩니다.'
            : data.count?'':'이 목록에서 확인할 수 있는 수록곡이 없습니다.';
        if (!data.count) { tools.hidden=true; return; }
        const rows=create('ol','list-songs');
        rows.tabIndex=0;
        rows.setAttribute('aria-label','원본 수록 순서와 저장할 곡 선택');
        // 화면에 아직 그리지 않은 101번째 이후 곡도 선택 대상에 넣는다.
        const selectable=data.items.filter(item=>item.video_id && !item.unavailable_reason);
        const chosen=new Set(selectable.map(item=>item.position));
        // 조회 때 출처가 확인된 곡만 대상으로 한다. 지문 검사가 필요한 곡은 유지한다.
        const knownItems=selectable.filter(item=>item.known_source===true);
        const excluded=new Set();
        exclude.hidden=!knownItems.length;
        const footer=create('div','list-footer');
        const report=create('div','list-selection');
        const save=button('','list-save',submitSelection);
        const more=button('','list-more',()=>{
            const start=rows.children.length;
            appendRows();
            rows.focus({preventScroll:true});
            const first=rows.children[start];
            if(first)rows.scrollTop=first.offsetTop-rows.firstElementChild.offsetTop;
        });
        const seen=new Set();
        let offset=0;
        function counts() {
            const selected=selectable.filter(item=>chosen.has(item.position));
            const unique=new Map(selected.map(item=>[item.video_id,item]));
            const known=[...unique.values()].filter(item=>item.known_source).length;
            return {known,count:unique.size,duplicates:selected.length-unique.size};
        }
        function sync() {
            const {known,count,duplicates}=counts();
            exclude.textContent=excluded.size?'제외 취소':'보관곡 제외';
            exclude.title=excluded.size?'이번에 제외한 보관곡만 다시 선택합니다.':'보관곡으로 확인된 곡을 새 목록에서만 제외합니다.';
            exclude.disabled=saving||(!known&&!excluded.size);
            all.textContent=chosen.size===selectable.length?'전체 해제':'전체 선택';
            all.disabled=saving||!selectable.length;
            save.disabled=saving||!count||!name.value.trim()||!data.token;
            save.textContent=saving?'저장 중…':count+'곡 새 목록에 저장';
            // 동일 영상이 여러 번 수록된 경우에도 저장 버튼과 같은 단위로 센다.
            const removed=excluded.size&&!known
                ? new Set(knownItems.filter(item=>excluded.has(item.position)).map(item=>item.video_id)).size : 0;
            const status=removed?'보관곡 제외 '+removed:'보관곡 일치 '+known;
            report.textContent=[status, '다운로드 후 확인 '+(count-known),
                duplicates?'동일 영상 제외 '+duplicates:''].filter(Boolean).join(' · ');
        }
        function syncRows() {
            rows.querySelectorAll('.list-check').forEach(box=>box.checked=chosen.has(Number(box.value)));
            sync();
        }
        function toggleKnown() {
            // 직접 해제한 곡은 제외 취소를 눌러도 다시 선택되지 않도록 위치를 따로 기억한다.
            if (excluded.size) {
                excluded.forEach(position=>chosen.add(position));
                excluded.clear();
            } else {
                for (const {position} of knownItems) {
                    if (chosen.delete(position)) excluded.add(position);
                }
            }
            syncRows();
        }
        function toggleAll() {
            excluded.clear();
            if (chosen.size===selectable.length) chosen.clear();
            else selectable.forEach(item=>chosen.add(item.position));
            syncRows();
        }
        function appendRows() {
            const end=Math.min(offset+100,data.count);
            const fragment=document.createDocumentFragment();
            for (;offset<end;offset++) {
                const item=data.items[offset];
                const row=create('li','list-choice');
                const line=create('label','list-entry');
                const number=create('span','list-number',String(item.position));
                const text=create('span','list-track');
                const by=item.artist_source==='channel'?'채널 · '+item.artist:item.artist;
                const repeated=item.video_id&&seen.has(item.video_id);
                const blocked=!!item.unavailable_reason||!item.video_id;
                if(!blocked)seen.add(item.video_id);
                const detail=[by||(!blocked?'가수 정보 없음':''),item.known_source?'보관곡':'',repeated?'동일 영상 재수록':''];
                text.append(create('span','list-name',item.title),create('span','list-artist',detail.filter(Boolean).join(' · ')));
                const duration=Number.isFinite(item.duration)?Math.round(item.duration):0;
                const status=create('span',blocked?'list-issue':'list-time',item.unavailable_reason||(duration?formatTime(duration):'—'));
                const check=create('input','list-check');
                check.type='checkbox';
                check.value=String(item.position);
                check.checked=chosen.has(item.position);
                check.disabled=blocked;
                check.setAttribute('aria-label',item.position+'번 '+item.title+' 선택');
                check.onchange=()=>{
                    excluded.delete(item.position);
                    if(check.checked)chosen.add(item.position);
                    else chosen.delete(item.position);
                    sync();
                };
                line.append(number,text,status,check);
                row.append(line);
                fragment.append(row);
            }
            rows.append(fragment);
            more.hidden=offset>=data.count;
            more.textContent='더 보기 ('+offset+'/'+data.count+')';
        }
        async function submitSelection() {
            if (saving || save.disabled) return;
            const body={token:data.token,name:name.value.trim(),positions:[...chosen]};
            if (!body.positions.length || !body.name) return;
            saving=true;
            name.disabled=input.disabled=submit.disabled=library.disabled=more.disabled=true;
            rows.querySelectorAll('.list-check:enabled').forEach(c=>{c.dataset.writing='1';c.disabled=true;});
            sync();
            try {
                const result=await request('',body);
                view.scheduleStatusRefresh?.(true);
                if (!listPanel.isConnected || !modal.open) return;
                input.value='';
                output.replaceChildren();
                hint.hidden=false;
                message.textContent='';
                showDetail(result.id);
            } catch (error) {
                message.textContent=error.message;
            } finally {
                saving=false;
                name.disabled=input.disabled=submit.disabled=library.disabled=more.disabled=false;
                rows.querySelectorAll('[data-writing]').forEach(c=>{delete c.dataset.writing;c.disabled=false;});
                sync();
            }
        }
        name.oninput=sync;
        if (!data.token) message.textContent='새 저장 API가 반영되지 않았습니다. 서버를 재시작해 주세요.';
        footer.append(report,save);
        output.append(rows,more,footer);
        appendRows();
        sync();
    }

    input.oninput = () => {
        cancel();
        output.replaceChildren();
        message.textContent = '';
        hint.hidden = false;
    };
    form.onsubmit = async event => {
        event.preventDefault();
        if (saving || pending || listPanel.hidden || !modal.open) return;
        const url = input.value.trim();
        if (!url) {
            message.textContent = '플레이리스트 공유 URL을 입력해 주세요.';
            input.focus();
            return;
        }
        // 휴대폰에서 키보드가 결과 목록을 가리지 않도록 한다.
        if (document.activeElement === input && window.matchMedia('(pointer: coarse)').matches) input.blur();
        const controller = new AbortController();
        pending = controller;
        const current = () => pending === controller && modal.open && listPanel.isConnected && !listPanel.hidden;
        const timer = setTimeout(() => controller.abort(), 75000);
        output.replaceChildren();
        hint.hidden = false;
        message.textContent = '수록곡을 원래 순서대로 불러오는 중입니다.';
        busy(true);
        try {
            // 미리보기 전용 요청만 전송한다. 신청, 등록, 대기열 API는 호출하지 않는다.
            const response = await fetch('/api/music/playlist-preview', {
                method: 'POST', credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
                headers: {'Content-Type': 'application/json', Accept: 'application/json'},
                body: JSON.stringify({source_url: url})
            });
            const data = await response.json().catch(() => null);
            if (!current()) return;
            if (!response.ok || !data) {
                const reason = typeof data?.detail === 'string' ? data.detail : '목록 조회에 실패했습니다. 접속 상태와 주소를 확인해 주세요.';
                throw new Error(reason==='Not Found'?'목록 조회 API가 없습니다. 서버를 재시작해 주세요.':reason);
            }
            render(data);
        } catch (error) {
            if (current()) {
                output.replaceChildren();
                hint.hidden = false;
                message.textContent = controller.signal.aborted ? '목록 조회 시간이 초과되었습니다. 다시 시도해 주세요.'
                    : error instanceof TypeError ? '서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.' : error.message;
            }
        } finally {
            clearTimeout(timer);
            if (pending === controller) {
                pending = null;
                busy(false);
            }
        }
    };
    // 다른 창에 추가 탭이 남거나, 닫힌 뒤 도착한 응답이 다시 표시되지 않도록 정리한다.
    function removeTabs() {
        clearTimeout(timer);
        page++;
        cancel();
        modal.removeEventListener('close', removeTabs);
        modal.classList.remove('playlist-mode');
        tabs.remove();
        title.hidden = false;
        output.replaceChildren();
        input.value = '';
        view.removeAddTabs = null;
    }
    view.removeAddTabs = removeTabs;
    modal.addEventListener('close', removeTabs);
}
