"use strict";

// STEP 10-3-2: 서버 응답을 기준으로 동작하는 실제 데이터 공급자.
// 이 모듈은 DOM, 모의 타이머, 음원 재생 및 CSS에 접근하지 않는다.
export class MusicApiError extends Error {
    constructor(message, { status = 0, code = "HTTP", cause, committed = false, outcomeUnknown = false, response = null } = {}) {
        super(message);
        this.name = "MusicApiError";
        this.status = status;
        this.code = code;
        this.cause = cause;
        this.committed = committed;
        this.outcomeUnknown = outcomeUnknown;
        this.response = response;
    }
}

// 개발 08-02: 같은 곡의 분석 배열을 이력/목록마다 JSON으로 재직렬화하지 않는다.
// 호출자와 내부 상태는 여전히 독립된 복제본이며 구형 브라우저는 기존 방식을 사용한다.
const clone = value => typeof globalThis.structuredClone === 'function' ?
    globalThis.structuredClone(value) : JSON.parse(JSON.stringify(value));
const REPEAT = ["none", "all", "one"];
const MODES = ["A", "B", "C"];
const identity = row => ({ playback_id: row?.playback_id ?? null, created_at: row?.created_at ?? null });
const sameIdentity = (a, b) => a.playback_id === b.playback_id && a.created_at === b.created_at;
const validIdentity = row => row && Number.isSafeInteger(row.playback_id) && row.playback_id > 0 && typeof row.created_at === "string" && row.created_at.length > 0;
const validId = id => typeof id === "string" && id.length > 0;
const fail = (message, code = "VALIDATION") => new MusicApiError(message, { code });
const requireValue = (condition, message, code) => { if (!condition) throw fail(message, code); };
const defaultSettings = () => ({ selected_mode: "A", shuffle_enabled: false, repeat_mode: "none" });

export class ApiMusicProvider {
    constructor({ fetchImpl = globalThis.fetch.bind(globalThis), timeoutMs = 20000 } = {}) {
        requireValue(typeof fetchImpl === "function" && Number.isFinite(timeoutMs) && timeoutMs > 0, "통신 설정이 올바르지 않습니다.");
        this._fetch = fetchImpl;
        this._timeoutMs = timeoutMs;
        this._snapshot = null;
        this._archive = [];
        this._unavailableArchive = [];
        this._control = null;
        this._busy = false;
        this._lookupBusy = false;
        this._stale = true;
        this._generation = 0;
        this._listeners = new Set();
        this._overviewSupported = true;
    }

    get busy() { return this._busy; }
    get stale() { return this._stale; }
    get initialized() { return this._snapshot !== null; }
    get managed() { return this._control?.managed === true; }

    // 구독자는 상태 변경, 충돌, 통신 단절에 맞춰 화면 및 예약 오디오를 갱신한다.
    subscribe(listener) {
        requireValue(typeof listener === "function", "상태 변경 처리기가 필요합니다.");
        this._listeners.add(listener);
        return () => this._listeners.delete(listener);
    }
    _notify(type) {
        const event = { type, generation: this._generation, stale: this._stale };
        for (const listener of this._listeners) {
            try { listener(event); } catch (error) { console.error("상태 변경 처리 오류", error); }
        }
    }
    _invalidate(type) { this._generation++; this._notify(type); }

    // 상대 경로만 사용하며 키, 외부 API 주소, 운영 DB 경로는 프론트에 저장하지 않는다.
    async _request(method, path, body, timeoutMs = this._timeoutMs) {
        requireValue(path.startsWith("/api/"), "허용되지 않는 API 경로입니다.");
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);
        try {
            const options = { method, signal: controller.signal, cache: "no-store", credentials: "same-origin",
                headers: { Accept: "application/json" } };
            if (body !== undefined) {
                options.headers["Content-Type"] = "application/json";
                options.body = JSON.stringify(body);
            }
            const response = await this._fetch(path, options);
            let data;
            try { data = await response.json(); }
            catch (error) {
                if (controller.signal.aborted) throw error;
                if (response.ok) throw new MusicApiError("서버 응답 형식이 올바르지 않습니다.", { status: response.status, code: "RESPONSE" });
            }
            if (!response.ok) {
                const detail = data?.detail;
                const message = typeof detail === "string" ? detail : Array.isArray(detail) ?
                    detail.map(e => e.msg || "입력 오류").join(" / ") : `서버 요청 실패 (HTTP ${response.status})`;
                throw new MusicApiError(message, { status: response.status, code: response.status === 409 ? "CONFLICT" : "HTTP" });
            }
            return data;
        } catch (error) {
            if (error instanceof MusicApiError) throw error;
            throw new MusicApiError(controller.signal.aborted ? "서버 응답 시간이 초과되었습니다." : "서버에 연결할 수 없습니다.",
                { code: controller.signal.aborted ? "TIMEOUT" : "NETWORK", cause: error });
        } finally { clearTimeout(timer); }
    }

    _validateControl(control) {
        requireValue(control && typeof control.managed === "boolean" && Number.isSafeInteger(control.state_revision) &&
            (control.managed ? control.state_revision >= 1 : control.state_revision === 0) && MODES.includes(control.settings?.selected_mode) &&
            REPEAT.includes(control.settings?.repeat_mode) && typeof control.settings?.shuffle_enabled === "boolean" &&
            control.cycle && Array.isArray(control.completed_song_ids) && control.navigation,
            "재생 설정 응답이 최종 API 규격과 일치하지 않습니다.", "RESPONSE");
    }

    // 개발 08-02: 핵심 스냅샷과 보관곡을 한 응답으로 받는다. 구형 서버와의 호환도 유지한다.
    async _readOverview() {
        if (this._overviewSupported) {
            try { return await this._request("GET", "/api/playback/overview"); }
            catch (error) {
                if (![404, 405].includes(error.status)) throw error;
                this._overviewSupported = false;
            }
        }
        const snapshot = await this._request("GET", "/api/playback/snapshot");
        return { snapshot, legacy: true };
    }
    // 두 응답의 유효성을 확인한 뒤에만 캐시를 교체한다.
    async _refresh(initialSync = false, overview = null) {
        try {
            let { snapshot, available, legacy } = overview ?? await this._readOverview();
            // 파일 가용성 변경은 서버의 명시적인 동기화 계약을 따른다. 한 번만 동기화한다.
            if (snapshot?.schema_version === 1 && (snapshot.queue?.sync_required === true || (initialSync && snapshot.queue?.managed === true && typeof snapshot.queue.sync_required === "boolean"))) {
                await this._request("POST", "/api/playback/sync", {});
                ({ snapshot, available, legacy } = await this._readOverview());
            }
            const q = snapshot?.queue;
            requireValue(snapshot?.schema_version === 1 && Array.isArray(snapshot.playlist?.items) &&
                snapshot.playlist.items.every(row => validId(row?.song_id) && Number.isSafeInteger(row.item_id) && row.item_id > 0) &&
                Array.isArray(snapshot.songs) && snapshot.songs.every(row => validId(row?.id)) &&
                Array.isArray(snapshot.history) && snapshot.history.every(row => validId(row?.song_id)) && Array.isArray(snapshot.pending_requests) &&
                q && q.sync_required !== true && (q.current === null || validIdentity(q.current)) && Array.isArray(q.waiting) &&
                q.waiting.every(validIdentity) && Array.isArray(q.unavailable_song_ids),
                "재생 스냅샷 응답이 최종 API 규격과 일치하지 않습니다.", "RESPONSE");
            // 관리 활성화 전에는 대기열에 설정 필드가 없을 수 있다.
            const control = q.managed === true ? q : await this._request("GET", "/api/playback/settings");
            this._validateControl(control);
            requireValue(q.managed === true || !control.managed, "조회 중 관리 상태가 변경되었습니다. 다시 조회해 주세요.", "STALE");
            if (legacy) available = await this._request("GET", "/api/playlist/available");
            requireValue(Array.isArray(available?.songs) && available.songs.every(row => validId(row?.id)), "보관곡 응답 형식이 올바르지 않습니다.", "RESPONSE");
            const signature = (queue, c) => JSON.stringify([c?.state_revision, queue?.playlist_id, identity(queue?.current),
                queue?.waiting?.map(row => [row.playback_id, row.created_at, row.position, row.playback_mode, row.is_locked])]);
            const changed = this._stale || signature(this._snapshot?.queue, this._control) !== signature(q, control);
            this._snapshot = snapshot;
            this._control = { managed: control.managed, settings: control.settings, state_revision: control.state_revision,
                cycle: control.cycle, completed_song_ids: control.completed_song_ids, navigation: control.navigation };
            this._archive = available.songs;
            this._unavailableArchive = available.unavailable_songs || [];
            this._stale = false;
            if (changed) this._invalidate("queue-changed"); else this._notify("refreshed");
            return this.state();
        } catch (error) {
            this._stale = true;
            this._invalidate("stale");
            throw error;
        }
    }

    // 상태 변경 중 중복 클릭을 큐에 쌓지 않는다. 사용자가 최신 상태에서 다시 조작한다.
    async _exclusive(action) {
        if (this._busy) throw fail("다른 서버 요청을 처리하고 있습니다.", "BUSY");
        this._busy = true;
        try { return await action(); } finally { this._busy = false; }
    }

    async initialize({ activate = true, selectedMode } = {}) {
        return this._exclusive(async () => {
            let control;
            try {
                if (selectedMode !== undefined) requireValue(MODES.includes(selectedMode), "재생 모드가 올바르지 않습니다.");
                if (activate && this._overviewSupported) {
                    let initial;
                    try { initial = await this._request("POST", "/api/playback/bootstrap", {}); }
                    catch (error) {
                        if (![404, 405].includes(error.status)) throw error;
                        this._overviewSupported = false;
                    }
                    if (initial !== undefined) {
                        requireValue(typeof initial?.managed === 'boolean', "초기 조회 응답 형식이 올바르지 않습니다.", "RESPONSE");
                        if (initial.managed) return await this._refresh(false, initial);
                    }
                }
                control = await this._request("GET", "/api/playback/settings");
                this._validateControl(control);
            } catch (error) {
                this._stale = true;
                this._invalidate("stale");
                throw error;
            }
            if (!control.managed && activate) {
                const body = { expected_revision: 0 };
                if (selectedMode !== undefined) body.selected_mode = selectedMode;
                await this._write("PATCH", "/api/playback/settings", body);
                return this._refresh(true);
            }
            // 이미 활성화된 서버의 설정은 덮어쓰지 않는다. 초기 파일 가용성 동기화만 수행한다.
            return this._refresh(activate);
        });
    }
    async refresh() { return this._exclusive(() => this._refresh()); }

    _ready(managed = true) {
        requireValue(this.initialized && !this.stale, "최신 서버 상태를 먼저 조회해 주세요.", "STALE");
        if (managed) requireValue(this.managed, "재생 제어를 먼저 활성화해 주세요.", "NOT_MANAGED");
    }

    // 상태 변경 후에는 서버에서 재조회한다. 충돌/네트워크 단절 시 무조건 재전송하지 않는다.
    async readReview(id) {
        return this._request("GET", "/api/requests/"+encodeURIComponent(id)+"/review", undefined, 90000);
    }
    async decideReview(id, choice) {
        return this._exclusive(async()=>{
            this._ready(false);
            return this._write("POST","/api/requests/"+encodeURIComponent(id)+"/review",choice,90000);
        });
    }
    async _write(method, path, body, timeoutMs) {
        let response;
        try { response = await this._request(method, path, body, timeoutMs); }
        catch (error) {
            this._stale = true;
            this._invalidate(error.status === 409 ? "conflict" : "write-error");
            try { await this._refresh(); } catch { /* 마지막 정상 캐시는 유지하되 변경은 차단한다. */ }
            if (["NETWORK", "TIMEOUT", "RESPONSE"].includes(error.code) || error.status >= 500) {
                throw new MusicApiError("서버 변경 결과를 확정할 수 없습니다. 최신 상태를 확인하고 같은 요청을 즉시 재전송하지 마세요.",
                    { status: error.status, code: error.code, outcomeUnknown: true, cause: error });
            }
            throw error;
        }
        try { await this._refresh(); }
        catch (error) {
            // 서버 성공 응답을 받았으므로 동일 조작을 다시 보내면 안 된다.
            throw new MusicApiError("서버 변경은 성공했지만 최신 상태 조회에 실패했습니다. 재조회해 주세요.",
                { code: "COMMITTED_REFRESH_FAILED", committed: true, response, cause: error });
        }
        return { response, state: this.state() };
    }

    // 원본 분석 구간 및 비트 배열은 손실 없이 보존하고 화면용 ID만 별도로 매핑한다.
    state() {
        const snap = this._snapshot, c = this._control;
        if (!snap) return { current: null, waiting: [], completed: [], history: [], archive: [], requests: [],
            members: [], registered: [], rotation: null, unavailable: [], unavailableArchive: [], settings: defaultSettings(), managed: false, state_revision: 0, cycle: null, navigation: null,
            unavailable_song_ids: [], stale: true };
        const songs = new Map(snap.songs.map(song => [song.id, song]));
        const members = new Map(snap.playlist.items.map(item => [item.song_id, item]));
        const describe = (row, pinned = false) => {
            if (!row) return null;
            const song = (pinned && snap.current_playback_song?.id === row.song_id ? snap.current_playback_song : songs.get(row.song_id)) || {};
            return { ...song, ...row, song_id: row.song_id, duration: song.audio?.duration ?? row.duration ?? null,
                playback_durations: song.playback_durations ?? row.playback_durations ?? {},
                title: row.title ?? song.title ?? "", artist: row.artist ?? song.artist ?? "" };
        };
        const memberRows = snap.playlist.items.map(row => describe({ ...row, playlist_item_id: row.item_id }));
        const completed = c.completed_song_ids.filter(id => members.has(id) && id !== snap.queue.current?.song_id)
            .map(id => describe({ ...members.get(id), playlist_item_id: members.get(id).item_id, completed: true, playback_mode: "C" }));
        const archive = this._archive.filter(song => !members.has(song.id)).map(song => ({ ...song,
            song_id: song.id, duration: song.audio?.duration ?? song.duration ?? null }));
        return clone({ current: describe(snap.queue.current, true), waiting: snap.queue.waiting.map(row=>describe(row)), completed,
            registered: snap.songs.map(song=>describe({song_id:song.id})),
            rotation: Array.isArray(snap.queue.rotation) ? snap.queue.rotation.map(row=>describe(row)) : null,
            unavailable: (snap.queue.unavailable_songs || []).map(row=>describe(row)),
            unavailableArchive: this._unavailableArchive.map(song=>({...song,song_id:song.id,audio_available:false,duration:song.audio?.duration??song.duration??null})),
            history: snap.history.map(row=>describe(row)), archive, requests: snap.pending_requests, members: memberRows,
            settings: c.settings, managed: c.managed, state_revision: c.state_revision, cycle: c.cycle,
            navigation: c.navigation, unavailable_song_ids: snap.queue.unavailable_song_ids, stale: this.stale });
    }
    // 실시간 페이드 확인에서는 현재곡과 예정곡만 복제한다. 전체 상태 조회 계약은 유지한다.
    transitionState() {
        const snap = this._snapshot, c = this._control;
        if (!snap) return { current: null, waiting: [], settings: defaultSettings(), navigation: null };
        const q = snap.queue, forward = c.navigation?.forward_song_id;
        const target = forward ? q.waiting.find(row => row.song_id === forward) : q.waiting[0];
        // 전체 state()와 동일한 필드 우선순위 및 현재곡 분석 고정 규칙을 적용한다.
        const describe = (row, pinned = false) => {
            if (!row) return null;
            const song = (pinned && snap.current_playback_song?.id === row.song_id ? snap.current_playback_song : snap.songs.find(item => item.id === row.song_id)) || {};
            return { ...song, ...row, song_id: row.song_id, duration: song.audio?.duration ?? row.duration ?? null,
                playback_durations: song.playback_durations ?? row.playback_durations ?? {},
                title: row.title ?? song.title ?? "", artist: row.artist ?? song.artist ?? "" };
        };
        return clone({ current: describe(q.current, true), waiting: target ? [describe(target)] : [],
            settings: c.settings, navigation: c.navigation });
    }
    snapshot() { return this._snapshot ? clone(this._snapshot) : null; }
    member(songId) { return this.state().members.find(row => row.song_id === songId) ?? null; }

    // 사용자 조작 또는 오디오 예약 시점의 상태를 캡처한다. 오래된 이벤트를 새 곡에 적용하지 않는다.
    context(managed = true) {
        this._ready(managed);
        return Object.freeze({ expected_revision: this._control.state_revision, ...identity(this._snapshot.queue.current) });
    }
    _context(context, managed = true) {
        const current = this.context(managed);
        requireValue(context && context.expected_revision === current.expected_revision && sameIdentity(context, current),
            "재생 상태가 변경되었습니다. 다시 조작해 주세요.", "STALE_CONTEXT");
        return current;
    }
    _waiting(row) {
        requireValue(validIdentity(row), "대기곡 식별 정보가 필요합니다.");
        const current = this._snapshot.queue.waiting.find(item => sameIdentity(item, row));
        requireValue(current, "대기곡이 변경되었습니다. 다시 조작해 주세요.", "STALE_TARGET");
        return current;
    }

    async settings(patch, context) {
        return this._exclusive(async () => {
            // 최초 명시적인 설정 변경은 revision 0으로 관리 모드를 활성화할 수 있다.
            const token = this._context(context, false), body = { expected_revision: token.expected_revision };
            if (patch.selected_mode !== undefined) {
                requireValue(MODES.includes(patch.selected_mode), "재생 모드가 올바르지 않습니다.");
                body.selected_mode = patch.selected_mode;
            }
            if (patch.shuffle_enabled !== undefined) {
                requireValue(typeof patch.shuffle_enabled === "boolean", "셔플 값이 올바르지 않습니다.");
                body.shuffle_enabled = patch.shuffle_enabled;
            }
            if (patch.repeat_mode !== undefined) {
                const mode = typeof patch.repeat_mode === "number" ? REPEAT[patch.repeat_mode] : patch.repeat_mode;
                requireValue(REPEAT.includes(mode), "반복 모드가 올바르지 않습니다.");
                body.repeat_mode = mode;
            }
            return this._write("PATCH", "/api/playback/settings", body);
        });
    }

    async select(track, context) {
        return this._exclusive(async () => {
            const token = this._context(context);
            requireValue(validId(track?.song_id), "선택곡 ID가 필요합니다.");
            const q = this._snapshot.queue;
            const body = { ...token, song_id: track.song_id };
            requireValue(!q.unavailable_song_ids.includes(track.song_id), "누락 음원은 재생할 수 없습니다.");
            const waiting = q.waiting.find(row => row.song_id === track.song_id);
            if (waiting) {
                requireValue(validIdentity(track) && sameIdentity(track, waiting), "선택한 대기곡이 변경되었습니다.", "STALE_TARGET");
                body.target_playback_id = waiting.playback_id; body.target_created_at = waiting.created_at;
            } else {
                requireValue(track.song_id === q.current?.song_id || (q.rotation?.some(row=>row.song_id===track.song_id && row.audio_available!==false) ?? this._control.completed_song_ids.includes(track.song_id)),
                    "현재 재생하거나 선택할 수 있는 곡이 아닙니다.", "STALE_TARGET");
                body.target_playback_id = null; body.target_created_at = null;
            }
            const result = await this._write("POST", "/api/playback/select", body);
            return { ...result, seekToStart: q.current?.song_id === track.song_id &&
                sameIdentity(identity(result.state.current), token) };
        });
    }

    async previous(context, { elapsedSeconds } = {}) {
        return this._exclusive(async () => {
            const token = this._context(context);
            requireValue(Number.isFinite(elapsedSeconds) && elapsedSeconds >= 0, "실제 재생 경과시간이 필요합니다.");
            if (elapsedSeconds > 3 && token.playback_id !== null) return { state: this.state(), seekToStart: true, response: null };
            const result = await this._write("POST", "/api/playback/previous", token);
            return { ...result, seekToStart: token.playback_id !== null && sameIdentity(token, identity(result.state.current)) };
        });
    }

    // 예약한 오디오가 최신 대기곡인지 검사할 수 있도록 별도의 세대 번호를 보존한다.
    reserve(track) {
        const context = this.context();
        const target = this._waiting(track);
        return Object.freeze({ generation: this._generation, context, ...identity(target) });
    }
    reservationValid(reservation) {
        if (!reservation || this.stale || reservation.generation !== this._generation) return false;
        try { this._context(reservation.context); this._waiting(reservation); return true; } catch { return false; }
    }
    async next(context, { natural = false, status, reservation } = {}) {
        return this._exclusive(async () => {
            const token = this._context(context);
            requireValue(typeof natural === "boolean", "종료 종류가 올바르지 않습니다.");
            const body = { ...token, natural };
            if (status !== undefined) {
                requireValue(["PLAYED", "SKIPPED", "ERROR"].includes(status), "종료 상태가 올바르지 않습니다.");
                body.status = status;
            }
            if (reservation) {
                requireValue(this.reservationValid(reservation), "예약곡이 변경되었습니다. 예약을 취소해 주세요.", "STALE_RESERVATION");
                body.next_playback_id = reservation.playback_id; body.next_created_at = reservation.created_at;
            }
            return this._write("POST", "/api/playback/next", body);
        });
    }
    async restart(context) {
        return this._exclusive(async () => {
            const token = this._context(context);
            requireValue(token.playback_id === null, "현재 재생곡이 존재합니다.");
            return this._write("POST", "/api/playback/restart", token);
        });
    }

    // 현재 오디오 세션이 실제로 중단됐음을 확인한 경우에만 기존 finish API를 호출한다.
    // 초기 접속, 새로고침, 탭 전환만으로는 호출하지 않는다.
    async finishInterrupted(context, { confirmed = false } = {}) {
        return this._exclusive(async () => {
            requireValue(confirmed === true, "실제 오디오 세션 중단 확인이 필요합니다.");
            const token = this._context(context);
            requireValue(token.playback_id !== null, "종료할 현재곡이 없습니다.");
            return this._write("POST", "/api/playback/finish", { ...identity(token), status: "ERROR" });
        });
    }

    async move(track, target, context) {
        return this._exclusive(async () => {
            const token = this._context(context);
            if (Array.isArray(this._snapshot.queue.rotation)) {
                const rotation = this._snapshot.queue.rotation;
                const from = rotation.find(r=>r.song_id===track.song_id), to = rotation.find(r=>r.song_id===target.song_id);
                requireValue(from && to, "순환 목록이 변경되었습니다.", "STALE_TARGET");
                if (from.song_id===to.song_id) return {response:null,state:this.state()};
                return this._write("PATCH", `/api/playback/rotation/${encodeURIComponent(from.song_id)}/position`, {expected_revision:token.expected_revision,position:to.position});
            }
            const from = this._waiting(track), to = this._waiting(target);
            requireValue(Number.isSafeInteger(to.position) && to.position > 0, "대기열 위치가 올바르지 않습니다.", "RESPONSE");
            if (sameIdentity(from, to)) return { response: null, state: this.state() };
            return this._write("PATCH", `/api/playback/queue/${from.playback_id}/position`,
                { created_at: from.created_at, position: to.position, expected_revision: token.expected_revision });
        });
    }
    async lock(track, enabled, context) {
        return this._exclusive(async () => {
            const token = this._context(context);
            if (Array.isArray(this._snapshot.queue.rotation)) {
                requireValue(this._snapshot.queue.rotation.some(r=>r.song_id===track.song_id) && typeof enabled==='boolean', "순환 목록 또는 고정값이 변경되었습니다.");
                return this._write("PATCH", `/api/playback/rotation/${encodeURIComponent(track.song_id)}/lock`, {expected_revision:token.expected_revision,is_locked:enabled});
            }
            const row = this._waiting(track);
            requireValue(typeof enabled === "boolean", "고정 여부가 올바르지 않습니다.");
            return this._write("PATCH", `/api/playback/queue/${row.playback_id}/lock`,
                { created_at: row.created_at, is_locked: enabled, expected_revision: token.expected_revision });
        });
    }
    async remove(playlistItemId, expectedSongId) {
        return this._exclusive(async () => {
            // 수록 제외는 관리 모드 활성화와 독립적이다.
            this._ready(false);
            const member = this._snapshot.playlist.items.find(row => row.item_id === playlistItemId);
            requireValue(Number.isSafeInteger(playlistItemId) && playlistItemId > 0 && member &&
                (expectedSongId === undefined || member.song_id === expectedSongId), "수록 항목이 변경되었습니다.", "STALE_TARGET");
            // 삭제 API에는 revision이 없으므로 최신 수록 ID·음원 ID·추가 시각을 재검증한다.
            await this._refresh();
            requireValue(this._snapshot.playlist.items.some(row => row.item_id === playlistItemId &&
                row.song_id === member.song_id && row.added_at === member.added_at), "수록 항목이 변경되었습니다.", "STALE_TARGET");
            requireValue(this._snapshot.queue.current?.song_id !== member.song_id, "현재 재생곡은 이 목록에서 제거할 수 없습니다.");
            return this._write("DELETE", `/api/playlist/songs/${playlistItemId}`);
        });
    }
    async removeCurrent(track, context) {
        return this._exclusive(async () => {
            const token = this._context(context);
            const current = this._snapshot.queue.current;
            const member = this._snapshot.playlist.items.find(row => row.item_id === track.playlist_item_id);
            // 스와이프를 시작한 현재곡과 최신 서버 수록 항목이 일치할 때만 요청한다.
            requireValue(validIdentity(track) && current && sameIdentity(track, current) &&
                current.song_id === track.song_id && member && member.song_id === track.song_id &&
                typeof member.added_at === "string" && member.added_at.length > 0,
                "현재 재생곡 또는 수록 항목이 변경되었습니다.", "STALE_TARGET");
            return this._write("POST", "/api/playback/remove-current", {
                ...token, playlist_item_id: member.item_id, song_id: member.song_id, added_at: member.added_at
            });
        });
    }
    async restore(songId) {
        return this._exclusive(async () => {
            // 보관곡 복원은 재생 관리 모드의 활성화와 독립적이다.
            this._ready(false);
            requireValue(this.state().archive.some(row => row.song_id === songId), "재수록 가능한 보관곡이 아닙니다.");
            return this._write("POST", "/api/playlist/songs", { song_id: songId });
        });
    }
    async restoreAll() {
        return this._exclusive(async () => {
            // 보관곡 복원은 재생 관리 모드의 활성화와 독립적이다.
            this._ready(false);
            requireValue(this.state().archive.length > 0, "복원할 보관곡이 없습니다.");
            return this._write("POST", "/api/playlist/restore-all");
        });
    }

    // 기존 등록 음원의 표시 정보와 분석만 변경한다. 파일명이나 수록 관계는 변경하지 않는다.
    async editSong(songId, fields) {
        return this._exclusive(async()=>{this._ready(false);return this._write("PATCH", `/api/songs/${encodeURIComponent(songId)}`, fields);});
    }
    async diagnoseSong(songId) { return this._request("GET", `/api/songs/${encodeURIComponent(songId)}/audio-diagnosis`); }
    async recoverSong(songId) {
        return this._exclusive(async()=>{this._ready(false);return this._write("POST", `/api/songs/${encodeURIComponent(songId)}/recover`);});
    }
    async reanalyzeSong(songId) {
        return this._exclusive(async()=>{this._ready(false);return this._write("POST", `/api/songs/${encodeURIComponent(songId)}/reanalyze`);});
    }
    async reanalysisStatus(songId) { return this._request("GET", `/api/songs/${encodeURIComponent(songId)}/reanalyze`); }

    async _lookup(action) {
        if (this._lookupBusy) throw fail("이미 음악 정보를 조회하고 있습니다.", "BUSY");
        this._lookupBusy = true;
        try { return await action(); } finally { this._lookupBusy = false; }
    }
    async search(query, { limit = 10 } = {}) {
        return this._lookup(async () => {
            const fields = typeof query === "string" ? { q: query } : query;
            const params = new URLSearchParams();
            for (const key of ["q", "title", "artist"]) {
                const value = fields?.[key];
                if (value === undefined) continue;
                requireValue(typeof value === "string" && value.trim().length <= 200, "검색어 길이를 확인해 주세요.");
                if (value.trim()) params.set(key, value.trim());
            }
            requireValue(params.toString().length > 0 && Number.isInteger(limit) && limit >= 1 && limit <= 25, "검색어와 조회 개수를 확인해 주세요.");
            params.set("limit", String(limit));
            const result = await this._request("GET", `/api/music/search?${params}`);
            requireValue(Array.isArray(result?.items), "검색 결과 형식이 올바르지 않습니다.", "RESPONSE");
            return result.items;
        });
    }
    async metadata(sourceUrl) {
        return this._lookup(async () => {
            requireValue(typeof sourceUrl === "string" && sourceUrl.trim() && sourceUrl.trim().length <= 2048, "원본 URL을 확인해 주세요.");
            // 서버 yt-dlp 조회 제한 40초에 전송 및 응답 처리 여유 10초를 더한다.
            const result = await this._request("POST", "/api/music/metadata", { source_url: sourceUrl.trim() }, Math.max(this._timeoutMs, 50000));
            requireValue(validId(result?.video_id) && typeof result.title === "string" && typeof result.artist === "string", "메타데이터 응답 형식이 올바르지 않습니다.", "RESPONSE");
            return result;
        });
    }
    async submit(payload, { rightsConfirmed = false } = {}) {
        return this._exclusive(async () => {
            // 곡 신청은 재생 관리 모드 활성화와 독립적이다.
            this._ready(false);
            requireValue(rightsConfirmed === true, "음원 이용 권한을 먼저 확인해 주세요.");
            requireValue(typeof payload?.title === "string" && typeof (payload.artist ?? "") === "string" && typeof payload.source_url === "string", "곡 정보를 확인해 주세요.");
            const body = { title: payload.title.trim(), artist: (payload.artist ?? "").trim(), source_url: payload.source_url.trim() };
            requireValue(body.title.length > 0 && body.title.length <= 200 && body.artist.length <= 200 && body.source_url.length > 0 && body.source_url.length <= 2048, "곡 정보의 입력 길이를 확인해 주세요.");
            return this._write("POST", "/api/requests?auto_process=true", body);
        });
    }
    async retry(requestId, options) {
        const request = this.state().requests.find(row => row.request_id === requestId && row.processing_state === "failed");
        requireValue(request, "재시도할 수 있는 신청이 아닙니다.");
        // 서버는 동일 URL의 기존 실패 신청과 예약 ID를 재사용한다.
        return this.submit(request, options);
    }
}
