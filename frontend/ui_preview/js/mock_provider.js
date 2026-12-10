"use strict";

// 검증용 모의 데이터 공급자. 실제 서버, 파일 및 운영 DB에 접근하지 않는다.
class MockMusicProvider {
    constructor() {
        const create = (id, title, artist, seconds, color, durations = {}) => ({
            song_id: `mock_song_${id}`, title, artist, duration: seconds, color,
            source_url: `https://www.youtube.com/watch?v=MOCK${String(id).padStart(7, "0")}`,
            playback_durations: { A: durations.A ?? seconds, B: durations.B ?? seconds, C: seconds },
            review_status: "pending"
        });
        this.catalog = [
            create(1, "Merry & Happy", "TWICE", 192.6, "#a15e66", { A: 190.13, B: 99.74 }),
            create(2, "Winter Wonderland", "성시경", 160.76, "#7c8b7e", { A: 148.68, B: 115.6 }),
            create(3, "Dear Santa", "소녀시대-태티서", 222, "#9a6268"),
            create(4, "Happy Together", "박지헌, 강민경", 215, "#af9475"),
            create(5, "Christmas Day", "EXO", 201, "#8b8275"),
            create(6, "The First Snow", "EXO", 198, "#71858e"),
            create(7, "All I Want for Christmas Is You", "Mariah Carey", 241, "#a56c64"),
            create(8, "Last Christmas", "Wham!", 263, "#84917c"),
            create(9, "Santa Tell Me", "Ariana Grande", 204, "#a65b67"),
            create(10, "Christmas Tree", "V", 209, "#7e8e79"),
            create(11, "Snowman", "Sia", 165, "#697b8e"),
            create(12, "It's Beginning to Look a Lot Like Christmas", "Michael Bublé", 207, "#9b8060"),
            create(13, "첫눈처럼 너에게 가겠다", "에일리", 230, "#9293a2"),
            create(14, "크리스마스니까", "성시경, 박효신 외", 225, "#8e775c")
        ];
        this.songs = new Map(this.catalog.map(s => [s.song_id, s]));
        this.nextItemId = 1;
        this.nextPlaybackId = 1;
        this.nextRequestId = 1;
        this.nextSongId = 100;
        this.members = this.catalog.slice(0, 8).map(s => this.makeMember(s.song_id));
        this.archived = new Set(this.catalog.slice(10, 12).map(s => s.song_id));
        this.current = this.makePlayback(this.members[0], "A");
        this.waiting = this.members.slice(1).map(m => this.makePlayback(m, "A"));
        this.history = [];
        // 재생 이력과 이전곡 탐색용 경로를 분리한다.
        this.backHistory = [];
        this.requests = [];
    }
    makeMember(songId) { return { item_id: this.nextItemId++, song_id: songId }; }
    makePlayback(member, mode) {
        return { playback_id: this.nextPlaybackId++, playlist_item_id: member.item_id, song_id: member.song_id,
            created_at: new Date().toISOString(), playback_mode: mode, is_locked: false };
    }
    describe(item) { return item ? { ...this.songs.get(item.song_id), ...item } : null; }
    state() {
        return { current: this.describe(this.current), waiting: this.waiting.map(x => this.describe(x)),
            history: this.history.map(x => this.describe(x)), completed: this.completedMembers(), archive: [...this.archived].map(id => ({ ...this.songs.get(id) })),
            requests: this.requests.map(r => ({ ...r })) };
    }
    member(id) { return this.members.find(m => m.song_id === id); }
    // 대기열에서 소비된 곡도 명시적으로 제거하기 전까지 수록 목록에 남는다.
    completedMembers() {
        return this.members.filter(m => m.song_id !== this.current?.song_id && !this.waiting.some(x => x.song_id === m.song_id))
            .map(m => ({ ...this.songs.get(m.song_id), playlist_item_id: m.item_id, playback_mode: "C", completed: true }));
    }
    // 연속 재생 모드로 돌아갈 때 기존 대기열의 순서와 고정 정보를 보존한다.
    refillMissing(mode) {
        for (const m of this.members) {
            if (m.song_id !== this.current?.song_id && !this.waiting.some(x => x.song_id === m.song_id))
                this.waiting.push(this.makePlayback(m, mode));
        }
    }
    // 재생 대기열의 식별자와 수록 식별자를 별도로 유지한다.
    remove(playlistItemId) {
        const member = this.members.find(m => m.item_id === playlistItemId);
        if (!member) throw new Error("이미 제거된 곡입니다.");
        if (this.current?.playlist_item_id === playlistItemId) throw new Error("현재 재생곡은 이 목록에서 제거할 수 없습니다.");
        this.members = this.members.filter(m => m.item_id !== playlistItemId);
        this.waiting = this.waiting.filter(x => x.playlist_item_id !== playlistItemId);
        this.archived.add(member.song_id);
    }
    restore(songId, mode) {
        if (!this.archived.has(songId) || this.member(songId)) throw new Error("재수록할 수 없는 곡입니다.");
        const member = this.makeMember(songId);
        this.members.push(member); this.waiting.push(this.makePlayback(member, mode)); this.archived.delete(songId);
    }
    move(playbackId, createdAt, targetId) {
        const from = this.waiting.findIndex(x => x.playback_id === playbackId && x.created_at === createdAt);
        const to = this.waiting.findIndex(x => x.playback_id === targetId);
        if (from < 0 || to < 0) throw new Error("재생 순서가 변경되었습니다.");
        if (from === to) return;
        const [item] = this.waiting.splice(from, 1); item.is_locked = true; this.waiting.splice(to, 0, item);
    }
    // 모의 순차 재생만 제공한다. 서버의 AI 정렬 알고리즘을 대체하지 않는다.
    select(songId, mode, repeat = 0) {
        const member = this.member(songId);
        if (!member) throw new Error("보관곡에서 먼저 재수록해 주세요.");
        if (this.current?.song_id === songId) return;
        const previous = this.current;
        if (previous) {
            this.history.push({ ...previous, ended_at: new Date().toISOString() });
            this.backHistory.push(previous.song_id);
            const prevMember = this.member(previous.song_id);
            if (prevMember && (mode !== "C" || repeat === 1) && !this.waiting.some(x => x.song_id === previous.song_id))
                this.waiting.push(this.makePlayback(prevMember, mode));
        }
        const selected = this.waiting.find(x => x.song_id === songId) || this.makePlayback(member, mode);
        this.waiting = this.waiting.filter(x => x.song_id !== songId);
        this.current = { ...selected, playback_mode: mode, is_locked: false };
    }
    // 이전곡 이동은 탐색 경로를 소비한다. 일반 선택처럼 직전 곡을 다시 쌓지 않는다.
    previous(mode) {
        while (this.backHistory.length) {
            const id = this.backHistory.pop();
            const member = this.member(id);
            if (!member || id === this.current?.song_id) continue;
            const previous = this.current;
            const selected = this.waiting.find(x => x.song_id === id) || this.makePlayback(member, mode);
            this.waiting = this.waiting.filter(x => x.song_id !== id && x.song_id !== previous?.song_id);
            if (previous) {
                this.history.push({ ...previous, ended_at: new Date().toISOString() });
                const prevMember = this.member(previous.song_id);
                if (prevMember) this.waiting.unshift(this.makePlayback(prevMember, mode));
            }
            this.current = { ...selected, playback_mode: mode, is_locked: false };
            return true;
        }
        return false;
    }
    // 새 주기는 전체 수록곡으로 구성한다. 수동 다음곡은 가능한 한 현재 곡을 건너뛴다.
    restart(mode, shuffled = false, skipCurrent = false) {
        const order = [...this.members];
        if (!order.length) return false;
        if (mode === "C" && shuffled) {
            for (let i = order.length - 1; i > 0; i--) {
                const j = Math.floor(Math.random() * (i + 1));
                [order[i], order[j]] = [order[j], order[i]];
            }
        }
        if (skipCurrent && order.length > 1 && order[0].song_id === this.current?.song_id)
            order.push(order.shift());
        const first = order.shift();
        // 새 주기 시작 전에는 이전 대기열을 재사용하지 않는다.
        const previous = this.current;
        if (previous && previous.song_id !== first.song_id) {
            this.history.push({ ...previous, ended_at: new Date().toISOString() });
            this.backHistory.push(previous.song_id);
        }
        this.current = this.makePlayback(first, mode);
        this.waiting = order.map(m => this.makePlayback(m, mode));
        return true;
    }
    next(mode, repeat, natural = false, shuffled = false) {
        // 한 곡 반복은 자연 종료에만 적용한다. 수동 다음곡을 막지 않는다.
        if (natural && mode === "C" && repeat === 2 && this.current) return true;
        if (mode !== "C" || repeat === 1) this.refillMissing(mode);
        if (!this.waiting.length) {
            if (natural && mode === "C" && repeat === 0) return false;
            return this.restart(mode, shuffled, !natural);
        }
        this.select(this.waiting[0].song_id, mode, repeat); return true;
    }
    shuffle(enabled) {
        if (enabled) {
            // 고정된 슬롯은 그대로 두고 고정되지 않은 곡만 섞는다.
            const free = this.waiting.filter(x => !x.is_locked);
            for (let i = free.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [free[i], free[j]] = [free[j], free[i]]; }
            let index = 0; this.waiting = this.waiting.map(x => x.is_locked ? x : free[index++]);
        } else {
            const free = this.waiting.filter(x => !x.is_locked).sort((a,b) => this.members.findIndex(m=>m.song_id===a.song_id)-this.members.findIndex(m=>m.song_id===b.song_id));
            let index = 0; this.waiting = this.waiting.map(x => x.is_locked ? x : free[index++]);
        }
    }
    search(query) {
        const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
        if (!tokens.length) return [];
        return this.catalog.filter(t => tokens.every(k => (t.title + " " + t.artist).toLowerCase().includes(k))).map(t => ({ ...t }));
    }
    // URL 별칭을 영상 ID로 정규화한다. 외부 사이트에는 연결하지 않는다.
    videoId(raw) {
        let url; try { url = new URL(raw); } catch { throw new Error("올바른 유튜브 또는 유튜브 뮤직 URL을 입력해 주세요."); }
        if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) throw new Error("지원하지 않는 URL입니다.");
        let id;
        if (url.hostname === "youtu.be") id = url.pathname.split("/")[1];
        else if (["youtube.com", "www.youtube.com", "music.youtube.com", "m.youtube.com"].includes(url.hostname)) {
            if (url.pathname === "/watch") id = url.searchParams.get("v");
            else if (/^\/(shorts|live|embed)\//.test(url.pathname)) id = url.pathname.split("/")[2];
        }
        if (!id || !/^[A-Za-z0-9_-]{11}$/.test(id)) throw new Error("지원되는 개별 영상 URL을 입력해 주세요.");
        return id;
    }
    metadata(raw) {
        const id = this.videoId(raw);
        const known = [...this.songs.values()].find(t => this.videoId(t.source_url) === id);
        return known ? { ...known, source_url: raw, mockMetadata: true } : {
            title: "예제 곡 제목", artist: "", source_url: raw, duration: 180, color: "#967b6a", mockMetadata: true
        };
    }
    submit(payload, mode) {
        const title = payload.title.trim(), artist = payload.artist.trim(), url = payload.source_url.trim();
        if (!title || title.length > 200 || artist.length > 200 || url.length > 2048) throw new Error("곡 정보의 입력 길이를 확인해 주세요.");
        const video = this.videoId(url);
        const known = [...this.songs.values()].find(s => this.videoId(s.source_url) === video);
        if (known && this.member(known.song_id)) throw new Error("이미 수록된 곡입니다.");
        if (known && this.archived.has(known.song_id)) throw new Error("보관곡에서 재수록할 수 있습니다.");
        if (this.requests.some(r => r.video === video && r.processing_state !== "completed" && r.processing_state !== "failed")) throw new Error("이미 처리 중인 곡입니다.");
        const request = { request_id: this.nextRequestId++, title, artist, source_url: url, video, processing_state: "queued", mode };
        this.requests.unshift(request); return request.request_id;
    }
    // 진행 상태 UI 검증을 위한 모의 전환이다. 실제 다운로드 및 AI 분석을 하지 않는다.
    advanceRequest(requestId) {
        const r = this.requests.find(x => x.request_id === requestId);
        if (!r) return;
        const order = ["queued", "downloading", "analyzing", "completed"];
        const index = order.indexOf(r.processing_state);
        if (index < 0 || index === order.length - 1) return;
        r.processing_state = order[index + 1];
        if (r.processing_state !== "completed") return;
        let s = [...this.songs.values()].find(t => this.videoId(t.source_url) === r.video);
        if (!s) {
            s = { song_id: `mock_song_${this.nextSongId++}`, title: r.title, artist: r.artist, source_url: r.source_url,
                duration: 180, playback_durations: { A: 180, B: 180, C: 180 }, color: "#967b6a", review_status: "pending" };
        } else s = { ...s, title: r.title, artist: r.artist };
        this.songs.set(s.song_id, s);
        if (!this.member(s.song_id)) { const m = this.makeMember(s.song_id); this.members.push(m); this.waiting.push(this.makePlayback(m, r.mode)); }
    }
}
