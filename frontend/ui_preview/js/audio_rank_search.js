"use strict";

// 실제 서버의 곡 추가 화면에만 음원 우선 검색을 연결한다.
// 기존 재생 엔진, 상태 관리, URL 조회 API, 모의 UI는 변경하지 않는다.
(() => {
    if (location.protocol === 'file:') return;

    const LIMIT = 10;
    // 기존 API의 요청당 최대 후보 수는 25개이다. 목록은 10개씩 추가한다.
    const MAX_SEARCH_LIMIT = 25;
    const VIDEO_ID = /^[A-Za-z0-9_-]{11}$/;
    const validTrack = t => t && typeof t.title === 'string' &&
        typeof t.artist === 'string' && typeof t.source_url === 'string' &&
        typeof t.video_id === 'string' && VIDEO_ID.test(t.video_id);

    // 서버 응답에 MV 또는 반복 재생 후보가 남아 있어도 검색 목록에 표시하지 않는다.
    // 영문 단어는 숫자와 붙은 표기까지 허용하되 Christmas 등의 단어 내부와는 구분한다.
    const MV_MARKER = /\[\s*mv\s*\]|\(\s*mv\s*\)/i;
    const REPEAT_MARKER = /시간|반복|(?:^|[^a-z])(?:hours?|hrs?)(?=$|[^a-z])/i;
    // 방송사 이름은 가수명과 채널명에서만 검사한다. 대소문자를 구분하지 않는다.
    const BROADCASTER_MARKER = /KBS|MBC|SBS/i;
    const hasExcludedMarker = row => [row?.title, row?.video_title].some(
        value => typeof value === 'string' && (MV_MARKER.test(value) || REPEAT_MARKER.test(value))) ||
        [row?.artist, row?.channel_name].some(
            value => typeof value === 'string' && BROADCASTER_MARKER.test(value));

    // 마지막 곡 추가 방식만 브라우저에 보관한다. 저장소를 사용할 수 없어도 같은 페이지에서는 기억한다.
    const ADD_TYPE_KEY = 'christmasPlayer.lastAddType';
    let lastAddType = 'search';
    try {
        const saved = localStorage.getItem(ADD_TYPE_KEY);
        if (saved === 'search' || saved === 'url') lastAddType = saved;
    } catch { /* 저장소 접근이 제한되면 기본값을 유지한다. */ }
    const rememberAddType = value => {
        lastAddType = value;
        try { localStorage.setItem(ADD_TYPE_KEY, value); }
        catch { /* 현재 페이지의 선택은 그대로 유지한다. */ }
    };

    // 각 검색의 유효 후보는 제공자 순서대로 유지하고 동일 영상 ID만 제거한다.
    function uniqueCandidates(rows, depth) {
        const seen = new Set();
        const items = [];
        for (const row of rows) {
            if (!validTrack(row) || hasExcludedMarker(row) || seen.has(row.video_id)) continue;
            seen.add(row.video_id);
            items.push(row);
            if (items.length === depth) break;
        }
        return items;
    }

    // 합집합에서 순위 합산 → 공통 여부 → 최악 순위 → A 순위 → 영상 ID 순으로 정렬한다.
    function fuseRankedLists(first, second, depth) {
        const missingRank = depth + 1;
        const union = new Map();
        [first, second].forEach((rows, side) => {
            rows.forEach((row, index) => {
                let item = union.get(row.video_id);
                if (!item) {
                    item = { row, ranks: [missingRank, missingRank] };
                    union.set(row.video_id, item);
                } else {
                    // 한쪽에서 누락된 표시용 가수명과 썸네일만 다른 응답으로 보완한다.
                    item.row = { ...item.row,
                        artist: item.row.artist || row.artist,
                        thumbnail_url: item.row.thumbnail_url || row.thumbnail_url };
                }
                item.ranks[side] = index + 1;
            });
        });
        const ranked = [...union.values()].map(item => ({
            ...item,
            sum: item.ranks[0] + item.ranks[1],
            common: item.ranks.every(rank => rank < missingRank) ? 1 : 0,
            worst: Math.max(...item.ranks)
        }));
        ranked.sort((a, b) => a.sum - b.sum || b.common - a.common ||
            a.worst - b.worst || a.ranks[0] - b.ranks[0] ||
            (a.row.video_id < b.row.video_id ? -1 : a.row.video_id > b.row.video_id ? 1 : 0));
        return ranked.map(item => item.row);
    }

    // 기존 API는 q, title, artist 순서로 비어 있지 않은 검색어를 합친다.
    // A는 title + artist, B는 q(가수명) + title을 전달하여 검색어 순서를 바꾼다.
    // 두 HTTP 요청은 하나의 조회 잠금 안에서 병렬 실행하고 모두 종료된 뒤 통합한다.
    async function searchRanked(provider, song, singer, depth, previouslyExcluded) {
        const searches = [{ title: song, artist: singer }];
        if (singer) searches.push({ q: singer, title: song });
        return provider._lookup(async () => {
            const settled = await Promise.allSettled(searches.map(async fields => {
                const params = new URLSearchParams();
                for (const [key, value] of Object.entries(fields)) {
                    if (value) params.set(key, value);
                }
                params.set('limit', String(depth));
                const response = await provider._request('GET', `/api/music/search?${params}`);
                if (!Array.isArray(response?.items)) throw new Error('검색 결과 형식이 올바르지 않습니다.');
                return response.items;
            }));
            const successful = settled.filter(result => result.status === 'fulfilled');
            if (!successful.length) throw settled[0].reason;
            // 어느 검색에서든 제외 표기가 발견된 영상 ID는 이후 추가 조회에서도 제외한다.
            const excluded = new Set(previouslyExcluded);
            for (const result of successful) {
                for (const row of result.value) {
                    if (validTrack(row) && hasExcludedMarker(row)) excluded.add(row.video_id);
                }
            }
            const lists = successful.map(result => uniqueCandidates(
                result.value.filter(row => !excluded.has(row?.video_id)), depth));
            // 한쪽 요청이 실패했을 때는 실패한 검색의 순위 페널티를 부여하지 않는다.
            const items = lists.length === 2
                ? fuseRankedLists(lists[0], lists[1], depth)
                : lists[0];
            return { items, excluded, partial: successful.length !== searches.length };
        });
    }

    // 실제 서버용 곡 추가 화면만 교체한다. 기존 모의 화면의 마크업과 등록 흐름을 재사용한다.
    ChristmasPlayerAudioView.prototype.openAdd = function (body) {
        ChristmasPlayerPreview.prototype.openAdd.call(this, body);
        const el = id => body.querySelector('#' + id);
        const search = el('addSearch'), url = el('addUrl'), query = el('addQuery');
        const find = el('addFind'), results = el('results');
        const meta = el('metadata'), preview = el('metaPreview'), title = el('metaTitle');
        const artist = el('metaArtist'), source = el('metaSource');
        const message = el('addError'), confirm = el('addConfirm'), note = body.querySelector('.note');

        // 기존 입력 필드의 디자인을 재사용하고 가수명 입력란만 한 줄 추가한다.
        const fields = create('div');
        Object.assign(fields.style, { display: 'flex', flexDirection: 'column', flex: '1', minWidth: '0', gap: '.7em' });
        const artistQuery = create('input', 'field');
        artistQuery.id = 'addArtistQuery';
        artistQuery.type = 'text';
        artistQuery.maxLength = 200;
        artistQuery.placeholder = '가수명 (선택)';
        artistQuery.autocomplete = 'off';
        artistQuery.setAttribute('aria-label', '가수명 (선택)');
        query.before(fields);
        fields.append(query, artistQuery);

        // 목록 아래에 별도 추가 조회 영역을 두고 기존 입력·상세 확인 배치를 유지한다.
        const moreArea = create('div');
        moreArea.id = 'searchMoreArea';
        moreArea.hidden = true;
        const moreButton = create('button', 'primary', '더 로드');
        moreButton.id = 'searchMore';
        moreButton.type = 'button';
        const moreStatus = create('div', 'message');
        moreStatus.id = 'searchMoreStatus';
        moreStatus.setAttribute('role', 'status');
        moreArea.append(moreButton, moreStatus);
        results.after(moreArea);

        let type = lastAddType, selected = null, generation = 0, activeSearch = null;
        let loadingMore = false;
        const remaining = session => session.pool.filter(row => !session.shown.has(row.video_id));
        const canLoadMore = session => !!session && (session.depth < MAX_SEARCH_LIMIT || remaining(session).length > 0 || session.partial);
        const live = () => results.isConnected && $('modal').open && this.panel === 'add';
        const writing = () => !!(this.addWriteBusy || this.panelWriteBusy || this.queueWriteBusy || this.pendingSettings?.length);
        const updateNote = () => {
            note.textContent = type === 'url'
                ? 'URL에서 가져온 곡명과 가수명을 확인하고 필요하면 수정해 주세요. 이용 권한과 원본 서비스 이용 조건을 확인한 뒤 곡 추가를 눌러 주세요.'
                : '곡명은 필수, 가수명은 선택입니다. 검색 결과는 추정 정보이며, 후보를 선택하면 URL에서 상세 정보를 조회합니다. 이용 권한과 원본 서비스 이용 조건을 확인한 뒤 곡 추가를 눌러 주세요.';
        };
        const controls = () => {
            const busy = writing();
            const listTab = $('playlistAddTab');
            if (listTab) listTab.disabled = !!this.addWriteBusy;
            find.disabled = !!this.addLookupBusy || busy;
            search.disabled = url.disabled = query.disabled = artistQuery.disabled = title.disabled = artist.disabled = busy;
            confirm.disabled = busy || !!this.addLookupBusy || !selected || !!this.addUncertain || !this.provider.initialized || this.provider.stale;
            confirm.textContent = busy ? '신청 중…' : '곡 추가';
            results.querySelectorAll('button.result-row').forEach(row => { row.disabled = busy || !!this.addLookupBusy; });
            moreArea.hidden = type !== 'search' || !activeSearch;
            moreButton.style.display = canLoadMore(activeSearch) ? '' : 'none';
            moreButton.disabled = busy || !!this.addLookupBusy || !canLoadMore(activeSearch);
            moreButton.textContent = loadingMore ? '추가 조회 중…' : '더 로드';
            if (this.addUncertain) note.textContent = '이전 신청 결과를 확정하지 못했습니다. 신청 현황과 수록곡을 확인한 후 페이지를 새로고침해 주세요. 같은 요청을 즉시 재전송하지 마세요.';
        };
        this.addFormUpdate = controls;
        const reset = () => {
            // 새 검색, URL 입력 수정, 탭 변경 후 돌아온 이전 조회 응답은 사용하지 않는다.
            generation++;
            selected = null;
            activeSearch = null;
            moreStatus.textContent = '';
            results.replaceChildren();
            body.querySelector('.candidate-lookup-status')?.remove();
            meta.hidden = true;
            message.textContent = '';
            controls();
        };
        const setType = value => {
            type = value;
            rememberAddType(value);
            search.setAttribute('aria-pressed', String(type === 'search'));
            url.setAttribute('aria-pressed', String(type === 'url'));
            query.value = '';
            artistQuery.value = '';
            artistQuery.hidden = type === 'url';
            query.maxLength = type === 'search' ? 200 : 2048;
            query.placeholder = type === 'search' ? '곡명 (필수)' : 'https://music.youtube.com/...';
            query.setAttribute('aria-label', type === 'search' ? '곡명 (필수)' : '음원 URL');
            query.setAttribute('aria-required', 'true');
            putIcon(find, type === 'search' ? 'search' : 'arrow');
            updateNote();
            // 곡 검색에서는 상세 확인 폼을 검색란과 후보 목록 사이에 배치한다.
            // URL 직접 입력은 기존 표시 순서를 그대로 유지한다.
            if (type === 'search') results.before(meta);
            else results.after(meta);
            reset();
        };
        const showMeta = t => {
            if (!live() || this.addWriteBusy) return;
            selected = t;
            meta.hidden = false;
            preview.replaceChildren();
            const row = create('div', 'result-row');
            row.append(this.lookupThumb(t), this.trackText(t));
            preview.append(row);
            title.value = t.title;
            artist.value = t.artist;
            source.textContent = t.source_url;
            message.textContent = '';
            if (t.metadata_status === 'incomplete') message.textContent = '일부 정보가 누락되어 있습니다. 곡명을 확인해 주세요.';
            controls();
        };
        const selectCandidate = async candidate => {
            if (!live() || type !== 'search' || this.addLookupBusy || writing() || this.gestureBusy) return;
            const ticket = ++generation;
            selected = null;
            meta.hidden = true;
            message.textContent = '';
            body.querySelector('.candidate-lookup-status')?.remove();
            const status = create('div', 'message candidate-lookup-status', '선택한 곡의 상세 정보 조회 중…');
            status.setAttribute('role', 'status');
            // 목록 하단의 곡을 선택해도 검색란 바로 아래에서 조회 상태를 확인할 수 있게 한다.
            meta.before(status);
            $('modal').scrollTop = 0;
            this.addLookupBusy = true;
            controls();
            try {
                // 후보 목록에는 추정 정보만 표시하고 선택된 영상에 대해서만 상세 조회한다.
                const data = await this.provider.metadata(candidate.source_url);
                if (!live() || ticket !== generation) return;
                if (!validTrack(data) || data.video_id !== candidate.video_id) throw new Error('선택한 영상의 메타데이터 응답이 올바르지 않습니다.');
                status.remove();
                showMeta(data);
                // 상세 폼이 나타날 때 목록의 기존 스크롤 위치에 가려지지 않도록 한다.
                $('modal').scrollTop = 0;
            } catch (error) {
                if (live() && ticket === generation) status.textContent = this.musicError(error, 'url');
            } finally {
                this.addLookupBusy = false;
                this.addFormUpdate?.();
            }
        };
        // 추가 조회에서 이미 표시한 결과는 재정렬하지 않고 새 후보만 목록 하단에 붙인다.
        const mergeBatch = (session, data, depth) => {
            session.depth = depth;
            session.partial = data.partial;
            session.excluded = data.excluded;
            const combined = new Map();
            for (const row of [...data.items, ...session.pool]) {
                if (!session.excluded.has(row.video_id) && !combined.has(row.video_id)) combined.set(row.video_id, row);
            }
            session.pool = [...combined.values()];
            // 나중에 동일 영상의 제외 표기가 확인된 경우에만 기존 목록에서 제거한다.
            for (const row of results.querySelectorAll('button.result-row')) {
                if (session.excluded.has(row.dataset.videoId)) row.remove();
            }
            if (selected && session.excluded.has(selected.video_id)) {
                selected = null;
                meta.hidden = true;
                message.textContent = '';
            }
        };
        const appendCandidates = session => {
            const next = remaining(session).slice(0, LIMIT);
            for (const t of next) {
                const row = create('button', 'result-row');
                row.type = 'button';
                row.dataset.videoId = t.video_id;
                const plus = create('span');
                putIcon(plus, 'plus');
                // 더하기 아이콘 크기 조절
                plus.querySelector('svg').style.width = '1.8cqw';
                plus.querySelector('svg').style.height = '1.8cqw';
                row.append(this.lookupThumb(t), this.trackText(t), plus);
                row.onclick = () => selectCandidate(t);
                results.append(row);
                session.shown.add(t.video_id);
            }
            results.querySelector('.rank-search-notice')?.remove();
            const notices = [];
            if (session.partial) notices.push('두 검색 중 한쪽만 정상적으로 완료되었습니다. 정상 응답의 후보를 표시합니다.');
            if (!results.querySelector('button.result-row')) notices.push('검색 결과가 없습니다. 더 로드하거나 검색어를 수정해 주세요.');
            if (notices.length) results.prepend(create('div', 'message rank-search-notice', notices.join(' ')));
            return next.length;
        };
        const finishMoreStatus = session => {
            if (!canLoadMore(session)) moreStatus.textContent = '추가 표시할 후보가 없습니다. (검색당 최대 25개 조회)';
            else moreStatus.textContent = '';
        };
        const loadMore = async () => {
            if (!live() || type !== 'search' || this.addLookupBusy || writing() || !canLoadMore(activeSearch)) return;
            // 편집 중인 입력값이 아니라 현재 목록을 만든 검색어로만 추가 조회한다.
            const session = activeSearch, ticket = generation;
            loadingMore = true;
            this.addLookupBusy = true;
            moreStatus.textContent = '';
            controls();
            try {
                if (session.depth < MAX_SEARCH_LIMIT) {
                    // yt-dlp는 같은 검색의 앞부분을 다시 반환하므로 10 → 20 → 25로 범위를 확장한다.
                    // 제외·중복으로 새 후보가 부족하면 한 번 더 확장해 최대 10개를 확보한다.
                    do {
                        const depth = Math.min(session.depth + LIMIT, MAX_SEARCH_LIMIT);
                        const data = await searchRanked(this.provider, session.song, session.singer, depth, session.excluded);
                        if (!live() || ticket !== generation || activeSearch !== session) return;
                        mergeBatch(session, data, depth);
                    } while (session.depth < MAX_SEARCH_LIMIT && remaining(session).length < LIMIT && !session.partial);
                } else if (session.partial && remaining(session).length < LIMIT) {
                    // 최대 범위에서 일부 검색이 실패한 경우 사용자가 추가 조회를 눌러 재시도할 수 있다.
                    const data = await searchRanked(this.provider, session.song, session.singer, session.depth, session.excluded);
                    if (!live() || ticket !== generation || activeSearch !== session) return;
                    mergeBatch(session, data, session.depth);
                }
                appendCandidates(session);
                finishMoreStatus(session);
            } catch (error) {
                if (live() && ticket === generation && activeSearch === session) {
                    // 추가 조회가 실패해도 이전 목록과 이미 확보한 후보를 유지한다.
                    appendCandidates(session);
                    moreStatus.textContent = `${error?.message || '추가 검색에 실패했습니다.'} 기존 목록은 유지됩니다.`;
                }
            } finally {
                loadingMore = false;
                this.addLookupBusy = false;
                this.addFormUpdate?.();
            }
        };
        moreButton.onclick = loadMore;
        const findMusic = async () => {
            if (this.addLookupBusy || writing()) return;
            const value = query.value.trim(), singer = artistQuery.value.trim(), kind = type;
            reset();
            const ticket = generation;
            if (!value) {
                results.textContent = kind === 'search' ? '곡명을 입력해 주세요.' : 'URL을 입력해 주세요.';
                return;
            }
            if (kind === 'search' && (value.length > 200 || singer.length > 200 || [value, singer].filter(Boolean).join(' ').length > 400)) {
                results.textContent = '곡명과 가수명은 각각 최대 200자, 합산 검색어는 최대 400자까지 입력할 수 있습니다.';
                return;
            }
            if (!this.provider.initialized) {
                results.textContent = '서버 초기 조회가 완료되지 않았습니다. 새로고침해 주세요.';
                return;
            }
            this.addLookupBusy = true;
            controls();
            results.textContent = kind === 'url' ? 'URL 정보 조회 중…' : '조회 중…';
            try {
                if (kind === 'search') {
                    const data = await searchRanked(this.provider, value, singer, LIMIT, new Set());
                    if (!live() || ticket !== generation) return;
                    results.replaceChildren();
                    activeSearch = { song: value, singer, depth: 0, partial: false,
                        excluded: new Set(), pool: [], shown: new Set() };
                    mergeBatch(activeSearch, data, LIMIT);
                    appendCandidates(activeSearch);
                    finishMoreStatus(activeSearch);
                } else {
                    // 직접 입력한 URL은 기존 상세 조회 API로 그대로 전달한다.
                    const data = await this.provider.metadata(value);
                    if (!live() || ticket !== generation) return;
                    if (!validTrack(data)) throw new Error('메타데이터 응답 형식이 올바르지 않습니다.');
                    results.textContent = 'URL 메타데이터 조회 결과';
                    showMeta(data);
                }
            } catch (error) {
                if (live() && ticket === generation) {
                    results.textContent = kind === 'url' ? this.musicError(error, 'url')
                        : `${error?.message || '외부 음악 검색에 실패했습니다.'} URL 입력도 이용할 수 있습니다.`;
                }
            } finally {
                this.addLookupBusy = false;
                this.addFormUpdate?.();
            }
        };
        search.onclick = () => setType('search');
        url.onclick = () => setType('url');
        find.onclick = findMusic;
        // 곡 검색어는 편집 중에도 직전 결과와 선택한 상세 정보를 유지한다.
        // 검색 버튼 또는 Enter로 새 검색을 실행할 때만 초기화한다.
        // URL 직접 입력은 주소 변경 시 이전 상세 정보를 그대로 등록하지 않도록 초기화한다.
        query.oninput = () => { if (type === 'url') reset(); };
        artistQuery.oninput = () => {};
        query.onkeydown = artistQuery.onkeydown = event => {
            if (event.key === 'Enter' && !event.isComposing && event.keyCode !== 229) {
                event.preventDefault();
                findMusic();
            }
        };

        // 기존 서버용 곡 추가 확정 로직을 유지한다. 검색 후보를 자동 신청하지 않는다.
        confirm.onclick = async () => {
            if (!live() || !selected || this.addLookupBusy || this.addWriteBusy || this.panelWriteBusy || this.queueWriteBusy || this.pendingSettings?.length || this.gestureBusy || this.addUncertain) return;
            const payload = { title: title.value.trim(), artist: artist.value.trim(), source_url: selected.source_url };
            if (!payload.title || payload.title.length > 200 || payload.artist.length > 200) {
                message.textContent = '곡명은 필수이며 곡명과 가수명은 각각 최대 200자입니다.';
                return;
            }
            if (this.provider.stale) {
                message.textContent = '서버 상태를 다시 조회하고 있습니다. 연결 복구 후 시도해 주세요.';
                return;
            }
            if (this.provider.busy) {
                message.textContent = '서버 상태 조회 중입니다. 잠시 후 다시 눌러 주세요.';
                return;
            }
            this.addWriteBusy = true;
            controls();
            message.textContent = '';
            try {
                const result = await this.provider.submit(payload, { rightsConfirmed: true });
                this.applyServerState(result.state);
                if (live()) $('modal').close();
                this.statusFailures = 0;
                this.scheduleStatusRefresh();
            } catch (error) {
                if (!this.provider.stale && this.provider.initialized) this.applyServerState(this.provider.state());
                if (error.committed || error.outcomeUnknown) {
                    // 신청 결과가 불명확하면 자동 재신청하지 않는다.
                    this.addUncertain = true;
                    this.statusFailures = 0;
                    this.scheduleStatusRefresh(true);
                }
                const text = this.musicError(error, 'submit');
                if (live()) message.textContent = text;
                else this.error(text);
            } finally {
                this.addWriteBusy = false;
                this.addFormUpdate?.();
                if ($('modal').open && this.panel !== 'add') this.renderPanel();
            }
        };
        setType(type);
        if (typeof installPlaylistPreview === 'function') installPlaylistPreview(this, body);
    };
})();
